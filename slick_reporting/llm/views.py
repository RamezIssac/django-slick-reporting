"""
Dashboard API endpoints for the natural-language reporting assistant.

* ``ask``  POST  /dashboard/ask/  (configurable URL)
    Body: {"question": "..."}
    Response: {"answer": "...", "proofs": [...], "report": {...}, "raw_data": {...}}
"""

import json
import logging
import time
from typing import ClassVar

from django.core.exceptions import ImproperlyConfigured, PermissionDenied, ValidationError
from django.http import JsonResponse
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import csrf_exempt

from ..app_settings import SLICK_REPORTING_SETTINGS, get_access_function
from ..generator import ReportGenerator
from .backends import get_llm_backend
from .executor import (
    parse_llm_json,
    parse_llm_plain_text_answer,
    parse_llm_plain_text_plan,
    run_llm_report_config,
)
from .introspection import build_reporting_catalog
from .prompts import answer_prompt, plan_prompt

logger = logging.getLogger(__name__)


#: What a visitor reads when the language model fails; the provider's own error text stays in the server log.
BACKEND_FAILED_MESSAGE = "The assistant's language model did not answer; please try again later."


def _validation_message(error):
    """One readable line from the keyed ValidationError of a dynamic report: the messages, each after its spec key."""
    return " ".join(f"{key}: {' '.join(messages)}" for key, messages in error.message_dict.items())


class AskFailed(Exception):
    """A stage of the ask flow stopped; ``body`` and ``status`` make its JSON response."""

    def __init__(self, status, **body):
        """Keep the response ``status`` and the ``body`` keys."""
        super().__init__(status, body)  # pragma: no mutate
        self.status = status
        self.body = body


def complete(backend, prompt):
    """Return the backend's text for ``prompt``; a failing backend raises AskFailed with one plain sentence."""
    try:
        return backend.complete(prompt)
    except Exception as exc:
        logger.exception("The LLM backend failed")  # pragma: no mutate
        raise AskFailed(502, error=BACKEND_FAILED_MESSAGE) from exc


def answer_labels(columns):
    """Map each column name to its label ("Sum value July 2026"); a label two columns share keeps its name too."""
    labels = {column["name"]: str(column.get("verbose_name") or column["name"]) for column in columns}
    shared = {label for label in labels.values() if list(labels.values()).count(label) > 1}
    return {name: f"{label} ({name})" if label in shared else label for name, label in labels.items()}


def llm_access_check(request):
    """Re-use the reporting access function if configured."""
    access_function = get_access_function()
    return access_function(None, request)


@method_decorator(csrf_exempt, name="dispatch")
class AskLLMView(View):
    """
    Accept a natural-language business question and return an answer
    supported by the report data that was generated.
    """

    http_method_names: ClassVar[list[str]] = ["post", "head", "options"]

    def post(self, request, *args, **kwargs):
        started_at = time.perf_counter()
        if not self.has_access(request):
            return JsonResponse({"error": "Forbidden"}, status=403)

        try:
            payload = json.loads(request.body.decode("utf-8"))
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        question = (payload.get("question") or "").strip()
        if not question:
            return JsonResponse({"error": "question is required"}, status=400)

        backend = self.get_backend()
        if backend.__class__.__name__ == "EchoBackend" and not SLICK_REPORTING_SETTINGS.get("LLM_BACKEND"):
            return JsonResponse(
                {
                    "error": (
                        "No LLM backend configured. Set SLICK_REPORTING_SETTINGS['LLM_BACKEND'] "
                        "and ['LLM_BACKEND_OPTIONS'] to enable the assistant."
                    )
                },
                status=400,
            )

        plain_text = bool(SLICK_REPORTING_SETTINGS.get("LLM_PLAIN_TEXT_RESPONSE"))
        try:
            report_config = self.plan(request, question, backend, plain_text)
            report_data = self.run_report(request, report_config)
            answer_json = self.answer(question, report_config, report_data, backend, plain_text)
        except AskFailed as failure:
            return JsonResponse(failure.body, status=failure.status)

        duration = time.perf_counter() - started_at
        response_data = {
            "answer": answer_json.get("answer", ""),
            "reasoning": answer_json.get("reasoning", ""),
            "proofs": answer_json.get("proofs", []),
            "report_config": report_config,
            "report_data": report_data,
            "duration": round(duration, 3),
        }
        logger.debug("AskLLMView completed in %.3fs", duration)  # pragma: no mutate
        return JsonResponse(response_data)

    def has_access(self, request):
        """Whether ``request`` may ask; ``REPORT_VIEW_ACCESS_FUNCTION`` decides by default."""
        return llm_access_check(request)

    def get_backend(self):
        """Return the LLM backend that answers this question."""
        return get_llm_backend()

    def plan(self, request, question, backend, plain_text):
        """Stage 1: ask the LLM for a report configuration over the listed models the user may view."""
        try:
            catalog = build_reporting_catalog(request)
        except ImproperlyConfigured as exc:
            raise AskFailed(400, error=str(exc)) from exc
        if not catalog["models"]:
            raise AskFailed(403, error="Forbidden")
        plan_prompt_text = plan_prompt(question, catalog, plain_text=plain_text)
        logger.debug("Planning prompt length: %d", len(plan_prompt_text))
        plan_response_text = complete(backend, plan_prompt_text)
        logger.debug("Plan response text: %s", plan_response_text)
        plan = parse_llm_plain_text_plan(plan_response_text) if plain_text else parse_llm_json(plan_response_text)
        if not isinstance(plan, dict):
            raise AskFailed(502, error="Could not parse LLM plan response")
        if not plan.get("report"):
            raise AskFailed(
                400, error="The assistant could not build a report for this question", thinking=plan.get("thinking", "")
            )
        return plan["report"]

    def run_report(self, request, report_config):
        """Stage 2: run the configuration as the user, inside the listed models."""
        try:
            return run_llm_report_config(report_config, request)
        except PermissionDenied as exc:
            raise AskFailed(403, error="Forbidden") from exc
        except ValidationError as exc:
            raise AskFailed(400, error=_validation_message(exc), report_config=report_config) from exc
        except Exception as exc:
            logger.exception("Failed to execute LLM report config: %s", report_config)  # pragma: no mutate
            raise AskFailed(400, error="Could not run the report.", report_config=report_config) from exc

    def answer(self, question, report_config, report_data, backend, plain_text):
        """Stage 3: ask the LLM to answer from the report rows, keyed by column label; the response keeps the data."""
        labels = answer_labels(report_data["columns"])
        rows = ReportGenerator.columns_to_rows(report_data["data"])
        reports_for_answer = [
            {
                "config": report_config,
                "data": [{labels.get(name, name): value for name, value in row.items()} for row in rows],
                "columns": list(labels.values()),
            }
        ]
        answer_response_text = complete(backend, answer_prompt(question, reports_for_answer, plain_text=plain_text))
        logger.debug("Answer response text: %s", answer_response_text)
        if plain_text:
            answer_json = parse_llm_plain_text_answer(answer_response_text)
        else:
            answer_json = parse_llm_json(answer_response_text)
        if not isinstance(answer_json, dict):
            return {"answer": "The assistant returned an unreadable answer."}
        return answer_json

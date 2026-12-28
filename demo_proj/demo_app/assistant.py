"""
"Ask the data" for every visitor of the demo: limits per visitor, per day and per minute, a log of every question,
and free OpenRouter models that hand a busy question to the next one. Numbers live in ``settings.ASK_THE_DATA``.
"""

import json
import logging
import secrets
import time
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone

from slick_reporting.llm.backends import OpenRouterBackend
from slick_reporting.llm.introspection import get_catalog_models
from slick_reporting.llm.views import AskLLMView

from .models import AssistantQuestion

logger = logging.getLogger(__name__)

OFF_MESSAGE = "The assistant is off on this site."
BUSY_MESSAGE = "The assistant is answering other visitors right now; please try again in a minute."
DAY_MESSAGE = "The assistant has answered all the questions it can today; please come back tomorrow."
VISITOR_MESSAGE = "You have asked the most questions one visitor can ask today; please come back tomorrow."
VISITOR_SESSION_KEY = "ask_the_data_visitor"


class ListedModelsViewBackend:
    """An authentication backend that grants every visitor the view permission on LLM_CATALOG_MODELS, and no other."""

    def authenticate(self, request, **credentials):
        """Log nobody in."""

    def has_perm(self, user_obj, perm, obj=None):
        """True for ``<app>.view_<model>`` of a listed model."""
        return perm in {f"{m._meta.app_label}.view_{m._meta.model_name}" for m in get_catalog_models()}


class FallbackOpenRouterBackend(OpenRouterBackend):
    """
    OpenRouter backend that asks the next of ``models`` when one refuses or fails.

    One instance serves one question: ``max_requests`` and ``deadline`` (seconds) cap its requests across both stages.
    ``answer_extra_payload`` replaces keys of ``extra_payload`` for the answer stage.
    """

    #: A model gets a request only with this many seconds left before the deadline.
    min_request_seconds = 5

    def __init__(self, models, max_requests=4, deadline=45, answer_extra_payload=None, **options):
        """Start with the first model; ``options`` are the OpenRouterBackend options."""
        super().__init__(model=models[0], **options)
        self.answer_extra_payload = dict(answer_extra_payload or {})
        self.models = list(models)
        self.max_requests = max_requests
        self.deadline = deadline
        self.request_timeout = options.get("timeout", 30)
        self.requests = 0
        self.models_used = []
        self.models_tried = []
        self.started = time.monotonic()

    def complete(self, prompt):
        """Return the first answer of the models in turn, from the one that answered last; raise when none answers."""
        start = self.models.index(self.models_used[-1]) if self.models_used else 0
        last_error = None
        for model in self.models[start:] + self.models[:start]:
            remaining = self.deadline - (time.monotonic() - self.started)
            if self.requests >= self.max_requests or remaining < self.min_request_seconds:
                break
            self.model, self.requests = model, self.requests + 1
            self.models_tried.append(model)
            self.options["timeout"] = min(self.request_timeout, remaining)
            try:
                text = super().complete(prompt)
            except Exception as exc:  # noqa: BLE001 - any refusal (429, 5xx, timeout) hands the question on
                logger.info("Model %s did not answer: %s", model, exc)
                last_error = exc
                continue
            if text.strip():
                self.models_used.append(model)
                return text
            last_error = ValueError(f"{model} returned an empty answer")
        raise RuntimeError(f"No model answered within {self.requests} requests") from last_error


def models_label(backend):
    """The models that answered, else the ones that were tried and refused."""
    used = list(dict.fromkeys(getattr(backend, "models_used", [])))
    tried = list(dict.fromkeys(getattr(backend, "models_tried", [])))
    return ", ".join(used) if used else ", ".join(tried) + (" (none answered)" if tried else "")


def visitor_mark(request):
    """A random mark kept in the visitor's session; it tells visitors apart without their address."""
    mark = request.session.get(VISITOR_SESSION_KEY)
    if not mark:
        mark = request.session[VISITOR_SESSION_KEY] = secrets.token_hex(8)
    return mark


def reserve(visitor, question):
    """Log ``question`` as pending and return it, or return the sentence of the limit it reaches."""
    limits = settings.ASK_THE_DATA
    now = timezone.now()
    questions = AssistantQuestion.objects
    with transaction.atomic():
        questions.filter(created_at__lt=now - timedelta(days=limits["KEEP_DAYS"])).delete()
        in_flight = questions.filter(
            status=AssistantQuestion.Status.PENDING, created_at__gte=now - timedelta(seconds=2 * limits["DEADLINE"])
        )
        last_minute = questions.filter(created_at__gte=now - timedelta(minutes=1))
        if in_flight.count() >= limits["IN_FLIGHT"] or last_minute.count() >= limits["PER_MINUTE"]:
            return BUSY_MESSAGE
        today = questions.filter(created_at__gte=now.replace(hour=0, minute=0, second=0, microsecond=0))
        if today.count() >= limits["ALL_VISITORS_PER_DAY"]:
            return DAY_MESSAGE
        if today.filter(visitor=visitor).count() >= limits["PER_VISITOR_PER_DAY"]:
            return VISITOR_MESSAGE
        return questions.create(visitor=visitor, question=question)


class AskTheDataView(AskLLMView):
    """The assistant for every visitor, within the limits of ``settings.ASK_THE_DATA``; every question is logged."""

    def has_access(self, request):
        """Every visitor may ask; the limits and the listed models' view permission hold."""
        return True

    def get_backend(self):
        """Keep the backend to log the models that answered."""
        self.backend = super().get_backend()
        return self.backend

    def answer(self, question, report_config, report_data, backend, plain_text):
        """Ask the answer stage with the backend's answer payload: a small reasoning budget in the demo."""
        if getattr(backend, "answer_extra_payload", None):
            backend.extra_payload = {**backend.extra_payload, **backend.answer_extra_payload}
        return super().answer(question, report_config, report_data, backend, plain_text)

    def post(self, request, *args, **kwargs):
        """Reserve a log entry within the limits, answer, then complete the entry."""
        if not settings.ASK_THE_DATA["ON"]:
            return JsonResponse({"error": OFF_MESSAGE}, status=503)
        try:
            question = (json.loads(request.body.decode("utf-8")).get("question") or "").strip()
        except (ValueError, AttributeError):
            question = ""
        if not question:
            return super().post(request, *args, **kwargs)
        entry = reserve(visitor_mark(request), question[:2000])
        if isinstance(entry, str):
            return JsonResponse({"error": entry}, status=429)
        started_at = time.perf_counter()
        response = None
        try:
            response = super().post(request, *args, **kwargs)
        finally:
            body = json.loads(response.content) if response is not None else {"error": "The view raised."}
            entry.answer = body.get("answer", "")
            entry.report_config = body.get("report_config")
            entry.error = body.get("error", "")
            entry.model = models_label(getattr(self, "backend", None))
            entry.seconds = round(time.perf_counter() - started_at, 3)
            ok = response is not None and response.status_code == 200
            entry.status = AssistantQuestion.Status.ANSWERED if ok else AssistantQuestion.Status.FAILED
            entry.save()
        return response

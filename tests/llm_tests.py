import json
import os
import socket
import threading
import time
from typing import ClassVar
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured, PermissionDenied, ValidationError
from django.test import RequestFactory, TestCase, override_settings
from django.urls import path, include
from django.utils.translation import gettext_lazy

from slick_reporting.llm import prompts
from slick_reporting.llm.backends import (
    OPENROUTER_DEFAULT_MODEL,
    EchoBackend,
    OpenAICompatibleBackend,
    OpenRouterBackend,
    get_llm_backend,
)
from slick_reporting.llm.executor import (
    _normalize_llm_columns,
    clean_json_output,
    parse_llm_json,
    parse_llm_plain_text_answer,
    parse_llm_plain_text_plan,
    prepare_filters,
    run_llm_report_config,
)
from slick_reporting.llm.introspection import build_reporting_catalog, get_catalog_models, resolve_aggregation_method
from slick_reporting.llm.views import AskLLMView, answer_labels
from tests.tests import BaseTestData, columnar_to_rows, year
from tests.models import Client, Product, SimpleSales

#: The assistant's models in these tests; Client is left out where a test needs a model outside the list.
ASSISTANT_MODELS = ["tests.SimpleSales", "tests.Client", "tests.Product"]
ASSISTANT_SETTINGS = {"LLM_CATALOG_MODELS": ASSISTANT_MODELS}


def superuser_request():
    """A request whose user is an unsaved active superuser."""
    request = RequestFactory().post("/dashboard/ask/")
    request.user = get_user_model()(is_superuser=True)
    return request


class CatalogTests(TestCase):
    databases = "__all__"

    def test_catalog_contains_simplesales(self):
        catalog = build_reporting_catalog(superuser_request(), models=["tests.SimpleSales"])
        model_ids = [m["identifier"] for m in catalog["models"]]
        self.assertEqual(model_ids, ["tests.SimpleSales"])
        simplesales = catalog["models"][0]
        self.assertTrue(any(f["name"] == "value" and f["is_numeric"] for f in simplesales["fields"]))
        self.assertTrue(any(f["name"] == "doc_date" and f["is_date"] for f in simplesales["fields"]))
        # Relations to models outside the list, and the ids of other models, stay out of the prompt.
        self.assertFalse(any(f["name"] == "client" for f in simplesales["fields"]))
        self.assertEqual(list(catalog["model_id_map"]), ["tests.SimpleSales"])

    @override_settings(SLICK_REPORTING_SETTINGS=ASSISTANT_SETTINGS)
    def test_catalog_reads_llm_catalog_models(self):
        catalog = build_reporting_catalog(superuser_request())
        self.assertEqual(sorted(m["identifier"] for m in catalog["models"]), sorted(ASSISTANT_MODELS))

    @override_settings(SLICK_REPORTING_SETTINGS={"LLM_CATALOG_MODELS": ["tests.models.Client"]})
    def test_settings_may_name_a_model_by_dotted_path(self):
        self.assertEqual(get_catalog_models(), [Client])

    def test_catalog_without_a_list_fails_closed(self):
        with self.assertRaisesMessage(ImproperlyConfigured, "LLM_CATALOG_MODELS"):
            build_reporting_catalog(superuser_request())

    @override_settings(SLICK_REPORTING_SETTINGS={"LLM_CATALOG_MODELS": ["tests.Nothing"]})
    def test_unknown_listed_model_fails_closed(self):
        with self.assertRaisesMessage(ImproperlyConfigured, "tests.Nothing"):
            get_catalog_models()

    @override_settings(SLICK_REPORTING_SETTINGS=ASSISTANT_SETTINGS)
    def test_catalog_lists_only_models_the_user_may_view(self):
        request = RequestFactory().post("/dashboard/ask/")
        request.user = get_user_model().objects.create_user("viewer", password="x")
        self.assertEqual(build_reporting_catalog(request)["models"], [])


@override_settings(SLICK_REPORTING_SETTINGS={"LLM_CATALOG_MODELS": ["tests.SimpleSales", "tests.Product"]})
class ExecutorListedModelsTests(BaseTestData, TestCase):
    """The executor reads the listed models the user may view, whatever the language model answers."""

    databases = "__all__"

    def run_config(self, **config):
        base = {"report_model": "tests.SimpleSales", "group_by": "product", "columns": ["name"]}
        return run_llm_report_config({**base, **config}, superuser_request())

    def assert_refused(self, error_key, **config):
        with self.assertRaises(ValidationError) as caught:
            self.run_config(**config)
        self.assertIn(error_key, caught.exception.message_dict)

    def test_model_outside_the_list(self):
        self.assert_refused("report_model", report_model="tests.Client", group_by="name", columns=["email"])

    def test_auth_user_is_refused(self):
        self.assert_refused("report_model", report_model="auth.User", group_by="username", columns=["email"])

    def test_dotted_import_path_is_not_imported(self):
        for dotted in ("django.contrib.auth.models.User", "tests.models.SimpleSales", "os.system"):
            with self.subTest(dotted=dotted):
                self.assert_refused("report_model", report_model=dotted)

    def test_relation_into_a_model_outside_the_list(self):
        self.assert_refused("group_by", group_by="client__email")
        self.assert_refused("group_by", group_by="client", columns=["name", "email"])
        self.assert_refused("columns", columns=["name", {"method": "Max", "field": "client__email", "name": "mail"}])
        self.assert_refused(
            "crosstab_field",
            crosstab_field="client__name",
            crosstab_columns=[{"method": "Sum", "field": "value", "name": "value__sum"}],
        )

    def test_filters_over_a_relation_outside_the_list(self):
        self.assert_refused("filters", filters={"client__email__icontains": "@"})
        self.assert_refused("filters", filters={"client__name__startswith": "a"})
        self.assert_refused("filters", filters={"content_type__model": "user"})

    def test_user_without_the_view_right(self):
        request = RequestFactory().post("/dashboard/ask/")
        request.user = self.limited_user
        with self.assertRaises(PermissionDenied):
            run_llm_report_config({"report_model": "tests.SimpleSales", "group_by": "product"}, request)

    def test_explicit_allowed_models_replace_the_setting(self):
        with self.assertRaises(ValidationError) as caught:
            run_llm_report_config(
                {"report_model": "tests.SimpleSales", "group_by": "product"},
                superuser_request(),
                allowed_models=["tests.SimpleSales"],
            )
        self.assertIn("group_by", caught.exception.message_dict)

    def test_a_config_that_is_not_an_object_is_refused(self):
        with self.assertRaises(ValidationError):
            run_llm_report_config(["tests.SimpleSales"], superuser_request())

    def test_language_model_noise_is_dropped(self):
        noisy = {"method": "Sum", "field": "value", "name": "value__sum", "is_summable": True, "verbose_name": None}
        response = self.run_config(
            thinking="unknown key",
            crosstab_compute_remainder=None,
            columns=["product", "product__name", dict(noisy)],
            time_series_pattern="monthly",
            date_field="doc_date",
            time_series_columns=[dict(noisy)],
            crosstab_field="flag",
            crosstab_columns=[dict(noisy, name="flag_value")],
        )
        self.assertEqual(response["columns"][0]["name"], "name")
        self.assertIn("value__sum", response["data"])

    def test_listed_model_runs(self):
        response = self.run_config(columns=["name", {"method": "Sum", "field": "value", "name": "value__sum"}])
        self.assertIn("Product 1", response["data"]["name"])


class ExecutorUnitTests(TestCase):
    databases = "__all__"

    def test_clean_json_output_strips_fences(self):
        text = '```json\n{"a": 1}\n```'
        self.assertEqual(clean_json_output(text), '{"a": 1}')

    def test_parse_llm_json(self):
        self.assertEqual(parse_llm_json('{"b": 2}'), {"b": 2})
        self.assertIsNone(parse_llm_json("not json"))

    def test_resolve_aggregation_method(self):
        from django.db.models import Sum

        self.assertEqual(resolve_aggregation_method("Sum"), Sum)
        self.assertEqual(resolve_aggregation_method(Sum), Sum)
        self.assertIsNone(resolve_aggregation_method("Unknown"))

    def test_prepare_filters_resolves_labels_to_ids(self):
        product = Product.objects.create(name="Widget Z", slug="widget-z", category="small", notes="n")
        kw_filters = prepare_filters(SimpleSales, {"product_id__in": [str(product.pk)]})[1]
        self.assertEqual(kw_filters["product_id__in"], [product.pk])

    def test_prepare_filters_resolves_name_labels_in__in(self):
        product = Product.objects.create(name="Widget Z", slug="widget-z", category="small", notes="n")
        kw_filters = prepare_filters(SimpleSales, {"product_id__in": ["Widget Z"]})[1]
        self.assertEqual(kw_filters["product_id__in"], [product.pk])

    def test_prepare_filters_resolves_relation_name_labels_in__in(self):
        product = Product.objects.create(name="Widget Z", slug="widget-z", category="small", notes="n")
        kw_filters = prepare_filters(SimpleSales, {"product__in": ["Widget Z"]})[1]
        self.assertEqual(kw_filters["product__in"], [product.pk])

    def test_prepare_filters_resolves_bare_id_string(self):
        product = Product.objects.create(name="Widget Z", slug="widget-z", category="small", notes="n")
        kw_filters = prepare_filters(SimpleSales, {"product_id": "Widget Z"})[1]
        self.assertEqual(kw_filters["product_id"], product.pk)

    def test_prepare_filters_resolves_through_relation_name(self):
        # A lookup on the relation's *name field* is not a pk lookup: the
        # value must be left as-is, otherwise ``client__name__in=[1]``
        # compares the CharField against an integer and matches nothing.
        client = Client.objects.create(name="Acme")
        kw_filters = prepare_filters(SimpleSales, {"client__name__in": ["Acme"]})[1]
        self.assertEqual(kw_filters["client__name__in"], ["Acme"])
        # While a pk-targeting lookup on the same relation still resolves.
        kw_filters = prepare_filters(SimpleSales, {"client__id__in": ["Acme"]})[1]
        self.assertEqual(kw_filters["client__id__in"], [client.pk])

    def test_prepare_filters_bare_relation_still_resolves(self):
        product = Product.objects.create(name="Widget Z", slug="widget-z", category="small", notes="n")
        kw_filters = prepare_filters(SimpleSales, {"product__name": "Widget Z", "product_id__in": ["Widget Z"]})[1]
        # Concrete-field filter keeps the string ...
        self.assertEqual(kw_filters["product__name"], "Widget Z")
        # ... while the relation-id filter resolves the label to the pk.
        self.assertEqual(kw_filters["product_id__in"], [product.pk])

    def test_normalize_columns_bare_fk_group_by(self):
        # Bare-FK group_by reads columns on the related model and adds its label column, so the echo goes.
        self.assertEqual(_normalize_llm_columns(["product", "sku"], "product"), ["sku"])
        self.assertEqual(_normalize_llm_columns(["product__name", "name"], "product"), ["name"])

    def test_normalize_columns_fk_path_group_by_kept(self):
        # FK-path group_by (client__country) stays on the report model, so the
        # echo column must be left as the path, not rewritten to "name".
        self.assertEqual(
            _normalize_llm_columns(["client__country", "value"], "client__country"),
            ["client__country", "value"],
        )

    def test_parse_plain_text_plan_group_by(self):
        text = """
THINKING: sum value by product
REPORT_MODEL: demo_app.SalesTransaction
DATE_FIELD: date
START_DATE: 2026-01-01
END_DATE: 2026-12-31
GROUP_BY: product
COLUMNS: name, Sum(value)
TIME_SERIES_PATTERN:
TIME_SERIES_COLUMNS:
FILTERS:
"""
        plan = parse_llm_plain_text_plan(text)
        self.assertEqual(plan["report"]["report_model"], "demo_app.SalesTransaction")
        self.assertEqual(plan["report"]["group_by"], "product")
        self.assertEqual(plan["report"]["columns"], ["name", {"method": "Sum", "field": "value", "name": "value__sum"}])

    def test_parse_plain_text_plan_filter_and_time_series(self):
        text = """
REPORT_MODEL: demo_app.SalesTransaction
DATE_FIELD: date
START_DATE: 2026-01-01
END_DATE: 2026-12-31
GROUP_BY: product
COLUMNS: name
TIME_SERIES_PATTERN: monthly
TIME_SERIES_COLUMNS: Sum(value)
FILTERS: product_id__in=Product 1,Product 2
"""
        plan = parse_llm_plain_text_plan(text)
        self.assertEqual(plan["report"]["time_series_pattern"], "monthly")
        self.assertEqual(
            plan["report"]["time_series_columns"], [{"method": "Sum", "field": "value", "name": "value__sum"}]
        )
        self.assertEqual(plan["report"]["filters"], {"product_id__in": ["Product 1", "Product 2"]})

    def test_parse_plain_text_answer(self):
        text = """
ANSWER: Product 1 sold a lot.
REASONING: Summed value over the period.
PROOF_TITLE: Product totals
PROOF_REPORT_MODEL: demo_app.SalesTransaction
PROOF_SUMMARY: Totals
PROOF_KEY_NUMBERS: Total: 100; Count: 5
"""
        answer = parse_llm_plain_text_answer(text)
        self.assertEqual(answer["answer"], "Product 1 sold a lot.")
        self.assertEqual(answer["reasoning"], "Summed value over the period.")
        self.assertEqual(answer["proofs"][0]["key_numbers"], {"Total": 100, "Count": 5})


@override_settings(SLICK_REPORTING_SETTINGS=ASSISTANT_SETTINGS)
class ReportConfigExecutionTests(BaseTestData, TestCase):
    databases = "__all__"

    def test_run_llm_report_config_group_by(self):
        config = {
            "report_model": "tests.SimpleSales",
            "date_field": "doc_date",
            "start_date": "{year}-01-01".format(year=year),
            "end_date": "{year}-04-01".format(year=year),
            "group_by": "product",
            "columns": [
                "name",
                {"method": "Sum", "field": "value", "name": "value__sum"},
            ],
            "filters": {"product_id__in": [self.product1.pk]},
        }
        response = run_llm_report_config(config, superuser_request())
        self.assertEqual(response["report_slug"], "dynamic_report")
        names = [row["name"] for row in columnar_to_rows(response["data"])]
        self.assertIn("Product 1", names)

    def test_run_llm_report_config_time_series(self):
        config = {
            "report_model": "tests.SimpleSales",
            "date_field": "doc_date",
            "start_date": "{year}-01-01".format(year=year),
            "end_date": "{year}-04-01".format(year=year),
            "group_by": "client",
            "columns": ["name"],
            "time_series_pattern": "monthly",
            "time_series_columns": [{"method": "Sum", "field": "value", "name": "value__sum"}],
        }
        response = run_llm_report_config(config, superuser_request())
        self.assertTrue(response["data"])
        self.assertTrue(response["metadata"]["time_series_column_names"])

    def test_run_llm_report_config_explicit_nulls(self):
        # LLMs emit explicit nulls for unused keys (observed on gemma-4-12b);
        # none of them may break the executor.
        config = {
            "report_model": "tests.SimpleSales",
            "date_field": None,
            "start_date": None,
            "end_date": None,
            "group_by": "client__name",
            "columns": ["client__name", {"method": "Sum", "field": "value", "name": "value__sum"}],
            "time_series_pattern": None,
            "time_series_columns": None,
            "crosstab_columns": None,
            "filters": {},
        }
        response = run_llm_report_config(config, superuser_request())
        self.assertTrue(response["data"])

    def test_run_llm_report_config_fk_path_group_by_and_column(self):
        # FK-path group_by with the path echoed as a column (the eval's
        # "country-total" scenario): data stays on the report model.
        config = {
            "report_model": "tests.SimpleSales",
            "date_field": "doc_date",
            "start_date": "{year}-01-01".format(year=year),
            "end_date": "{year}-04-01".format(year=year),
            "group_by": "client__name",
            "columns": [
                "client__name",
                {"method": "Sum", "field": "value", "name": "value__sum"},
            ],
        }
        response = run_llm_report_config(config, superuser_request())
        names = [row["client__name"] for row in columnar_to_rows(response["data"])]
        self.assertIn(self.client1.name, names)


class _FakeHTTPResponse:
    """Minimal context-manager response for mocked urllib.request.urlopen calls."""

    fp = None

    def __init__(self, payload):
        self._body = json.dumps(payload).encode("utf-8")
        self.status = 200

    def read1(self, size):
        chunk, self._body = self._body[:size], self._body[size:]
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _chat_response(content):
    return _FakeHTTPResponse({"choices": [{"message": {"content": content}}]})


class BackendTests(TestCase):
    def test_echo_backend(self):
        backend = EchoBackend()
        self.assertEqual(backend.complete("hello"), "hello")

    def test_openai_backend_payload(self):
        with patch("urllib.request.urlopen", return_value=_chat_response('{"a": 1}')):
            backend = OpenAICompatibleBackend(
                api_url="https://api.example.com/v1/chat/completions",
                api_key="test-key",
                model="gpt-4o-mini",
            )
            result = backend.complete('{"a": 1}')
            self.assertEqual(result, '{"a": 1}')

    def test_base_url_resolution(self):
        backend = OpenAICompatibleBackend(base_url="https://api.example.com/v1/", api_key="k", model="m")
        self.assertEqual(backend.api_url, "https://api.example.com/v1/chat/completions")
        # An explicit api_url always wins over base_url.
        backend = OpenAICompatibleBackend(
            base_url="https://api.example.com/v1",
            api_url="https://other.example.com/chat/completions",
            api_key="k",
            model="m",
        )
        self.assertEqual(backend.api_url, "https://other.example.com/chat/completions")

    def test_api_key_env_resolution(self):
        with patch.dict(os.environ, {"MY_LLM_KEY": "secret-from-env"}, clear=True):
            backend = OpenAICompatibleBackend(
                base_url="https://api.example.com/v1", api_key_env="MY_LLM_KEY", model="m"
            )
        self.assertEqual(backend.api_key, "secret-from-env")
        # A literal api_key wins over the env var.
        with patch.dict(os.environ, {"MY_LLM_KEY": "secret-from-env"}, clear=True):
            backend = OpenAICompatibleBackend(
                base_url="https://api.example.com/v1", api_key_env="MY_LLM_KEY", api_key="literal", model="m"
            )
        self.assertEqual(backend.api_key, "literal")

    def test_missing_url_or_model_raise(self):
        with self.assertRaises(ValueError):
            OpenAICompatibleBackend(api_key="k", model="m")
        with self.assertRaises(ValueError):
            OpenAICompatibleBackend(base_url="https://api.example.com/v1", api_key="k")

    def test_openrouter_backend_defaults(self):
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "or-key"}, clear=True):
            backend = OpenRouterBackend()
        self.assertEqual(backend.api_url, "https://openrouter.ai/api/v1/chat/completions")
        self.assertEqual(backend.api_key, "or-key")
        self.assertEqual(backend.model, OPENROUTER_DEFAULT_MODEL)

    def test_openrouter_attribution_headers(self):
        backend = OpenRouterBackend(api_key="k", model="m", site_url="https://example.com", app_name="Demo")
        self.assertEqual(backend.extra_headers["HTTP-Referer"], "https://example.com")
        self.assertEqual(backend.extra_headers["X-Title"], "Demo")

    def test_openrouter_backend_payload(self):
        """Mocked OpenRouter round trip: URL, auth header, model and extra_payload."""
        captured = {}

        def fake_urlopen(req, timeout=None):
            captured["url"] = req.full_url
            captured["auth"] = req.get_header("Authorization")
            captured["payload"] = json.loads(req.data.decode("utf-8"))
            return _chat_response('{"ok": true}')

        backend = OpenRouterBackend(
            api_key="or-key",
            model="google/gemma-4-31b-it:free",
            extra_payload={"reasoning": {"effort": "low"}},
        )
        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            result = backend.complete("Return the JSON configuration.")

        self.assertEqual(result, '{"ok": true}')
        self.assertEqual(captured["url"], "https://openrouter.ai/api/v1/chat/completions")
        self.assertEqual(captured["auth"], "Bearer or-key")
        self.assertEqual(captured["payload"]["model"], "google/gemma-4-31b-it:free")
        self.assertEqual(captured["payload"]["reasoning"], {"effort": "low"})
        self.assertEqual(
            captured["payload"]["messages"], [{"role": "user", "content": "Return the JSON configuration."}]
        )

    def test_reply_trickling_past_the_timeout_raises(self):
        """``timeout`` bounds the whole reply: a byte every 0.1 s does not keep it alive."""

        class Trickle(_FakeHTTPResponse):
            def read1(self, size):
                time.sleep(0.1)
                return b" "

        backend = OpenRouterBackend(api_key="or-key", model="m", timeout=0.3)
        started = time.monotonic()
        message = "^The language model's reply did not arrive within the timeout[.]$"
        with patch("urllib.request.urlopen", return_value=Trickle({})), self.assertRaisesRegex(TimeoutError, message):
            backend.complete("hi")
        self.assertLess(time.monotonic() - started, 1)

    def test_reply_stalling_after_a_late_byte_ends_at_the_timeout(self):
        """A real server sends one byte at 0.8 s and stalls: the reply ends at the 1 s timeout, not one read later."""
        server = socket.create_server(("127.0.0.1", 0))
        stop = threading.Event()

        def serve():
            connection, _ = server.accept()
            connection.recv(65536)
            connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n")
            time.sleep(0.8)
            connection.sendall(b" ")
            stop.wait(3)
            connection.close()

        thread = threading.Thread(target=serve)
        thread.start()
        url = f"http://127.0.0.1:{server.getsockname()[1]}/v1"
        backend = OpenAICompatibleBackend(base_url=url, model="m", api_key="k", timeout=1)
        started = time.monotonic()
        try:
            with self.assertRaises(TimeoutError):
                backend.complete("hi")
            self.assertLess(time.monotonic() - started, 1.4)
        finally:
            stop.set()
            thread.join()
            server.close()

    def test_reply_in_chunks_is_read_whole(self):
        """A reply arriving in several chunks within the timeout is joined."""

        class Chunks(_FakeHTTPResponse):
            def read1(self, size):
                return super().read1(7)

        with patch("urllib.request.urlopen", return_value=Chunks({"choices": [{"message": {"content": "whole"}}]})):
            self.assertEqual(OpenRouterBackend(api_key="or-key", model="m").complete("hi"), "whole")

    def test_openrouter_backend_null_content(self):
        # Some providers return explicit null content; treat it as empty text.
        def fake_urlopen(req, timeout=None):
            return _FakeHTTPResponse({"choices": [{"message": {"content": None}}]})

        backend = OpenRouterBackend(api_key="or-key", model="m")
        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            self.assertEqual(backend.complete("hi"), "")

    def test_get_llm_backend_autodetects_openrouter(self):
        with patch("slick_reporting.llm.backends.SLICK_REPORTING_SETTINGS", {}):
            with patch.dict(os.environ, {"OPENROUTER_API_KEY": "or-key"}, clear=True):
                backend = get_llm_backend()
        self.assertIsInstance(backend, OpenRouterBackend)
        self.assertEqual(backend.api_key, "or-key")
        self.assertEqual(backend.model, OPENROUTER_DEFAULT_MODEL)

    def test_get_llm_backend_autodetects_openai(self):
        with patch("slick_reporting.llm.backends.SLICK_REPORTING_SETTINGS", {}):
            with patch.dict(os.environ, {"OPENAI_API_KEY": "oa-key"}, clear=True):
                backend = get_llm_backend()
        self.assertIsInstance(backend, OpenAICompatibleBackend)
        self.assertNotIsInstance(backend, OpenRouterBackend)
        self.assertEqual(backend.api_url, "https://api.openai.com/v1/chat/completions")

    def test_get_llm_backend_falls_back_to_echo(self):
        with patch("slick_reporting.llm.backends.SLICK_REPORTING_SETTINGS", {}):
            with patch.dict(os.environ, {}, clear=True):
                backend = get_llm_backend()
        self.assertIsInstance(backend, EchoBackend)

    def test_get_llm_backend_respects_configured_backend(self):
        settings_dict = {
            "LLM_BACKEND": "slick_reporting.llm.backends.OpenRouterBackend",
            "LLM_BACKEND_OPTIONS": {"api_key": "or-key", "model": "some/model:free"},
        }
        with patch("slick_reporting.llm.backends.SLICK_REPORTING_SETTINGS", settings_dict):
            backend = get_llm_backend()
        self.assertIsInstance(backend, OpenRouterBackend)
        self.assertEqual(backend.model, "some/model:free")


@override_settings(ROOT_URLCONF="tests.llm_tests", SLICK_REPORTING_SETTINGS=ASSISTANT_SETTINGS)
class AskLLMViewTests(BaseTestData, TestCase):
    databases = "__all__"

    def setUp(self):
        super().setUp()
        self.url = "/dashboard/ask/"
        self.user.is_superuser = True
        self.user.save()
        self.client.force_login(self.user)

    def _mock_backend_response(self, plan_json, answer_json):
        class FakeBackend:
            _calls = []

            def complete(self, prompt):
                self._calls.append(prompt)
                if "Available catalog" in prompt:
                    return json.dumps(plan_json)
                return json.dumps(answer_json)

        return FakeBackend()

    @override_settings(
        SLICK_REPORTING_SETTINGS={
            "LLM_BACKEND": "tests.llm_tests.FakeBackend",
            "LLM_BACKEND_OPTIONS": {},
            "LLM_CATALOG_MODELS": ASSISTANT_MODELS,
            "JQUERY_URL": "https://code.jquery.com/jquery-3.7.0.min.js",
        }
    )
    def test_ask_endpoint_returns_answer(self):
        plan = {
            "thinking": "Group by product and sum value",
            "report": {
                "report_model": "tests.SimpleSales",
                "date_field": "doc_date",
                "start_date": "{year}-01-01".format(year=year),
                "end_date": "{year}-04-01".format(year=year),
                "group_by": "product",
                "columns": [
                    "name",
                    {"method": "Sum", "field": "value", "name": "value__sum"},
                ],
                "filters": {"product_id__in": [self.product1.pk]},
            },
        }
        answer = {
            "answer": "Product 1 sold a lot.",
            "reasoning": "Summed value over the period.",
            "proofs": [{"title": "Product totals", "summary": "Totals", "key_numbers": {"Total": 100}}],
        }

        fake_backend = self._mock_backend_response(plan, answer)
        # Patch the backend loader instead of relying on import_string for a test-only class.
        with patch("slick_reporting.llm.views.get_llm_backend", return_value=fake_backend):
            response = self.client.post(
                self.url,
                data=json.dumps({"question": "How much did Product 1 sell?"}),
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["answer"], "Product 1 sold a lot.")
        self.assertIn("report_data", data)
        self.assertEqual(data["report_config"]["report_model"], "tests.SimpleSales")

    def ask(self, backend):
        """POST a question with ``backend`` answering both stages."""
        with patch("slick_reporting.llm.views.get_llm_backend", return_value=backend):
            return self.client.post(self.url, data=json.dumps({"question": "q"}), content_type="application/json")

    def test_plan_on_a_model_outside_the_list_returns_no_rows(self):
        plan = {"report": {"report_model": "auth.User", "group_by": "username", "columns": ["email"]}}
        response = self.ask(self._mock_backend_response(plan, {"answer": "users"}))
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("report_data", response.json())
        self.assertNotIn(self.user.username, response.content.decode())

    @override_settings(
        SLICK_REPORTING_SETTINGS={**ASSISTANT_SETTINGS, "REPORT_VIEW_ACCESS_FUNCTION": lambda view, request=None: True}
    )
    def test_user_without_view_rights_is_refused_before_the_language_model(self):
        self.client.force_login(self.limited_user)
        backend = self._mock_backend_response({}, {})
        backend._calls.clear()
        response = self.ask(backend)
        self.assertEqual((response.status_code, response.json()), (403, {"error": "Forbidden"}))
        self.assertEqual(backend._calls, [])

    def test_refusal_names_the_spec_key(self):
        plan = {"report": {"report_model": "auth.User", "group_by": "username"}}
        body = self.ask(self._mock_backend_response(plan, {})).json()
        self.assertTrue(body["error"].startswith("report_model: Model auth.User is not available"), body)
        self.assertEqual(body["report_config"], plan["report"])

    def test_refusal_lists_every_message(self):
        plan = {"report": {"report_model": "tests.SimpleSales", "group_by": "nope", "filters": {"a": 1, "b": 2}}}
        error = self.ask(self._mock_backend_response(plan, {})).json()["error"]
        self.assertEqual(
            error,
            "filters: Unknown field 'a' on tests.SimpleSales (in 'a'). Unknown field 'b' on tests.SimpleSales (in 'b')."
            " group_by: Unknown field 'nope' on tests.SimpleSales (in 'nope').",
        )

    SALES_PLAN: ClassVar[dict] = {
        "report": {
            "report_model": "tests.SimpleSales",
            "group_by": "product",
            "columns": ["name", {"method": "Sum", "field": "value", "name": "value__sum"}],
        }
    }

    def recording_backend(self, plan_text, answer_text):
        """A backend that answers the plan and the answer prompt with the given texts and keeps the prompts."""
        calls = []

        class Backend:
            def complete(self, prompt):
                calls.append(prompt)
                return plan_text if "Available catalog" in prompt else answer_text

        return Backend(), calls

    def test_full_response(self):
        proofs = [{"title": "T"}]
        backend, calls = self.recording_backend(
            json.dumps(self.SALES_PLAN), json.dumps({"reasoning": "R", "proofs": proofs})
        )
        with patch("slick_reporting.llm.views.get_llm_backend", return_value=backend):
            response = self.client.post(
                self.url, data=json.dumps({"question": "Sales per product?"}), content_type="application/json"
            )
        data = response.json()
        self.assertEqual(
            {key: data[key] for key in ("answer", "reasoning", "proofs", "report_config")},
            {"answer": "", "reasoning": "R", "proofs": proofs, "report_config": self.SALES_PLAN["report"]},
        )
        self.assertIn("Product 1", data["report_data"]["data"]["name"])
        self.assertIsInstance(data["duration"], float)
        self.assertTrue(0 <= data["duration"] < 60)
        self.assertEqual(data["duration"], round(data["duration"], 3))
        self.assertTrue(calls[0].startswith(prompts.PLAN_SYSTEM_PROMPT))
        self.assertTrue(calls[1].startswith(prompts.ANSWER_SYSTEM_PROMPT))
        self.assertTrue(all("User question: Sales per product?" in call for call in calls))
        self.assertIn('"report_model": "tests.SimpleSales"', calls[1])

    def test_answer_rows_are_keyed_by_column_label(self):
        """The answer prompt names each monthly value by its period label, not by the TS column name."""
        plan = {
            "report": {
                **self.SALES_PLAN["report"],
                "date_field": "doc_date",
                "start_date": "2020-01-01",
                "end_date": "2020-03-31",
                "time_series_pattern": "monthly",
                "time_series_columns": [{"method": "Sum", "field": "value", "name": "value__sum"}],
            }
        }
        backend, calls = self.recording_backend(json.dumps(plan), json.dumps({"answer": "A"}))
        self.assertEqual(self.ask(backend).status_code, 200)
        self.assertIn("January 2020", calls[1])
        self.assertNotIn("value__sumTS", calls[1])
        self.assertIn('"data": [', calls[1])

    def test_answer_row_key_without_a_column_keeps_its_name(self):
        """A row value with no column entry stays under its own name in the answer prompt."""
        backend, calls = self.recording_backend("", json.dumps({"answer": "A"}))
        report_data = {"columns": [{"name": "a", "verbose_name": "Total"}], "data": {"a": [1], "extra": [2]}}
        AskLLMView().answer("q?", {}, report_data, backend, False)
        self.assertIn('"Total": 1', calls[0])
        self.assertIn('"extra": 2', calls[0])

    def test_answer_labels(self):
        """Labels are strings; a label two columns share keeps each column's name."""
        columns = [
            {"name": "a", "verbose_name": gettext_lazy("Total")},
            {"name": "b", "verbose_name": "Total"},
            {"name": "c", "verbose_name": ""},
        ]
        self.assertEqual(answer_labels(columns), {"a": "Total (a)", "b": "Total (b)", "c": "c"})

    @override_settings(SLICK_REPORTING_SETTINGS={**ASSISTANT_SETTINGS, "LLM_PLAIN_TEXT_RESPONSE": True})
    def test_plain_text_mode(self):
        plan = "REPORT_MODEL: tests.SimpleSales\nGROUP_BY: product\nCOLUMNS: name, Sum(value)"
        backend, calls = self.recording_backend(plan, "ANSWER: plain\nREASONING: summed")
        data = self.ask(backend).json()
        self.assertEqual((data["answer"], data["reasoning"]), ("plain", "summed"))
        self.assertTrue(calls[0].startswith(prompts.PLAN_PLAIN_TEXT_SYSTEM_PROMPT))
        self.assertTrue(calls[1].startswith(prompts.ANSWER_PLAIN_TEXT_SYSTEM_PROMPT))

    @override_settings(
        SLICK_REPORTING_SETTINGS={**ASSISTANT_SETTINGS, "REPORT_VIEW_ACCESS_FUNCTION": lambda view, request=None: True}
    )
    def test_report_reaching_a_model_the_user_may_not_view(self):
        from django.contrib.auth.models import Permission

        self.limited_user.user_permissions.add(Permission.objects.get(codename="view_simplesales"))
        self.client.force_login(self.limited_user)
        response = self.ask(self._mock_backend_response(self.SALES_PLAN, {}))
        self.assertEqual((response.status_code, response.json()), (403, {"error": "Forbidden"}))

    def test_unreadable_plan(self):
        class TextBackend:
            def complete(self, prompt):
                return "not json"

        response = self.ask(TextBackend())
        self.assertEqual((response.status_code, response.json()), (502, {"error": "Could not parse LLM plan response"}))

    def test_plan_without_a_report_returns_the_thinking(self):
        response = self.ask(self._mock_backend_response({"thinking": "no data for that", "report": None}, {}))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["thinking"], "no data for that")
        response = self.ask(self._mock_backend_response({"report": None}, {}))
        self.assertEqual(
            response.json(), {"error": "The assistant could not build a report for this question", "thinking": ""}
        )

    def test_unexpected_report_error_hides_its_text(self):
        plan = {"report": {"report_model": "tests.SimpleSales", "group_by": "product"}}
        with patch("slick_reporting.llm.views.run_llm_report_config", side_effect=RuntimeError("SQL secret")):
            with self.assertLogs("slick_reporting.llm.views", "ERROR"):
                response = self.ask(self._mock_backend_response(plan, {}))
        self.assertEqual(
            (response.status_code, response.json()),
            (400, {"error": "Could not run the report.", "report_config": plan["report"]}),
        )

    def test_unreadable_answer(self):
        plan = {"report": {"report_model": "tests.SimpleSales", "group_by": "product"}}

        class Backend:
            def complete(self, prompt):
                return json.dumps(plan) if "Available catalog" in prompt else "[1]"

        response = self.ask(Backend())
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(
            (data["answer"], data["reasoning"], data["proofs"]),
            ("The assistant returned an unreadable answer.", "", []),
        )

    def test_backend_failure_reads_as_one_plain_sentence(self):
        class FailingBackend:
            def complete(self, prompt):
                raise RuntimeError("HTTP Error 429: provider says rate limited upstream")

        with self.assertLogs("slick_reporting.llm.views", "ERROR"):
            response = self.ask(FailingBackend())
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("429", response.json()["error"])

    @override_settings(SLICK_REPORTING_SETTINGS={})
    def test_without_a_model_list_the_assistant_says_so(self):
        response = self.ask(self._mock_backend_response({}, {}))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()["error"],
            "The assistant has no models: list them in SLICK_REPORTING_SETTINGS['LLM_CATALOG_MODELS'].",
        )

    def test_ask_endpoint_requires_question(self):
        response = self.client.post(self.url, data=json.dumps({}), content_type="application/json")
        self.assertEqual(response.status_code, 400)

    def test_ask_endpoint_forbidden_for_anon(self):
        self.client.logout()
        response = self.client.post(
            self.url,
            data=json.dumps({"question": "test"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 403)


urlpatterns = [
    path("dashboard/", include("slick_reporting.llm.urls")),
]


@override_settings(ROOT_URLCONF="tests.llm_tests", SLICK_REPORTING_SETTINGS=ASSISTANT_SETTINGS)
class AskLLMViewOpenRouterTests(BaseTestData, TestCase):
    """End-to-end ask flow through the OpenRouter backend with HTTP mocked out."""

    databases = "__all__"

    def setUp(self):
        super().setUp()
        self.url = "/dashboard/ask/"
        self.user.is_superuser = True
        self.user.save()
        self.client.force_login(self.user)

    def test_ask_endpoint_with_openrouter_backend(self):
        plan = {
            "thinking": "Group by product and sum value",
            "report": {
                "report_model": "tests.SimpleSales",
                "date_field": "doc_date",
                "start_date": "{year}-01-01".format(year=year),
                "end_date": "{year}-04-01".format(year=year),
                "group_by": "product",
                "columns": [
                    "name",
                    {"method": "Sum", "field": "value", "name": "value__sum"},
                ],
            },
        }
        answer = {
            "answer": "Product 1 sold a lot.",
            "reasoning": "Summed value over the period.",
            "proofs": [{"title": "Product totals", "summary": "Totals", "key_numbers": {"Total": 100}}],
        }
        captured = []

        def fake_urlopen(req, timeout=None):
            payload = json.loads(req.data.decode("utf-8"))
            is_plan = any("Available catalog" in m.get("content", "") for m in payload["messages"])
            captured.append({"url": req.full_url, "auth": req.get_header("Authorization"), "payload": payload})
            return _chat_response(json.dumps(plan if is_plan else answer))

        backend = OpenRouterBackend(api_key="or-key", model="google/gemma-4-31b-it:free")
        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            with patch("slick_reporting.llm.views.get_llm_backend", return_value=backend):
                response = self.client.post(
                    self.url,
                    data=json.dumps({"question": "How much did Product 1 sell?"}),
                    content_type="application/json",
                )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["answer"], "Product 1 sold a lot.")
        self.assertIn("report_data", data)
        # Both stages (plan + answer) hit the OpenRouter endpoint with the
        # configured model and the bearer key.
        self.assertEqual(len(captured), 2)
        for call in captured:
            self.assertEqual(call["url"], "https://openrouter.ai/api/v1/chat/completions")
            self.assertEqual(call["auth"], "Bearer or-key")
            self.assertEqual(call["payload"]["model"], "google/gemma-4-31b-it:free")


class FakeBackend:
    def __init__(self, **options):
        pass

    def complete(self, prompt):
        if "Available catalog" in prompt:
            return json.dumps(
                {
                    "thinking": "simple",
                    "report": {
                        "report_model": "tests.SimpleSales",
                        "date_field": "doc_date",
                        "start_date": "2024-01-01",
                        "end_date": "2024-04-01",
                        "group_by": "product",
                        "columns": ["name", {"method": "Sum", "field": "value", "name": "value__sum"}],
                    },
                }
            )
        return json.dumps(
            {
                "answer": "Test answer",
                "reasoning": "Test reasoning",
                "proofs": [],
            }
        )

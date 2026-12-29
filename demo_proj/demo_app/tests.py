import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest import skipIf
from unittest.mock import patch
from urllib.error import HTTPError

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.db import connection
from django.test import Client as DjangoClient
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from . import helpers
from .assistant import BUSY_MESSAGE, DAY_MESSAGE, OFF_MESSAGE, VISITOR_MESSAGE, FallbackOpenRouterBackend
from .models import AssistantQuestion, Client, MonthlySalesSummary, Product, ProductCategory, SalesTransaction

try:
    import weasyprint
except (ImportError, OSError):  # OSError: WeasyPrint is installed but its system libraries are missing
    weasyprint = None

ALL_REPORTS = (
    helpers.TUTORIAL + helpers.GROUP_BY + helpers.TIME_SERIES + helpers.CROSSTAB + helpers.PIVOT + helpers.OTHER
)


class DemoData(TestCase):
    """Three products, three clients and their 2024 sales, monthly and regional summaries."""

    @classmethod
    def setUpTestData(cls):
        cls.superuser = get_user_model().objects.create_superuser("admin", "admin@example.com", "password")
        category = ProductCategory.objects.create(name="Electronics")

        cls.p1 = Product.objects.create(name="Widget A", product_category=category, size="medium")
        cls.p2 = Product.objects.create(name="Widget B", product_category=category, size="big")
        cls.p3 = Product.objects.create(name="Widget C", product_category=category, size="small")

        cls.c1 = Client.objects.create(name="Client US", country="US")
        cls.c2 = Client.objects.create(name="Client DE", country="DE")
        cls.c3 = Client.objects.create(name="Client KW", country="KW")

        pairs = [
            (cls.p1, cls.c1),
            (cls.p2, cls.c2),
            (cls.p1, cls.c3),
            (cls.p3, cls.c1),
            (cls.p2, cls.c2),
            (cls.p3, cls.c3),
        ]
        for i, (product, client) in enumerate(pairs):
            SalesTransaction.objects.create(
                number=f"INV-{i + 1:04d}",
                date=timezone.make_aware(datetime.datetime(2024, (i % 12) + 1, 15)),
                client=client,
                product=product,
                quantity=10,
                price=100,
            )

        for product in [cls.p1, cls.p2, cls.p3]:
            for month in range(1, 4):
                MonthlySalesSummary.objects.create(
                    product=product,
                    month=datetime.date(2024, month, 1),
                    total_sales=1000,
                    total_quantity=10,
                )

        with connection.cursor() as cursor:
            for row in [
                ("Widget A", "US", 5000, 50),
                ("Widget B", "DE", 3000, 30),
                ("Widget C", "KW", 2000, 20),
            ]:
                cursor.execute(
                    "INSERT INTO regional_sales_summary (product_name, country, total_sales, total_quantity)"
                    " VALUES (%s, %s, %s, %s)",
                    row,
                )


class DemoSanityTests(DemoData):
    """Every report page and data endpoint as a superuser."""

    def setUp(self):
        """Log in as the superuser."""
        self.client.force_login(self.superuser)

    def test_all_pages_load(self):
        for url in ["/", "/dashboard/"]:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

        for name, _ in ALL_REPORTS:
            with self.subTest(name=name):
                response = self.client.get(f"/{name}/")
                self.assertEqual(response.status_code, 200)

    def test_all_report_data_endpoints(self):
        for name, _ in ALL_REPORTS:
            with self.subTest(name=name):
                response = self.client.get(
                    f"/{name}/",
                    data={"start_date": "2024-01-01", "end_date": "2024-12-31"},
                    HTTP_X_REQUESTED_WITH="XMLHttpRequest",
                )
                self.assertEqual(response.status_code, 200)
                self.assertIn("data", response.json())

    def test_report_response_contains_date_window(self):
        response = self.client.get(
            "/product-sales/",
            data={"start_date": "2024-01-01", "end_date": "2024-12-31"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        date_window = response.json()["metadata"]["date_window"]
        self.assertEqual(date_window["label"], "From 2024-01-01 to 2024-12-31")

    def test_dashboard_ask_raw_response_is_a_details_toggle(self):
        response = self.client.get("/dashboard/")
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn("<details", content)
        self.assertIn("View raw response", content)
        self.assertIn('id="ai-raw-response"', content)

    def test_home_highlights_ask_the_data(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn("Ask the data", content)
        self.assertIn('href="/dashboard/"', content)

    def test_precomputed_crosstab_fk_group_by_returns_data(self):
        """Regression: precomputed crosstab with FK group_by was returning empty rows.

        The generator was building main_queryset as .values("product_id") so each obj
        only had {"product_id": N}. _get_record_data then looked up obj["id"] which was
        None, causing every group key to resolve to "None" and miss the precomputed dict.
        Fix: fetch the related model objects (same as non-precomputed FK path).
        """
        response = self.client.get(
            "/precomputed-monthly-sales/",
            data={"start_date": "2024-01-01", "end_date": "2024-12-31"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()["data"]

        # data is columnar: a dict mapping each column name to a list of values, one per row
        self.assertIsInstance(data, dict)
        row_count = len(data["name"])
        self.assertEqual(row_count, 3, "Expected one row per product")
        self.assertEqual(set(data["name"]), {"Widget A", "Widget B", "Widget C"})

        for i, name in enumerate(data["name"]):
            crosstab_values = [v[i] for k, v in data.items() if k != "name" and v[i] != ""]
            self.assertTrue(
                any(v not in (0, "0", None) for v in crosstab_values),
                f"All crosstab values are zero/empty for {name} — group key lookup is broken",
            )

    def test_custom_export_page_offers_the_pdf_action(self):
        """The demo report's form shows the "Export PDF" button next to the built-in exports."""
        response = self.client.get("/custom-export/")
        self.assertContains(response, 'data-export-parameter="pdf"')
        self.assertContains(response, "Export PDF")

    @skipIf(weasyprint is None, "WeasyPrint is not installed")
    def test_custom_export_pdf_is_a_pdf_download(self):
        """``?_export=pdf`` on the demo report returns its print page rendered to PDF by WeasyPrint."""
        response = self.client.get(
            "/custom-export/", data={"start_date": "2024-01-01", "end_date": "2024-12-31", "_export": "pdf"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertEqual(response["Content-Disposition"], 'attachment; filename="Custom Export Report.pdf"')
        self.assertTrue(b"".join(response.streaming_content).startswith(b"%PDF-"))


@override_settings(DEBUG=False)
class VisitorPagesTests(DemoData):
    """A visitor with DEBUG off reads every page the start page links to, and the dashboard's cards."""

    def test_every_start_page_link_answers_200(self):
        """Every page the start page links to answers 200, not a redirect to a login page."""
        links = set(re.findall(r'href="(/[^"]*)"', self.client.get("/").content.decode()))
        links = sorted(link for link in links if not link.startswith("/static/"))
        self.assertGreaterEqual(len(links), 35)
        for link in links:
            with self.subTest(link=link):
                self.assertEqual(self.client.get(link).status_code, 200)

    def test_dashboard_cards_bring_data(self):
        """Each report card on the dashboard answers its data request with rows."""
        content = self.client.get("/dashboard/").content.decode()
        urls = re.findall(r'data-report-url="(/[^"]+)"', content)
        self.assertGreaterEqual(len(urls), 7)
        for url in urls:
            with self.subTest(url=url):
                response = self.client.get(
                    url, {"start_date": "2024-01-01", "end_date": "2024-12-31"}, HTTP_X_REQUESTED_WITH="XMLHttpRequest"
                )
                self.assertEqual(response.status_code, 200)
                self.assertTrue(any(response.json()["data"].values()))


class DotenvSettingsTests(SimpleTestCase):
    """demo_proj.settings picks up deployment vars from a .env next to manage.py.

    The settings import runs in a fresh interpreter (like a spawned vassal) with
    DJANGO_DOTENV_PATH pointing at a throwaway .env in a tmp dir. No real keys here.
    """

    PROBE_VAR = "SLICK_DEMO_DOTENV_PROBE"

    def import_settings_probe(self, dotenv_path, extra_environ=None, probe=None):
        """Import demo_proj.settings in a fresh interpreter and return what `probe` prints."""
        demo_dir = Path(__file__).resolve().parent.parent  # the manage.py directory
        env = os.environ.copy()
        env.pop(self.PROBE_VAR, None)
        env["DJANGO_DOTENV_PATH"] = str(dotenv_path)
        env.update(extra_environ or {})
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "import os, sys; import demo_proj.settings; "
                + (probe or f"print(os.environ.get('{self.PROBE_VAR}', ''))"),
            ],
            cwd=demo_dir,
            env=env,
            capture_output=True,
            text=True,
            check=False,  # asserted manually below, so stderr lands in the failure message
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout.strip()

    def test_dotenv_value_is_loaded(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text(f"{self.PROBE_VAR}=from-dotenv-file\n")
            self.assertEqual(self.import_settings_probe(env_file), "from-dotenv-file")

    def test_operator_environment_wins_over_dotenv(self):
        """A var the operator exported explicitly is not overridden by the deployed .env."""
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text(f"{self.PROBE_VAR}=from-dotenv-file\n")
            self.assertEqual(
                self.import_settings_probe(env_file, {self.PROBE_VAR: "from-operator-env"}),
                "from-operator-env",
            )

    def test_empty_sentry_dsn_loads_no_sdk(self):
        """An empty SENTRY_DSN leaves sentry_sdk unimported and uninitialised."""
        probe = "print('sentry_sdk' in sys.modules)"
        self.assertEqual(self.import_settings_probe(os.devnull, {"SENTRY_DSN": ""}, probe=probe), "False")

    def test_sentry_dsn_initialises_sdk_from_env(self):
        """A SENTRY_DSN starts the SDK with the environment and release from the env, user info off."""
        sentry_env = {
            "SENTRY_DSN": "https://key@errors.example.com/1",
            "SENTRY_ENVIRONMENT": "staging",
            "SENTRY_RELEASE": "abc123",
        }
        probe = (
            "import sentry_sdk; c = sentry_sdk.get_client(); o = c.options; "
            "print(c.is_active(), o['environment'], o['release'], o['data_collection']['user_info'])"
        )
        self.assertEqual(self.import_settings_probe(os.devnull, sentry_env, probe=probe), "True staging abc123 False")

    def test_sentry_environment_defaults_to_production(self):
        """Without SENTRY_ENVIRONMENT the SDK reports the production environment."""
        probe = "import sentry_sdk; print(sentry_sdk.get_client().options['environment'])"
        sentry_env = {"SENTRY_DSN": "https://key@errors.example.com/1", "SENTRY_ENVIRONMENT": ""}
        self.assertEqual(self.import_settings_probe(os.devnull, sentry_env, probe=probe), "production")


ASK_LIMITS = {
    "ON": True,
    "PER_VISITOR_PER_DAY": 2,
    "ALL_VISITORS_PER_DAY": 3,
    "PER_MINUTE": 10,
    "IN_FLIGHT": 2,
    "MAX_REQUESTS": 4,
    "DEADLINE": 60,
    "KEEP_DAYS": 90,
}
SALES_PLAN = {
    "report": {
        "report_model": "demo_app.SalesTransaction",
        "group_by": "product",
        "columns": ["name", {"method": "Sum", "field": "value", "name": "value__sum"}],
    }
}


class FakeBackend:
    """Answers the plan prompt with ``plan`` and the answer prompt with ``answer``."""

    def __init__(self, plan=SALES_PLAN, answer=None):
        """Keep the two replies."""
        self.plan, self.answer = plan, answer or {"answer": "Widget A sold most."}
        self.models_used = []

    def complete(self, prompt):
        """Reply as the model would, and note the model."""
        self.models_used.append("fake/model:free")
        return json.dumps(self.plan if "Available catalog" in prompt else self.answer)


@override_settings(ASK_THE_DATA=ASK_LIMITS)
class AskTheDataTests(TestCase):
    """Every visitor may ask, within the limits; every question is logged."""

    @classmethod
    def setUpTestData(cls):
        """One product, one client, one sale."""
        product = Product.objects.create(name="Widget A")
        client = Client.objects.create(name="Client US", country="US")
        SalesTransaction.objects.create(
            number="INV-1", date=timezone.now(), client=client, product=product, quantity=2, price=10
        )

    def ask(self, backend=None, client=None, question="Which product sold most?"):
        """POST a question as an anonymous visitor."""
        with patch("slick_reporting.llm.views.get_llm_backend", return_value=backend or FakeBackend()):
            return (client or self.client).post(
                "/dashboard/ask/", data=json.dumps({"question": question}), content_type="application/json"
            )

    def test_anonymous_visitor_gets_an_answer_and_it_is_logged(self):
        """An anonymous visitor's question is answered and logged with its report and model."""
        response = self.ask()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["answer"], "Widget A sold most.")
        entry = AssistantQuestion.objects.get()
        self.assertEqual(
            (entry.question, entry.answer, entry.status, entry.model, entry.error),
            ("Which product sold most?", "Widget A sold most.", "answered", "fake/model:free", ""),
        )
        self.assertEqual(entry.report_config, SALES_PLAN["report"])
        self.assertEqual(len(entry.visitor), 16)
        self.assertIsNotNone(entry.seconds)

    def test_limit_per_visitor_then_for_all_visitors(self):
        """A new session passes the visitor limit but not the limit for all visitors."""
        self.assertEqual([self.ask().status_code for _ in range(2)], [200, 200])
        response = self.ask()
        self.assertEqual((response.status_code, response.json()), (429, {"error": VISITOR_MESSAGE}))
        # Cleared cookies make a new visitor, who still meets the limit for all visitors.
        self.assertEqual(self.ask(client=DjangoClient()).status_code, 200)
        response = self.ask(client=DjangoClient())
        self.assertEqual((response.status_code, response.json()), (429, {"error": DAY_MESSAGE}))
        self.assertEqual(AssistantQuestion.objects.count(), 3)
        self.assertEqual(len(set(AssistantQuestion.objects.values_list("visitor", flat=True))), 2)

    def test_busy_when_questions_are_in_flight(self):
        """IN_FLIGHT pending questions make the next one wait."""
        for _ in range(2):
            AssistantQuestion.objects.create(visitor="other", question="q")
        response = self.ask()
        self.assertEqual((response.status_code, response.json()), (429, {"error": BUSY_MESSAGE}))

    @override_settings(ASK_THE_DATA={**ASK_LIMITS, "PER_MINUTE": 1})
    def test_busy_past_the_questions_per_minute(self):
        """PER_MINUTE questions in the last minute make the next one wait."""
        AssistantQuestion.objects.create(visitor="other", question="q", status="answered")
        self.assertEqual(self.ask().json(), {"error": BUSY_MESSAGE})

    def test_stale_pending_entries_do_not_hold_the_assistant(self):
        """Pending entries older than twice the deadline do not count as in flight."""
        for _ in range(2):
            stale = AssistantQuestion.objects.create(visitor="other", question="q")
            AssistantQuestion.objects.filter(pk=stale.pk).update(
                created_at=timezone.now() - datetime.timedelta(hours=1)
            )
        self.assertEqual(self.ask().status_code, 200)

    def test_entries_older_than_90_days_go_away(self):
        """A question removes the log entries older than KEEP_DAYS."""
        old = AssistantQuestion.objects.create(visitor="other", question="old", status="answered")
        AssistantQuestion.objects.filter(pk=old.pk).update(created_at=timezone.now() - datetime.timedelta(days=91))
        kept = AssistantQuestion.objects.create(visitor="other", question="kept", status="answered")
        AssistantQuestion.objects.filter(pk=kept.pk).update(created_at=timezone.now() - datetime.timedelta(days=89))
        self.ask()
        self.assertEqual(
            set(AssistantQuestion.objects.values_list("question", flat=True)), {"kept", "Which product sold most?"}
        )

    def test_failed_language_model_reads_as_one_sentence_and_is_logged(self):
        """A failing backend shows one sentence and logs the entry as failed."""

        class Busy:
            models_used = []

            def complete(self, prompt):
                raise RuntimeError("HTTP Error 429: Too Many Requests")

        with self.assertLogs("slick_reporting.llm.views", "ERROR"):
            response = self.ask(Busy())
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("429", response.json()["error"])
        entry = AssistantQuestion.objects.get()
        self.assertEqual((entry.status, entry.error), ("failed", response.json()["error"]))

    def test_failed_question_logs_the_models_tried(self):
        """A question no model answers logs the models that refused."""
        busy = HTTPError("u", 429, "Too Many Requests", {}, None)
        backend = FallbackOpenRouterBackend(["a:free", "b:free"], api_key="k")
        with patch("urllib.request.urlopen", side_effect=busy), self.assertLogs("demo_app.assistant", "INFO"):
            with self.assertLogs("slick_reporting.llm.views", "ERROR"):
                self.assertEqual(self.ask(backend).status_code, 502)
        self.assertEqual(AssistantQuestion.objects.get().model, "a:free, b:free (none answered)")

    def test_plan_and_answer_stages_get_their_own_payload(self):
        """The plan goes without reasoning, the answer with the answer payload's reasoning budget."""
        backend = FallbackOpenRouterBackend(
            ["a:free"],
            api_key="k",
            extra_payload={"reasoning": {"effort": "none"}, "top_p": 1},
            answer_extra_payload={"reasoning": {"max_tokens": 512}},
        )
        sent = []

        def fake_urlopen(request, timeout=None):
            payload = json.loads(request.data)
            sent.append((payload["reasoning"], payload["top_p"]))
            is_plan = "Available catalog" in payload["messages"][0]["content"]
            return FakeHTTPResponse(json.dumps(SALES_PLAN if is_plan else {"answer": "Widget A sold most."}))

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            self.assertEqual(self.ask(backend).json()["answer"], "Widget A sold most.")
        self.assertEqual(sent, [({"effort": "none"}, 1), ({"max_tokens": 512}, 1)])

    def test_assistant_asks_the_report_access_function(self):
        """The assistant asks REPORT_VIEW_ACCESS_FUNCTION with no report view; a refusal refuses the visitor."""
        refuse = lambda report_view, request: report_view is not None  # noqa: E731
        with patch("slick_reporting.llm.views.get_access_function", return_value=refuse):
            self.assertEqual(self.ask().status_code, 403)
        self.assertFalse(AssistantQuestion.objects.exists())

    def test_visitor_reads_only_the_listed_models(self):
        """A visitor's report on a model outside the list is refused."""
        plan = {"report": {"report_model": "auth.User", "group_by": "username", "columns": ["email"]}}
        response = self.ask(FakeBackend(plan=plan))
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("report_data", response.json())
        log = {"report": {"report_model": "demo_app.AssistantQuestion", "group_by": "visitor", "columns": ["question"]}}
        self.assertEqual(self.ask(FakeBackend(plan=log)).status_code, 400)
        self.assertEqual(set(AssistantQuestion.objects.values_list("status", flat=True)), {"failed"})

    def test_empty_question_is_refused_without_a_log_entry(self):
        """An empty question gets a 400 and no log entry."""
        self.assertEqual(self.ask(question=" ").status_code, 400)
        self.assertFalse(AssistantQuestion.objects.exists())

    @override_settings(ASK_THE_DATA={**ASK_LIMITS, "ON": False})
    def test_without_a_key_the_assistant_is_off(self):
        """Without OPENROUTER_API_KEY the endpoint answers 503 and the box says it is off."""
        response = self.ask()
        self.assertEqual((response.status_code, response.json()), (503, {"error": OFF_MESSAGE}))
        content = self.client.get("/dashboard/").content.decode()
        self.assertIn("The assistant is off on this site.", content)
        self.assertNotIn('id="ai-question-form"', content)

    def test_dashboard_says_questions_are_kept_and_go_outside(self):
        """The dashboard notice says where questions go, and the page escapes the model's text."""
        content = self.client.get("/dashboard/").content.decode()
        self.assertIn("kept for 90 days", content)
        self.assertIn("keep personal data out of the box", content)
        self.assertIn("The table under the answer holds the figures.", content)
        self.assertNotIn(".html(", content)


class ListedModelsViewBackendTests(TestCase):
    """Visitors may view the listed models and nothing else."""

    def test_visitor_permissions(self):
        """Visitors may view the listed models and nothing else."""
        visitor = AnonymousUser()
        self.assertTrue(visitor.has_perm("demo_app.view_salestransaction"))
        self.assertTrue(visitor.has_perm("demo_app.view_client"))
        self.assertFalse(visitor.has_perm("demo_app.change_salestransaction"))
        self.assertFalse(visitor.has_perm("demo_app.view_assistantquestion"))
        self.assertFalse(visitor.has_perm("auth.view_user"))


class FallbackOpenRouterBackendTests(SimpleTestCase):
    """A refusing model hands the question to the next, within the request budget."""

    def backend(self, replies, **options):
        """A backend over three models whose HTTP replies come from ``replies`` in order."""
        backend = FallbackOpenRouterBackend(["a:free", "b:free", "c:free"], api_key="k", **options)
        calls = []

        def fake_urlopen(request, timeout=None):
            calls.append(json.loads(request.data)["model"])
            reply = replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return FakeHTTPResponse(reply)

        return backend, calls, patch("urllib.request.urlopen", side_effect=fake_urlopen)

    def test_busy_model_hands_over_to_the_next(self):
        """A 429 from the first model hands the question to the next one."""
        busy = HTTPError("u", 429, "Too Many Requests", {}, None)
        backend, calls, urlopen = self.backend([busy, "plan", "answer"])
        with urlopen, self.assertLogs("demo_app.assistant", "INFO"):
            self.assertEqual(backend.complete("p1"), "plan")
            self.assertEqual(backend.complete("p2"), "answer")
        # The answer starts with the model that planned.
        self.assertEqual(calls, ["a:free", "b:free", "b:free"])
        self.assertEqual(backend.models_used, ["b:free", "b:free"])

    def test_empty_answer_hands_over(self):
        """An empty answer counts as a refusal."""
        backend, calls, urlopen = self.backend(["  ", "plan"])
        with urlopen:
            self.assertEqual(backend.complete("p"), "plan")
        self.assertEqual(calls, ["a:free", "b:free"])

    def test_request_budget_ends_the_question(self):
        """No model is asked past max_requests."""
        busy = HTTPError("u", 429, "Too Many Requests", {}, None)
        backend, calls, urlopen = self.backend([busy, busy], max_requests=2)
        with urlopen, self.assertLogs("demo_app.assistant", "INFO"), self.assertRaises(RuntimeError):
            backend.complete("p")
        self.assertEqual(calls, ["a:free", "b:free"])

    def test_deadline_ends_the_question(self):
        """No model is asked past the deadline."""
        backend, calls, urlopen = self.backend(["plan"], deadline=0)
        with urlopen, self.assertRaises(RuntimeError):
            backend.complete("p")
        self.assertEqual(calls, [])

    def test_slow_reply_is_cut_at_the_deadline(self):
        """A reply trickling past the deadline is cut at the deadline."""
        backend, calls, urlopen = self.backend([TRICKLE], deadline=0.5)
        backend.min_request_seconds = 0.1
        started = time.monotonic()
        with urlopen, self.assertLogs("demo_app.assistant", "INFO"), self.assertRaises(RuntimeError):
            backend.complete("p")
        self.assertLess(time.monotonic() - started, 1.5)
        self.assertEqual(calls, ["a:free"])


TRICKLE = object()


class FakeHTTPResponse:
    """A chat completions reply holding ``content``."""

    status = 200
    fp = None

    def __init__(self, content):
        """Keep the reply text; TRICKLE sends one space every 0.1 s, endlessly."""
        self.trickle = content is TRICKLE
        self.body = b"" if self.trickle else json.dumps({"choices": [{"message": {"content": content}}]}).encode()

    def read1(self, size):
        """Return the next chunk of the JSON body."""
        if self.trickle:
            time.sleep(0.1)
            return b" "
        chunk, self.body = self.body[:size], self.body[size:]
        return chunk

    def __enter__(self):
        """Use as a context manager."""
        return self

    def __exit__(self, *exc):
        """Close nothing."""
        return False


class AssistantLogAdminTests(TestCase):
    """The log is read-only in the admin, with a filter for failed questions."""

    def test_read_only_with_status_filter(self):
        """The admin log is read-only and filters the failed questions."""
        superuser = get_user_model().objects.create_superuser("admin", "admin@example.com", "password")
        self.client.force_login(superuser)
        entry = AssistantQuestion.objects.create(visitor="v", question="q", status="failed", error="e")
        changelist = self.client.get("/admin/demo_app/assistantquestion/?status__exact=failed")
        self.assertContains(changelist, "q")
        self.assertEqual(self.client.get("/admin/demo_app/assistantquestion/add/").status_code, 403)
        detail = self.client.get(f"/admin/demo_app/assistantquestion/{entry.pk}/change/")
        self.assertEqual(detail.status_code, 200)
        self.assertNotContains(detail, 'name="_save"')

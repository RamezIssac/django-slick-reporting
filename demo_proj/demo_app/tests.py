import datetime
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import skipIf

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from . import helpers
from .models import Client, MonthlySalesSummary, Product, ProductCategory, SalesTransaction

try:
    import weasyprint
except (ImportError, OSError):  # OSError: WeasyPrint is installed but its system libraries are missing
    weasyprint = None

ALL_REPORTS = (
    helpers.TUTORIAL + helpers.GROUP_BY + helpers.TIME_SERIES + helpers.CROSSTAB + helpers.PIVOT + helpers.OTHER
)


class DemoSanityTests(TestCase):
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

    def setUp(self):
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

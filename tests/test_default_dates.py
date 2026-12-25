import datetime
import json
import warnings
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.models import User
from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone
from django.utils.functional import lazy

from slick_reporting import app_settings
from slick_reporting.generator import ListViewReportGenerator, ReportGenerator
from slick_reporting.views import ReportView

from .models import Client, Product, SimpleSales


class SalesPerClientReport(ReportView):
    """A group-by report over a DateTimeField, for the ajax and csv requests."""

    report_model = SimpleSales
    date_field = "doc_date"
    group_by = "client"
    columns = ["name", "__total__"]


class TestDefaultDatesUnderTimeZones(TestCase):
    """Reports without dates read the default window, aware in the current time zone under USE_TZ, naive without it.
    Sales sit at midnight and at the last minute of a day, on both edges of the window and just outside it."""

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_superuser("viewer")
        cls.client_obj = Client.objects.create(name="Client")
        cls.product = Product.objects.create(name="Product")

    def local(self, day, hour=0, minute=0):
        """A moment on `day` in the current time zone, as the database stores it."""
        moment = datetime.datetime.combine(day, datetime.time(hour, minute))
        return timezone.make_aware(moment) if settings.USE_TZ else moment

    def create_sales(self):
        """Five sales: 1 just before the window, 10 on its first midnight, 100 and 1000 today, 10000 tomorrow."""
        today = timezone.localdate() if settings.USE_TZ else datetime.date.today()
        first = today.replace(month=1, day=1)
        moments = [
            (self.local(first - datetime.timedelta(days=1), 23, 59), 1),
            (self.local(first), 10),
            (self.local(today), 100),
            (self.local(today, 23, 59), 1000),
            (self.local(today + datetime.timedelta(days=1)), 10000),
        ]
        for index, (moment, price) in enumerate(moments):
            SimpleSales.objects.create(
                slug=f"sale-{index}",
                doc_date=moment,
                client=self.client_obj,
                product=self.product,
                quantity=1,
                price=price,
            )

    def run_without_warnings(self, report_class, **kwargs):
        """The report's rows, built with a naive-datetime RuntimeWarning raised as an error."""
        with warnings.catch_warnings():
            warnings.simplefilter("error", RuntimeWarning)
            report = report_class(report_model=SimpleSales, date_field="doc_date", **kwargs)
            return report, report.get_report_data()

    def get(self, data, **headers):
        """Call the group-by view as a superuser with a naive-datetime RuntimeWarning raised as an error."""
        request = RequestFactory().get("/", data, **headers)
        request.user = self.user
        with warnings.catch_warnings():
            warnings.simplefilter("error", RuntimeWarning)
            response = SalesPerClientReport.as_view()(request)
            return b"".join(response.streaming_content) if response.streaming else response.content

    def assert_reports_read_the_default_window(self):
        """Every report kind counts the 10, 100 and 1000 sales, the ajax and csv requests too."""
        self.create_sales()
        report, rows = self.run_without_warnings(ReportGenerator, group_by="client", columns=["__total__"])
        self.assertEqual(rows[0]["__total__"], Decimal(1110))
        self.assertEqual(timezone.is_aware(report.start_date), settings.USE_TZ)
        self.assertEqual(timezone.is_aware(report.end_date), settings.USE_TZ)

        _, rows = self.run_without_warnings(
            ReportGenerator,
            group_by="client",
            columns=["__total__"],
            time_series_pattern="monthly",
            time_series_columns=["__total__"],
        )
        self.assertEqual(sum(value for name, value in rows[0].items() if "TS" in name), Decimal(1110))

        _, rows = self.run_without_warnings(
            ReportGenerator,
            group_by="client",
            columns=["__total__"],
            crosstab_field="product",
            crosstab_ids=[self.product.pk],
            crosstab_columns=["__total__"],
        )
        self.assertEqual(rows[0][f"__total__CT{self.product.pk}"], Decimal(1110))

        _, rows = self.run_without_warnings(ListViewReportGenerator, columns=["slug"])
        self.assertEqual(sorted(row["slug"] for row in rows), ["sale-1", "sale-2", "sale-3"])

        ajax = json.loads(self.get({}, HTTP_X_REQUESTED_WITH="XMLHttpRequest"))
        self.assertEqual(ajax["data"]["__total__"], [1110])
        csv_lines = self.get({"_export": "csv"}).decode().splitlines()
        self.assertEqual(csv_lines[-1].split(",")[-1], "1110")

    def test_cairo(self):
        with override_settings(TIME_ZONE="Africa/Cairo"):
            self.assert_reports_read_the_default_window()

    def test_utc(self):
        with override_settings(TIME_ZONE="UTC"):
            self.assert_reports_read_the_default_window()

    def test_use_tz_off_keeps_naive_dates(self):
        with override_settings(USE_TZ=False, TIME_ZONE="Africa/Cairo"):
            self.assert_reports_read_the_default_window()
            self.assertTrue(timezone.is_naive(app_settings.get_start_date()))
            self.assertTrue(timezone.is_naive(app_settings.get_end_date()))


class TestDefaultDateOverrides(TestCase):
    """A project default start date, naive, aware, callable or lazy, reaches the report in the current time zone."""

    naive = datetime.datetime(2020, 3, 1)

    def get_start(self, value, use_tz=True):
        """The report start date with `value` as the project's default, built without a RuntimeWarning."""
        with override_settings(SLICK_REPORTING_DEFAULT_START_DATE=value, USE_TZ=use_tz, TIME_ZONE="Africa/Cairo"):
            with warnings.catch_warnings():
                warnings.simplefilter("error", RuntimeWarning)
                report = ReportGenerator(report_model=SimpleSales, date_field="doc_date", columns=["__total__"])
                report.get_report_data()
            return report.start_date

    def test_each_kind_of_value_becomes_an_aware_datetime(self):
        expected = datetime.datetime(2020, 3, 1, tzinfo=datetime.timezone(datetime.timedelta(hours=2)))
        aware_utc = datetime.datetime(2020, 2, 29, 22, tzinfo=datetime.timezone.utc)
        for label, value in (
            ("naive", self.naive),
            ("aware", aware_utc),
            ("callable", lambda: self.naive),
            ("lazy", lazy(lambda: self.naive, datetime.datetime)()),
        ):
            with self.subTest(label):
                start = self.get_start(value)
                self.assertIs(type(start), datetime.datetime)
                self.assertEqual(start, expected)
                self.assertEqual(start.utcoffset(), datetime.timedelta(hours=2))

    def test_the_page_settings_carry_each_kind_of_value(self):
        """The report page writes the project default into its settings JSON, a callable and a lazy one too."""
        request = RequestFactory().get("/")
        request.user = User.objects.create_superuser("viewer")
        for label, value in (("callable", lambda: self.naive), ("lazy", lazy(lambda: self.naive, datetime.datetime)())):
            with self.subTest(label), override_settings(
                SLICK_REPORTING_DEFAULT_START_DATE=value, TIME_ZONE="Africa/Cairo"
            ):
                response = SalesPerClientReport.as_view()(request)
                self.assertContains(response, '"DEFAULT_START_DATE_TIME": "2020-03-01T00:00:00+02:00"')

    def test_the_old_settings_win_over_slick_reporting_settings(self):
        """``SLICK_REPORTING_DEFAULT_START_DATE`` and ``_END_DATE`` win over the ``SLICK_REPORTING_SETTINGS`` keys."""
        cairo = datetime.timezone(datetime.timedelta(hours=2))
        project = {"DEFAULT_START_DATE_TIME": "2019-01-01", "DEFAULT_END_DATE_TIME": "2019-12-31"}
        with override_settings(SLICK_REPORTING_SETTINGS=project, TIME_ZONE="Africa/Cairo"):
            self.assertEqual(app_settings.SLICK_REPORTING_SETTINGS["DEFAULT_START_DATE_TIME"], "2019-01-01")
            with override_settings(
                SLICK_REPORTING_DEFAULT_START_DATE=lambda: self.naive,
                SLICK_REPORTING_DEFAULT_END_DATE=lambda: datetime.datetime(2020, 3, 31),
            ):
                slick_settings = dict(app_settings.SLICK_REPORTING_SETTINGS)
        self.assertEqual(slick_settings["DEFAULT_START_DATE_TIME"], datetime.datetime(2020, 3, 1, tzinfo=cairo))
        self.assertEqual(slick_settings["DEFAULT_END_DATE_TIME"], datetime.datetime(2020, 3, 31, tzinfo=cairo))

    def test_use_tz_off_makes_an_aware_value_naive(self):
        aware = datetime.datetime(2020, 3, 1, tzinfo=datetime.timezone(datetime.timedelta(hours=2)))
        self.assertEqual(self.get_start(aware, use_tz=False), self.naive)

    def test_a_given_start_with_the_default_end_builds_a_time_series(self):
        """A start date with no end date, naive or aware, no longer meets a default end of the other kind."""
        for start_date in (datetime.datetime(2020, 1, 1), datetime.datetime(2020, 1, 1, tzinfo=datetime.timezone.utc)):
            with self.subTest(aware=start_date.tzinfo is not None), warnings.catch_warnings():
                warnings.simplefilter("error", RuntimeWarning)
                report = ReportGenerator(
                    report_model=SimpleSales,
                    date_field="doc_date",
                    group_by="client",
                    columns=["__total__"],
                    start_date=start_date,
                    time_series_pattern="monthly",
                    time_series_columns=["__total__"],
                )
                self.assertEqual(report.get_report_data(), [])

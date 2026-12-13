import datetime
import json

from django.core.exceptions import ImproperlyConfigured
from django.db.models import Q, Sum
from django.test import RequestFactory, TestCase

from slick_reporting.fields import ComputationField, FirstBalanceField
from slick_reporting.generator import ReportGenerator
from slick_reporting.views import ReportView

from .models import Client, Product, SimpleSales, Subscription

START = datetime.date(2020, 1, 1)
END = datetime.date(2020, 12, 31)

subscription_amount = ComputationField.create(Sum, "amount", name="subscription_amount", verbose_name="Amount")
opening_amount = FirstBalanceField.create(Sum, "amount", name="subscription_opening_amount")


class StartedInWindowGenerator(ReportGenerator):
    """A custom rule: counts a subscription in the window it starts in, whatever its end date."""

    def get_date_filters(self, start_date, end_date, column=None):
        """Select subscriptions that start inside the window."""
        return [], {"start_date__gte": start_date, "start_date__lt": end_date}


class OverlapGenerator(ReportGenerator):
    date_filter = "overlap"


class SubscriptionReport(ReportView):
    report_model = Subscription
    group_by = "plan"
    start_date_field_name = "start_date"
    end_date_field_name = "end_date"
    columns = ["plan", subscription_amount]
    time_series_pattern = "monthly"
    time_series_columns = [subscription_amount]

    def test_func(self):
        """Open to the test request."""
        return True


class OverlapSubscriptionReport(SubscriptionReport):
    date_filter = "overlap"


class OverlapGeneratorSubscriptionReport(SubscriptionReport):
    report_generator_class = OverlapGenerator


class OverlapCrosstabSubscriptionReport(SubscriptionReport):
    date_filter = "overlap"
    columns = ["plan", "__crosstab__"]
    time_series_pattern = ""
    crosstab_field = "plan"
    crosstab_columns = [subscription_amount]
    crosstab_ids_custom_filters = [(Q(amount__lt=50), {}), (None, {"amount__gte": 50})]


CROSSTAB_SHAPES = [(Q(amount__lt=50), {}), (None, {"amount__gte": 50}), ([Q(amount=1)], {})]


class SubscriptionTestBase(TestCase):
    """One subscription open since before the window, one closed inside it, one opened late in it, two outside."""

    @classmethod
    def setUpTestData(cls):
        for plan, start_date, end_date, amount in (
            ("basic", datetime.date(2019, 6, 1), None, 1),
            ("basic", datetime.date(2020, 3, 10), datetime.date(2020, 5, 20), 10),
            ("pro", datetime.date(2020, 11, 15), None, 100),
            ("pro", datetime.date(2019, 1, 1), datetime.date(2019, 12, 31), 1000),
            ("gold", datetime.date(2021, 2, 1), None, 10000),
        ):
            Subscription.objects.create(plan=plan, start_date=start_date, end_date=end_date, amount=amount)

    def get_report(self, generator_class=ReportGenerator, **kwargs):
        options = dict(
            report_model=Subscription,
            group_by="plan",
            start_date_field_name="start_date",
            end_date_field_name="end_date",
            columns=["plan", subscription_amount],
            start_date=START,
            end_date=END,
        )
        options.update(kwargs)
        return generator_class(**options)

    def overlap_filters(self, start_date, end_date):
        return [Q(start_date__lt=end_date), Q(end_date__gte=start_date) | Q(end_date__isnull=True)], {}

    def totals(self, report, column="subscription_amount"):
        return {row["plan"]: row[column] for row in report.get_report_data()}

    def monthly(self, report):
        rows = {row["plan"]: row for row in report.get_report_data()}
        columns = report.get_time_series_parsed_columns()
        return {plan: [row[col["name"]] for col in columns] for plan, row in rows.items()}


class TestReportViewDateFilter(SubscriptionTestBase):
    def get_json(self, view_class):
        request = RequestFactory().get(
            "/", {"start_date": "2020-01-01", "end_date": "2020-12-31"}, HTTP_X_REQUESTED_WITH="XMLHttpRequest"
        )
        response = view_class.as_view()(request)
        self.assertEqual(response.status_code, 200)
        return json.loads(response.content)

    def json_totals(self, view_class):
        data = self.get_json(view_class)["data"]
        return dict(zip(data["plan"], data["subscription_amount"]))

    def by_plan(self, report_json, prefix):
        """Map each plan to its values in the columns named ``prefix``..., in the report's column order."""
        names = [col["name"] for col in report_json["columns"] if col["name"].startswith(prefix)]
        data = report_json["data"]
        return {plan: [data[name][i] for name in names] for i, plan in enumerate(data["plan"])}

    def test_view_passes_its_start_and_end_field_names(self):
        self.assertEqual(self.json_totals(SubscriptionReport), {"basic": 10})

    def test_overlap_on_the_view_selects_rows_and_totals(self):
        self.assertEqual(self.json_totals(OverlapSubscriptionReport), {"basic": 11, "pro": 100})

    def test_overlap_on_the_view_counts_each_month_a_subscription_runs(self):
        monthly = self.by_plan(self.get_json(OverlapSubscriptionReport), "subscription_amountTS")
        self.assertEqual(
            monthly,
            {"basic": [1, 1, 11, 11, 11, 1, 1, 1, 1, 1, 1, 1], "pro": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 100, 100]},
        )

    def test_overlap_on_the_view_reaches_crosstab_columns(self):
        crosstab = self.by_plan(self.get_json(OverlapCrosstabSubscriptionReport), "subscription_amountCT")
        self.assertEqual(crosstab, {"basic": [11, 0], "pro": [0, 100]})

    def test_view_without_date_filter_keeps_its_generator_rule(self):
        self.assertEqual(self.json_totals(OverlapGeneratorSubscriptionReport), {"basic": 11, "pro": 100})


class TestDateFilterHook(SubscriptionTestBase):
    def test_start_and_end_field_names_filter_rows_without_a_date_field(self):
        self.assertEqual(self.totals(self.get_report()), {"basic": 10})

    def test_default_date_filters(self):
        report = self.get_report()
        self.assertEqual(report.date_filter, "containment")
        self.assertEqual(
            report.get_date_filters(START, END),
            ([], {"start_date__gte": START, "end_date__lt": END}),
        )

    def test_overlap_date_filters(self):
        report = self.get_report(date_filter="overlap")
        self.assertEqual(report.get_date_filters(START, END), self.overlap_filters(START, END))

    def test_an_unknown_date_filter_raises(self):
        with self.assertRaisesMessage(ImproperlyConfigured, "got 'overlaps'"):
            self.get_report(date_filter="overlaps")

    def test_overlap_without_an_end_field_raises(self):
        with self.assertRaises(ImproperlyConfigured) as raised:
            self.get_report(end_date_field_name=None, date_filter="overlap")
        self.assertEqual(
            str(raised.exception), "date_filter 'overlap' needs start_date_field_name and end_date_field_name"
        )

    def test_overlap_filter_selects_rows_and_totals(self):
        self.assertEqual(self.totals(self.get_report(date_filter="overlap")), {"basic": 11, "pro": 100})

    def test_a_custom_rule_overrides_the_hook(self):
        self.assertEqual(self.totals(self.get_report(StartedInWindowGenerator)), {"basic": 10, "pro": 100})

    def test_overlap_filter_counts_each_month_a_subscription_runs(self):
        report = self.get_report(
            date_filter="overlap",
            columns=["plan"],
            time_series_pattern="monthly",
            time_series_columns=[subscription_amount],
        )
        self.assertEqual(
            self.monthly(report),
            {
                "basic": [1, 1, 11, 11, 11, 1, 1, 1, 1, 1, 1, 1],
                "pro": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 100, 100],
            },
        )

    def test_overlap_filter_joins_crosstab_custom_filters_of_every_shape(self):
        report = self.get_report(
            date_filter="overlap",
            columns=["plan", "__crosstab__"],
            crosstab_columns=[subscription_amount],
            crosstab_ids_custom_filters=CROSSTAB_SHAPES,
        )
        rows = {row["plan"]: row for row in report.get_report_data()}
        names = [col["name"] for col in report.get_crosstab_parsed_columns()]
        self.assertEqual(
            {plan: [row[name] for name in names] for plan, row in rows.items()},
            {"basic": [11, 0, 1], "pro": [0, 100, 0]},
        )

    def test_hook_receives_the_column_and_its_period(self):
        calls = []

        class RecordingGenerator(ReportGenerator):
            def get_date_filters(self, start_date, end_date, column=None):
                """Record each call, then filter as the default does."""
                calls.append((column and column["name"], start_date))
                return super().get_date_filters(start_date, end_date, column)

        report = self.get_report(
            RecordingGenerator,
            time_series_pattern="monthly",
            time_series_columns=[subscription_amount],
        )
        report.get_report_data()
        period_starts = [col["start_date"] for col in report.get_time_series_parsed_columns()]
        self.assertEqual(calls[:2], [(None, START), ("subscription_amount", START)])
        self.assertEqual([start for _, start in calls[2:]], period_starts)
        self.assertEqual(len(period_starts), 12)


class TestOpeningBalanceDateFilter(SubscriptionTestBase):
    def test_opening_balance_cuts_on_the_start_date_field(self):
        client = Client.objects.create(name="Client")
        product = Product.objects.create(name="Product")
        for created_at, price in ((datetime.datetime(2019, 12, 1), 7), (datetime.datetime(2020, 2, 1), 70)):
            SimpleSales.objects.create(
                slug="sale",
                doc_date=datetime.datetime(2020, 3, 1, tzinfo=datetime.timezone.utc),
                created_at=created_at.replace(tzinfo=datetime.timezone.utc),
                client=client,
                product=product,
                quantity=1,
                price=price,
            )
        report = ReportGenerator(
            report_model=SimpleSales,
            date_field="doc_date",
            start_date_field_name="created_at",
            columns=["__fb__"],
            start_date=datetime.datetime(2020, 1, 1, tzinfo=datetime.timezone.utc),
            end_date=datetime.datetime(2020, 12, 31, tzinfo=datetime.timezone.utc),
        )
        self.assertEqual(report.get_report_data()[0]["__fb__"], 7)

    def test_opening_balance_needs_a_start_lookup(self):
        with self.assertRaisesMessage(ImproperlyConfigured, "start_date__gte"):
            self.get_report(date_filter="overlap", columns=["plan", opening_amount])

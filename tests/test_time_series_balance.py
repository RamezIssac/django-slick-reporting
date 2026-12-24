import datetime
from decimal import Decimal
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.core.exceptions import ImproperlyConfigured
from django.db.models import Max, Q
from django.test import TestCase

from slick_reporting.fields import BalanceReportField, ComputationField, FirstBalanceField, TotalReportField
from slick_reporting.generator import ReportGenerator

from .models import Client, Product, SimpleSales, Subscription

START = datetime.datetime(2024, 3, 1, tzinfo=datetime.timezone.utc)
DAYS = 10
SALES, RETURNS = [Q(flag="sales")], [Q(flag="return")]
ONLY_A = {"product__name": "A"}


def day(number):
    """Midnight of the day `number` days after START."""
    return START + datetime.timedelta(days=number)


def balance(sales, before, since=None, plus=("sales",), field="value"):
    """Sales less returns among `sales` dated from `since` up to `before`, counted row by row."""
    return sum(
        (getattr(sale, field) or 0) * (1 if sale.flag in plus else -1)
        for sale in sales
        if sale.flag in (*plus, "return") and sale.doc_date < before and (since is None or sale.doc_date >= since)
    )


def closing(in_group, column, sales):
    """The closing balance of a group at the end of the column's period."""
    return balance(in_group, column["end_date"])


def product_a(sales):
    """The rows of product A."""
    return [sale for sale in sales if sale.product.name == "A"]


def largest(sales, before, since=None):
    """The largest value among `sales` dated from `since` up to `before`, 0 without rows."""
    values = [sale.value for sale in sales if sale.doc_date < before and (since is None or sale.doc_date >= since)]
    return max(values, default=0)


class OpeningPlusMovements(ComputationField):
    """A balance with its own `resolve`: the period's movements plus every opening balance it requires."""

    def resolve(self, prepared_results, required_computation_results, current_pk, current_row=None):
        """Add the required opening balances to the movements."""
        movements = super().resolve(prepared_results, required_computation_results, current_pk, current_row)
        return movements + sum(value or 0 for value in required_computation_results.values())


def balance_over(opening, **attrs):
    """A balance field that requires the `opening` field class."""
    return type("BalanceOver", (OpeningPlusMovements,), {"name": "balance_over", "requires": [opening], **attrs})


class OnlyAByPrepare:
    """Counts product A through `prepare`."""

    def prepare(self, q_filters=None, kwargs_filters=None, *args, **kwargs):
        """Add the product filter to the lookups."""
        return super().prepare(q_filters, {**kwargs_filters, **ONLY_A}, *args, **kwargs)


class OnlyAByInitPreparation:
    """Counts product A through `init_preparation`."""

    def init_preparation(self, q_filters=None, kwargs_filters=None, **kwargs):
        """Add the product filter to the lookups."""
        return super().init_preparation(q_filters, {**kwargs_filters, **ONLY_A}, **kwargs)


class OnlyAByAggregation:
    """Counts product A through `apply_aggregation`."""

    def apply_aggregation(self, queryset, group_by=""):
        """Aggregate the rows of product A."""
        return super().apply_aggregation(queryset.filter(**ONLY_A), group_by)


class OnlyAByQueryset:
    """Counts product A through `get_queryset`."""

    def get_queryset(self):
        """Return the rows of product A."""
        return super().get_queryset().filter(**ONLY_A)


class OnlyAByKwargsFilters:
    """Counts product A through `base_kwargs_filters`."""

    base_kwargs_filters = ONLY_A


class OnlyAByQFilters:
    """Counts product A through `base_q_filters`."""

    base_q_filters = [Q(**ONLY_A)]  # noqa: RUF012


class OnlyAByInit:
    """Counts product A through a queryset narrowed in `__init__`."""

    def __init__(self, *args, **kwargs):
        """Narrow the queryset the field was given."""
        super().__init__(*args, **kwargs)
        self.queryset = self.queryset.filter(**ONLY_A)


ONLY_A_RULES = (OnlyAByPrepare, OnlyAByAggregation, OnlyAByQueryset, OnlyAByKwargsFilters, OnlyAByQFilters)


class LargestUnderTheSumName:
    """Stores the largest value of each client under the name the stock Sum uses."""

    def apply_aggregation(self, queryset, group_by=""):
        """Return the largest value per client."""
        rows = queryset.values(group_by).annotate(value__sum=Max("value"))
        return {str(row[group_by]): row for row in rows}


class DayBeforeBalance(BalanceReportField):
    """A balance whose `init_preparation`, with today's signature, starts each period a day early."""

    name = "day_before_balance"

    def init_preparation(self, q_filters=None, kwargs_filters=None, **kwargs):
        """Move the period start a day back."""
        start = kwargs_filters["doc_date__gte"] - datetime.timedelta(days=1)
        return super().init_preparation(q_filters, {**kwargs_filters, "doc_date__gte": start}, **kwargs)


class TwoArguments:
    """An `init_preparation` that takes the two filter arguments only."""

    def init_preparation(self, q_filters=None, kwargs_filters=None):
        """Prepare as the stock field does."""
        return super().init_preparation(q_filters, kwargs_filters)


class DoubledBalance(BalanceReportField):
    """A balance with its own `resolve`: twice the closing balance."""

    name = "doubled_balance"

    def resolve(self, prepared_results, required_computation_results, current_pk, current_row=None):
        """Double the stock closing balance."""
        return 2 * super().resolve(prepared_results, required_computation_results, current_pk, current_row)


class OpeningWithPeriodTotal(FirstBalanceField):
    """An opening balance that requires the period's total and adds it."""

    name = "__fb_with_total__"
    requires = [TotalReportField]  # noqa: RUF012

    def resolve(self, prepared_results, required_computation_results, current_pk, current_row=None):
        """Add the required period total to the opening balance."""
        opening = super().resolve(prepared_results, required_computation_results, current_pk, current_row)
        return opening + required_computation_results["__total__"]


class AlternatingProductGenerator(ReportGenerator):
    """A rule per column: the periods that start on an odd day count product A only."""

    product_as_q = True

    def get_date_filters(self, start_date, end_date, column=None):
        """Add the product filter to odd periods, as a Q object or as a lookup."""
        q_filters, kwargs_filters = super().get_date_filters(start_date, end_date, column)
        if column and (start_date - START).days % 2:
            if self.product_as_q:
                return [Q(**ONLY_A)], kwargs_filters
            kwargs_filters.update(ONLY_A)
        return q_filters, kwargs_filters


class TimeSeriesBalanceTest(TestCase):
    """A balance in a time series equals a row by row count, whether its opening balance is carried from the period
    before or read again. The pinned query counts tell the two apart: a period reads 2 sides, an opening 2 more."""

    carried = 1 + 2 + 2 * DAYS
    read_each_period = 1 + 4 * DAYS

    @classmethod
    def setUpTestData(cls):
        """Early has rows before the window, Late starts on day 4, Gone stops on day 1; one row has no side."""
        products = {name: Product.objects.create(name=name, category="small") for name in "AB"}
        countries = {"Early": "EG", "Late": "US", "Gone": "EG"}
        clients = {name: Client.objects.create(name=name, country=country) for name, country in countries.items()}
        rows = [
            ("Early", "A", -40, "sales", 7, None),
            ("Early", "B", -3, "return", 2, 5),
            ("Gone", "A", -10, "sales", 6, None),
            ("Early", "A", 0, "sales", 5, 11),
            ("Gone", "B", 1, "return", 2, None),
            ("Early", "B", 2, "return", 1, None),
            ("Early", "A", 2, "sales", 3, 4),
            ("Early", "A", 3, "other", 50, 9),
            ("Late", "B", 4, "sales", 9, None),
            ("Early", "A", 7, "sales", 11, None),
            ("Late", "A", 8, "return", 4, 3),
            ("Early", "A", 12, "sales", 100, 8),
        ]
        for client, product, offset, flag, quantity, object_id in rows:
            SimpleSales.objects.create(
                doc_date=day(offset) + datetime.timedelta(hours=10),
                client=clients[client],
                product=products[product],
                quantity=quantity,
                price=Decimal("1.25"),
                flag=flag,
                object_id=object_id,
            )

    def report(self, generator=ReportGenerator, **options):
        """A daily balance per client over the first ten days of March: sales less returns."""
        defaults = {
            "report_model": SimpleSales,
            "date_field": "doc_date",
            "group_by": "client",
            "columns": ["name"],
            "time_series_pattern": "daily",
            "time_series_columns": ["__balance__"],
            "start_date": START,
            "end_date": day(DAYS),
            "doc_type_plus_list": SALES,
            "doc_type_minus_list": RETURNS,
        }
        return generator(**{**defaults, **options})

    def check(self, queries, expected=closing, label=("name",), group=lambda sale: (sale.client.name,), **options):
        """Run the report in `queries` queries and compare each time series cell with `expected`, which gets the
        rows of the cell's group, the parsed column and all rows. `group` gives a sale's values of the `label` columns.
        """
        with self.assertNumQueries(queries):
            report = self.report(**options)
            data = report.get_report_data()
        sales = list(SimpleSales.objects.select_related("client", "product"))
        in_window = [sale for sale in sales if report.start_date <= sale.doc_date <= report.end_date]
        labels = [tuple(row[name] for name in label) for row in data]
        self.assertEqual(sorted(labels), sorted({group(sale) for sale in in_window} - {None}))
        for row, row_label in zip(data, labels):
            in_group = [sale for sale in sales if group(sale) == row_label]
            for column in report.get_time_series_parsed_columns():
                with self.subTest(group=row_label, column=column["name"]):
                    self.assertEqual(row[column["name"]], expected(in_group, column, sales))

    def test_daily_balance_per_client(self):
        self.check(self.carried)

    def test_group_by_several_fields(self):
        self.check(
            self.carried,
            group_by=["client", "product"],
            columns=["client__name", "product__name"],
            label=("client__name", "product__name"),
            group=lambda sale: (sale.client.name, sale.product.name),
        )

    def test_group_by_a_field_of_a_relation(self):
        self.check(
            self.carried,
            group_by="client__country",
            columns=["client__country"],
            label=("client__country",),
            group=lambda sale: (sale.client.country,),
        )

    def test_no_group_from_before_the_first_row(self):
        # the total 2 + the opening balance 2 + 2 per day; the first days sum no row at all
        self.check(
            2 + 2 + 2 * DAYS,
            group_by=None,
            columns=["__total__"],
            start_date=day(-45),
            end_date=day(-45 + DAYS),
            label=(),
            group=lambda sale: (),
        )

    def test_opening_balance_column_beside_the_balance(self):
        def expected(in_group, column, sales):
            """The opening column holds the balance at the period start."""
            end = column["start_date"] if column["original_name"] == "__fb__" else column["end_date"]
            return balance(in_group, end)

        self.check(self.carried, expected, time_series_columns=["__fb__", "__balance__"])

    def test_crosstab_columns_in_the_time_series(self):
        product, other = Product.objects.order_by("name")

        def expected(in_group, column, sales):
            """A crosstab column counts its product or products, the remainder every other product."""
            if "id" in column:
                ids = column["id"] if isinstance(column["id"], list) else [product.pk]
                in_group = [sale for sale in in_group if (sale.product_id in ids) != column["is_remainder"]]
            return balance(in_group, column["end_date"])

        crosstabs = {
            "an id and the remainder": {"crosstab_field": "product", "crosstab_ids": [product.pk]},
            "lists of ids": {
                "crosstab_field": "product__id__in",
                "crosstab_ids": [[product.pk], [other.pk]],
                "crosstab_compute_remainder": False,
            },
        }
        for name, options in crosstabs.items():
            with self.subTest(name):
                # per day 3 columns (plain and 2 crosstab) x 2, their 3 openings x 2, 2 crosstab columns x 4
                self.check(
                    1 + 6 * DAYS + 6 + 8,
                    expected,
                    columns=["name", "__time_series__", "__crosstab__"],
                    crosstab_columns=["__balance__"],
                    **options,
                )

    def test_custom_periods(self):
        def later_boundary(in_group, column, sales):
            """A period that ends before it starts has no movements: it closes on its opening balance."""
            return balance(in_group, max(column["start_date"], column["end_date"]))

        periods = {
            "touching": ([(0, 3), (3, 5), (5, 9)], 1 + 2 + 2 * 3),
            "empty, then touching": ([(3, 3), (3, 8)], 1 + 2 + 2 * 2),
            "gap": ([(0, 3), (3, 5), (6, 9)], 1 + 2 + 2 * 3 + 2),
            "overlap": ([(0, 4), (2, 6)], 1 + 4 * 2),
            "ends before it starts, then touching": ([(5, 3), (3, 8)], 1 + 4 * 2),
        }
        for name, (days, queries) in periods.items():
            dates = [(day(first), day(last)) for first, last in days]
            with self.subTest(name):
                self.check(queries, later_boundary, time_series_pattern="custom", time_series_custom_dates=dates)

    def test_custom_period_with_a_start_that_does_not_compare_with_its_end(self):
        dates = [(day(0).replace(tzinfo=None), day(3)), (day(3), day(8))]
        with self.assertWarnsRegex(RuntimeWarning, "naive datetime"):
            self.check(1 + 4 * 2, time_series_pattern="custom", time_series_custom_dates=dates)

    def test_time_zone_change_inside_the_window(self):
        berlin = ZoneInfo("Europe/Berlin")
        sale = SimpleSales.objects.filter(client__name="Early", flag="sales").first()
        for hour in ("2024-03-30T22:30", "2024-03-30T23:30", "2024-03-31T21:30", "2024-03-31T22:30"):
            sale.pk = None
            sale.doc_date = datetime.datetime.fromisoformat(hour + "+00:00")
            sale.save()
        start = datetime.datetime(2024, 3, 29, tzinfo=berlin)
        self.check(1 + 2 + 2 * 5, start_date=start, end_date=start + datetime.timedelta(days=5))

    def test_custom_periods_around_a_repeated_hour(self):
        berlin = ZoneInfo("Europe/Berlin")
        sale = SimpleSales.objects.filter(client__name="Early", flag="sales").first()
        for hour in ("2024-10-26T23:00", "2024-10-27T00:45", "2024-10-27T05:00"):
            sale.pk = None
            sale.doc_date = datetime.datetime.fromisoformat(hour + "+00:00")
            sale.save()
        # 02:30 comes twice on 2024-10-27: one period ends on one pass, the next starts on the other
        first_pass = datetime.datetime(2024, 10, 27, 2, 30, tzinfo=berlin)
        second_pass = first_pass.replace(fold=1)
        for end, start in ((first_pass, second_pass), (second_pass, first_pass)):
            dates = [(first_pass.replace(hour=0, minute=0), end), (start, first_pass.replace(day=28))]
            with self.subTest(end_fold=end.fold):
                self.check(
                    1 + 4 * 2,
                    time_series_pattern="custom",
                    time_series_custom_dates=dates,
                    start_date=dates[0][0],
                    end_date=dates[1][1],
                )

    def test_filters_per_column(self):
        def expected(in_group, column, sales):
            """Odd periods count product A, before and inside the period."""
            odd = (column["start_date"] - START).days % 2
            return balance(product_a(in_group) if odd else in_group, column["end_date"])

        for product_as_q in (True, False):
            generator = type("Generator", (AlternatingProductGenerator,), {"product_as_q": product_as_q})
            with self.subTest(product_as_q=product_as_q):
                self.check(self.read_each_period, expected, generator=generator)

    def test_a_filter_on_every_column_is_carried(self):
        def expected(in_group, column, sales):
            """Every period counts product A."""
            return balance(product_a(in_group), column["end_date"])

        def group(sale):
            """Gone has no row of product A inside the window."""
            return None if sale.client.name == "Gone" else (sale.client.name,)

        self.check(self.carried, expected, kwargs_filters=ONLY_A, group=group)

    def test_own_resolve_is_carried(self):
        def expected(in_group, column, sales):
            """Twice the closing balance."""
            return 2 * balance(in_group, column["end_date"])

        self.check(self.carried, expected, time_series_columns=[DoubledBalance])

    def test_overall_balance_is_carried(self):
        def expected(in_group, column, sales):
            """Every client row holds the balance of all clients."""
            return balance(sales, column["end_date"])

        opening = type("Overall", (FirstBalanceField,), {"name": "__fb_overall__", "prevent_group_by": True})
        self.check(self.carried, expected, time_series_columns=[balance_over(opening, prevent_group_by=True)])

    def test_opening_with_its_own_rule_is_read_each_period(self):
        def expected(in_group, column, sales):
            """Product A before the period, every product inside it."""
            start = column["start_date"]
            return balance(product_a(in_group), start) + balance(in_group, column["end_date"], since=start)

        for rule in (*ONLY_A_RULES, OnlyAByInitPreparation, OnlyAByInit):
            opening = type("Opening", (rule, FirstBalanceField), {"name": "__fb_a__"})
            with self.subTest(rule.__name__):
                self.check(self.read_each_period, expected, time_series_columns=[balance_over(opening)])

    def test_balance_with_its_own_rule_reads_each_opening(self):
        def expected(in_group, column, sales):
            """Every product before the period, product A inside it."""
            start = column["start_date"]
            return balance(in_group, start) + balance(product_a(in_group), column["end_date"], since=start)

        for rule in ONLY_A_RULES:
            field = type("Balance", (rule, BalanceReportField), {"name": "balance_a"})
            with self.subTest(rule.__name__):
                self.check(self.read_each_period, expected, time_series_columns=[field])

    def test_init_preparation_overrides_keep_working(self):
        two_arguments = type("Balance", (TwoArguments, BalanceReportField), {"name": "two_argument_balance"})
        for field in (DayBeforeBalance, two_arguments):
            with self.subTest(field.__name__):
                self.check(self.read_each_period, time_series_columns=[field])

    def test_field_without_requirements_keeps_its_init_preparation_signature(self):
        def expected(in_group, column, sales):
            """The period's own movements."""
            return balance(in_group, column["end_date"], since=column["start_date"])

        total = type("Total", (TwoArguments, TotalReportField), {"name": "two_argument_total"})
        self.check(1 + 2 * DAYS, expected, time_series_columns=[total])

    def test_opening_that_differs_from_its_balance_is_read_each_period(self):
        def sales_only(in_group, column, sales):
            """Sales plus returns before the period, sales less returns inside it."""
            start = column["start_date"]
            return balance(in_group, start, plus=("sales", "return")) + balance(in_group, column["end_date"], start)

        def quantity(in_group, column, sales):
            """The quantity balance before the period, the value balance inside it."""
            start = column["start_date"]
            return balance(in_group, start, field="quantity") + balance(in_group, column["end_date"], since=start)

        def all_clients(in_group, column, sales):
            """The balance of all clients before the period, the client's own inside it."""
            start = column["start_date"]
            return balance(sales, start) + balance(in_group, column["end_date"], since=start)

        def with_total(in_group, column, sales):
            """The opening adds the period's total it requires: the period counts twice."""
            start = column["start_date"]
            return balance(in_group, start) + 2 * balance(in_group, column["end_date"], since=start)

        cases = {
            "sides": (sales_only, {"plus_side_q": [Q(flag__in=["sales", "return"])], "minus_side_q": [Q(pk=None)]}),
            "calculation_field": (quantity, {"calculation_field": "quantity"}),
            "prevent_group_by": (all_clients, {"prevent_group_by": True}),
        }
        for name, (expected, attrs) in cases.items():
            opening = type("Opening", (FirstBalanceField,), {"name": "__fb_other__", **attrs})
            with self.subTest(name):
                self.check(self.read_each_period, expected, time_series_columns=[balance_over(opening)])
        fields = {
            "requires": balance_over(OpeningWithPeriodTotal),
            "two requirements": type(
                "Balance", (OpeningPlusMovements,), {"name": "b", "requires": ["__total__", "__fb__"]}
            ),
        }
        for name, field in fields.items():
            with self.subTest(name):
                self.check(self.read_each_period + 2 * DAYS, with_total, time_series_columns=[field])

    def test_opening_on_its_own_queryset_is_read_each_period(self):
        def expected(in_group, column, sales):
            """Late's rows before the period, the client's own inside it."""
            start = column["start_date"]
            late = [sale for sale in sales if sale.client.name == "Late"]
            return balance(late, start) + balance(in_group, column["end_date"], since=start)

        queryset = SimpleSales.objects.filter(client__name="Late")
        opening = type("Opening", (FirstBalanceField,), {"name": "__fb_late__", "prevent_group_by": True})
        opening.queryset = queryset
        field = balance_over(opening)
        # the first opening field evaluates the class level queryset, 1 query on top of the sides
        self.check(self.read_each_period + 1, expected, time_series_columns=[field])

    def test_sum_that_does_not_add_up_is_read_each_period(self):
        def expected(in_group, column, sales):
            """The largest value before the period plus the largest inside it."""
            start = column["start_date"]
            return largest(in_group, start) + largest(in_group, column["end_date"], since=start)

        largest_opening = type("Opening", (FirstBalanceField,), {"name": "__fb_max__", "calculation_method": Max})
        renamed_opening = type("Opening", (LargestUnderTheSumName, FirstBalanceField), {"name": "__fb_max__"})
        fields = {
            "calculation_method": balance_over(largest_opening, calculation_method=Max),
            "apply_aggregation": type("Balance", (LargestUnderTheSumName, balance_over(renamed_opening)), {}),
        }
        for name, field in fields.items():
            with self.subTest(name):
                # no sides: 1 query per period and 1 per opening
                self.check(
                    1 + 2 * DAYS, expected, time_series_columns=[field], doc_type_plus_list=[], doc_type_minus_list=[]
                )

    def test_queryset_that_does_not_add_up_is_read_each_period(self):
        def distinct_values(in_group, column, sales):
            """The sum of the distinct values before the period plus the distinct values inside it."""
            start, end = column["start_date"], column["end_date"]
            before = {sale.value for sale in sales if sale.doc_date < start}
            return sum(before) + sum({sale.value for sale in sales if start <= sale.doc_date < end})

        def largest_per_client(in_group, column, sales):
            """Each client's largest quantity before the period plus each client's largest inside it."""
            clients = {sale.client_id for sale in sales}
            periods = ((None, column["start_date"]), (column["start_date"], column["end_date"]))
            return sum(
                max(
                    (
                        s.quantity
                        for s in sales
                        if s.client_id == client and s.doc_date < end and (not start or s.doc_date >= start)
                    ),
                    default=0,
                )
                for client in clients
                for start, end in periods
            )

        opening = type("Opening", (FirstBalanceField,), {"name": "__fb_largest__", "calculation_field": "largest"})
        cases = {
            "distinct": (distinct_values, SimpleSales.objects.values("value").distinct(), ["__balance__"]),
            "grouped": (
                largest_per_client,
                SimpleSales.objects.values("client").annotate(largest=Max("quantity")),
                [balance_over(opening, calculation_field="largest")],
            ),
        }
        for name, (expected, queryset, fields) in cases.items():
            with self.subTest(name):
                # no group and no sides: 1 query per period and 1 per opening
                self.check(
                    2 * DAYS,
                    expected,
                    main_queryset=queryset,
                    time_series_columns=fields,
                    group_by=None,
                    columns=[],
                    doc_type_plus_list=[],
                    doc_type_minus_list=[],
                    label=(),
                    group=lambda sale: (),
                )

    def test_custom_querysets_read_each_opening(self):
        self.check(
            4 * DAYS,
            group_by=None,
            group_by_custom_querysets=[SimpleSales.objects.filter(client__name="Early")],
            columns=["__index__"],
            label=("__index__",),
            group=lambda sale: (0,) if sale.client.name == "Early" else None,
        )

    def test_carried_opening_balances_equal_the_ones_read(self):
        nullable = type("Opening", (FirstBalanceField,), {"name": "__fb_object__", "calculation_field": "object_id"})
        reports = {
            "per client": {},
            "no group, before the first row": {
                "group_by": None,
                "columns": ["__total__"],
                "start_date": day(-45),
                "end_date": day(-35),
            },
            "no sides": {"doc_type_plus_list": [], "doc_type_minus_list": []},
            "sums of a nullable field": {
                "time_series_columns": [balance_over(nullable, calculation_field="object_id")]
            },
        }
        for name, options in reports.items():
            carried = self.report(**options)
            with patch.object(ComputationField, "_carry_forward", return_value={}):
                read = self.report(**options)
            self.assertEqual(carried.get_report_data(), read.get_report_data())
            for column, field in carried.report_fields_classes.items():
                for required, prepared in field._required_prepared_results.items():
                    expected = read.report_fields_classes[column]._required_prepared_results[required]
                    with self.subTest(name, column=column):
                        self.assertEqual(prepared["instance"]._cache, expected["instance"]._cache)


class StartAndEndDateBalanceTest(TestCase):
    """A balance over records with a start and an end date field, monthly over 2020."""

    opening = type("Opening", (FirstBalanceField,), {"name": "__fb_amount__", "calculation_field": "amount"})
    amount_balance = balance_over(opening, calculation_field="amount")

    @classmethod
    def setUpTestData(cls):
        """Subscriptions that start before, inside and after 2020, one of them ending two months after its start."""
        for start_date, end_date, amount in (
            (datetime.date(2019, 6, 1), datetime.date(2019, 8, 1), 1),
            (datetime.date(2020, 3, 10), datetime.date(2020, 5, 20), 10),
            (datetime.date(2020, 4, 2), datetime.date(2020, 4, 20), 100),
            (datetime.date(2020, 11, 15), None, 1000),
            (datetime.date(2021, 2, 1), datetime.date(2021, 2, 3), 10000),
        ):
            Subscription.objects.create(plan="basic", start_date=start_date, end_date=end_date, amount=amount)

    def check(self, queries, counted, generator=ReportGenerator, **options):
        """Run the monthly report in `queries` queries and compare each month with the amounts `counted` selects."""
        with self.assertNumQueries(queries):
            report = generator(
                report_model=Subscription,
                group_by="plan",
                start_date_field_name="start_date",
                end_date_field_name="end_date",
                columns=["plan"],
                time_series_pattern="monthly",
                time_series_columns=[self.amount_balance],
                start_date=datetime.date(2020, 1, 1),
                end_date=datetime.date(2020, 12, 31),
                **options,
            )
            (row,) = report.get_report_data()
        columns = report.get_time_series_parsed_columns()
        self.assertEqual(len(columns), 12)
        for column in columns:
            expected = sum(sub.amount for sub in Subscription.objects.all() if counted(sub, column["end_date"]))
            with self.subTest(column=column["name"]):
                self.assertEqual(row[column["name"]], expected)

    def test_two_date_fields_read_each_opening(self):
        # a record that starts before a month and ends inside it is in that month's opening balance only
        self.check(1 + 2 * 12, lambda sub, end: sub.end_date is not None and sub.end_date < end)

    def test_rule_on_the_start_date_alone_is_carried(self):
        class StartedInPeriodGenerator(ReportGenerator):
            """Counts a subscription in the period it starts in."""

            def get_date_filters(self, start_date, end_date, column=None):
                """Select the subscriptions that start inside the window."""
                return [], {"start_date__gte": start_date, "start_date__lt": end_date}

        self.check(1 + 1 + 12, lambda sub, end: sub.start_date < end, generator=StartedInPeriodGenerator)

    def test_overlap_date_filter_still_needs_a_start_lookup(self):
        with self.assertRaisesMessage(ImproperlyConfigured, "start_date__gte"):
            self.check(0, None, date_filter="overlap")

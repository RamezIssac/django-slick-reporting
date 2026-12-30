import datetime
import json
from unittest.mock import patch

from django.contrib.auth.models import User
from django.db.models import Count, Q
from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone

from slick_reporting import app_settings
from slick_reporting.fields import ComputationField
from slick_reporting.forms import report_form_factory
from slick_reporting.generator import ListViewReportGenerator, ReportGenerator
from slick_reporting.views import ReportView

from .models import Client, Order, Product, SimpleSales, SimpleSales2, UserJoined, VipClient, VipSale
from .views import SimpleSalesListReport

START = datetime.datetime(2020, 1, 1, tzinfo=datetime.timezone.utc)
END = datetime.datetime(2020, 12, 31, tzinfo=datetime.timezone.utc)
MID = datetime.datetime(2020, 6, 15, tzinfo=datetime.timezone.utc)


class DateBoundaryTestBase(TestCase):
    """One sale at midnight of the start date, one mid window and one at midnight of the end date."""

    @classmethod
    def setUpTestData(cls):
        cls.clients = {}
        cls.products = {}
        for key, doc_date, price in (("start", START, 100), ("mid", MID, 50), ("end", END, 200)):
            client = Client.objects.create(name=f"Client {key}")
            product = Product.objects.create(name=f"Product {key}")
            SimpleSales.objects.create(
                slug=f"sale-{key}", doc_date=doc_date, client=client, product=product, quantity=1, price=price
            )
            cls.clients[key] = client
            cls.products[key] = product

    def key_of(self, pk, objects):
        return next(key for key, obj in objects.items() if obj.pk == pk)


class TestGroupByDateBoundaries(DateBoundaryTestBase):
    def test_group_by_report(self):
        report = ReportGenerator(
            report_model=SimpleSales,
            date_field="doc_date",
            group_by="client",
            columns=["id", "__total__"],
            start_date=START,
            end_date=END,
        )
        totals = {self.key_of(row["id"], self.clients): row["__total__"] for row in report.get_report_data()}
        self.assertEqual(totals, {"start": 100, "mid": 50, "end": 200})


class TestPrecomputedCrosstabDateBoundaries(DateBoundaryTestBase):
    def test_precomputed_crosstab_report(self):
        report = ReportGenerator(
            report_model=SimpleSales,
            date_field="doc_date",
            group_by="product",
            crosstab_field="client",
            crosstab_columns=["value"],
            crosstab_precomputed=True,
            columns=["id", "__crosstab__"],
            start_date=START,
            end_date=END,
        )
        data = report.get_report_data()
        values = {}
        for row in data:
            product_key = self.key_of(row["id"], self.products)
            values[product_key] = row[f"valueCT{self.clients[product_key].pk}"]
        self.assertEqual(values, {"start": 100, "mid": 50, "end": 200})


class TestListReportDateBoundaries(DateBoundaryTestBase):
    def get_slugs(self, **kwargs):
        report = ListViewReportGenerator(
            report_model=SimpleSales,
            date_field="doc_date",
            columns=["slug", "value"],
            start_date=START,
            end_date=END,
            **kwargs,
        )
        return sorted(row["slug"] for row in report.get_report_data())

    def test_list_report(self):
        self.assertEqual(self.get_slugs(), ["sale-end", "sale-mid", "sale-start"])

    def test_list_report_q_filters(self):
        self.assertEqual(self.get_slugs(q_filters=[Q(slug="sale-mid")]), ["sale-mid"])


class ListContainer:
    def slug_upper(self, obj):
        return obj["slug"].upper()

    def instance_slug(self, obj):
        return obj.slug


class ListGeneratorWithAttribute(ListViewReportGenerator):
    def slug_title(self, obj, row):
        return obj["slug"].title()


class GroupByContainer:
    def name_and_total(self, obj, row):
        return f"{obj['name']}: {row['__total__']}"


class TestRecordDataColumns(DateBoundaryTestBase):
    def test_list_report_container_method(self):
        report = ListViewReportGenerator(
            report_model=SimpleSales,
            date_field="doc_date",
            columns=["slug", "slug_upper"],
            start_date=START,
            end_date=END,
            container_class=ListContainer(),
        )
        self.assertEqual(
            sorted(row["slug_upper"] for row in report.get_report_data()), ["SALE-END", "SALE-MID", "SALE-START"]
        )

    def test_list_report_of_method_columns_only_gets_instances(self):
        report = ListViewReportGenerator(
            report_model=SimpleSales,
            date_field="doc_date",
            columns=["instance_slug"],
            start_date=START,
            end_date=END,
            container_class=ListContainer(),
        )
        self.assertEqual(
            sorted(row["instance_slug"] for row in report.get_report_data()), ["sale-end", "sale-mid", "sale-start"]
        )

    def test_list_report_generator_method(self):
        report = ListGeneratorWithAttribute(
            report_model=SimpleSales,
            date_field="doc_date",
            columns=["slug", "slug_title"],
            start_date=START,
            end_date=END,
        )
        self.assertEqual(
            sorted(row["slug_title"] for row in report.get_report_data()), ["Sale-End", "Sale-Mid", "Sale-Start"]
        )

    def test_group_by_report_container_method(self):
        report = ReportGenerator(
            report_model=SimpleSales,
            date_field="doc_date",
            group_by="client",
            columns=["name", "__total__", "name_and_total"],
            start_date=START,
            end_date=END,
            container_class=GroupByContainer(),
        )
        self.assertEqual(
            sorted(row["name_and_total"] for row in report.get_report_data()),
            ["Client end: 200", "Client mid: 50", "Client start: 100"],
        )


class TestListViewFormClass(TestCase):
    def get_form_fields(self, **attrs):
        view_class = type("ListView", (SimpleSalesListReport,), attrs)
        view = view_class()
        view.request = RequestFactory().get("/")
        return sorted(view.get_form_class().base_fields)

    def test_default_form_matches_report_view_form(self):
        self.assertEqual(
            self.get_form_fields(), ["client_id", "content_type_id", "end_date", "product_id", "start_date"]
        )

    def test_filters_build_a_model_form(self):
        self.assertEqual(self.get_form_fields(filters=["client", "doc_date"]), ["client", "doc_date"])


def utc(*args):
    return datetime.datetime(*args, tzinfo=datetime.timezone.utc)


class TestInclusiveEndDate(TestCase):
    @classmethod
    def setUpTestData(cls):
        client = Client.objects.create(name="Client")
        product = Product.objects.create(name="Product")
        for slug, doc_date, price in (
            ("jan-31", utc(2020, 1, 31, 23, 0), 1),
            ("feb-01", utc(2020, 2, 1), 10),
            ("mar-10", utc(2020, 3, 10), 100),
            ("mar-20", utc(2020, 3, 20), 1000),
            ("dec-31-15:00:00.5", utc(2020, 12, 31, 15, 0, 0, 500000), 10000),
            ("dec-31-15:00:01", utc(2020, 12, 31, 15, 0, 1), 100000),
            ("dec-31-23:59:59.4", utc(2020, 12, 31, 23, 59, 59, 400000), 1000000),
        ):
            SimpleSales.objects.create(
                slug=slug, doc_date=doc_date, client=client, product=product, quantity=1, price=price
            )
        UserJoined.objects.create(username="last-day", date_joined=datetime.date(2020, 12, 31))

    def get_report(self, end_date, time_series_pattern="monthly", **kwargs):
        return ReportGenerator(
            report_model=SimpleSales,
            date_field="doc_date",
            group_by="client",
            columns=["name", "__total__", "__time_series__"],
            time_series_pattern=time_series_pattern,
            time_series_columns=["__total__"],
            start_date=utc(2020, 1, 1),
            end_date=end_date,
            **kwargs,
        )

    def get_total(self, end_date):
        return self.get_report(end_date).get_report_data()[0]["__total__"]

    def get_buckets(self, report):
        row = report.get_report_data()[0]
        return {col["start_date"].month: row[col["name"]] for col in report.get_time_series_parsed_columns()}, row

    def test_end_of_day_includes_its_last_second(self):
        self.assertEqual(self.get_total(utc(2020, 12, 31, 23, 59, 59)), 1111111)

    def test_typed_time_includes_that_second_only(self):
        self.assertEqual(self.get_total(utc(2020, 12, 31, 15, 0)), 11111)

    def test_midnight_stays_midnight(self):
        self.assertEqual(self.get_total(utc(2020, 12, 31)), 1111)

    def test_date_end_date_means_the_whole_day(self):
        report = ListViewReportGenerator(
            report_model=UserJoined,
            date_field="date_joined",
            columns=["username"],
            start_date=datetime.date(2020, 1, 1),
            end_date=datetime.date(2020, 12, 31),
        )
        self.assertEqual([row["username"] for row in report.get_report_data()], ["last-day"])

    def test_default_end_date_is_kept(self):
        default_end = utc(2020, 6, 1, 9, 30)
        with override_settings(SLICK_REPORTING_DEFAULT_END_DATE=default_end):
            report = ReportGenerator(report_model=SimpleSales, date_field="doc_date", columns=["__total__"])
        self.assertEqual(report.end_date, default_end)
        self.assertEqual(report.end_date.utcoffset(), timezone.localtime(default_end).utcoffset())

    def test_midnight_row_counts_only_in_its_own_month(self):
        buckets, _ = self.get_buckets(self.get_report(utc(2020, 2, 29, 23, 59, 59)))
        self.assertEqual(buckets, {1: 1, 2: 10})

    def test_month_buckets_sum_to_total_for_a_window_ending_mid_month(self):
        report = self.get_report(utc(2020, 3, 15, 23, 59, 59))
        buckets, row = self.get_buckets(report)
        self.assertEqual(report.get_time_series_parsed_columns()[-1]["end_date"], utc(2020, 3, 16))
        self.assertEqual(buckets, {1: 1, 2: 10, 3: 100})
        self.assertEqual(sum(buckets.values()), row["__total__"])

    def test_end_on_a_period_boundary_adds_no_trailing_period(self):
        report = self.get_report(utc(2020, 4, 1))
        buckets, row = self.get_buckets(report)
        names = [col["name"] for col in report.get_time_series_parsed_columns()]
        self.assertEqual(len(names), len(set(names)), names)
        self.assertEqual(buckets, {1: 1, 2: 10, 3: 1100})
        self.assertEqual(sum(buckets.values()), row["__total__"])

    def test_boundary_instant_counts_in_the_last_period(self):
        buckets, row = self.get_buckets(self.get_report(utc(2020, 2, 1)))
        self.assertEqual(buckets, {1: 11})
        self.assertEqual(row["__total__"], 11)

    def test_crosstab_on_a_period_boundary_has_unique_columns(self):
        report = self.get_report(
            utc(2020, 4, 1), crosstab_field="product", crosstab_columns=["__total__"], crosstab_compute_remainder=False
        )
        names = [col["name"] for col in report.get_time_series_parsed_columns()]
        self.assertEqual(len(names), len(set(names)), names)

    def test_every_pattern_ends_on_a_boundary_without_a_one_second_period(self):
        for pattern, end_date, count, first_end in (
            ("daily", utc(2020, 1, 5), 4, utc(2020, 1, 2)),
            ("weekly", utc(2020, 1, 15), 2, utc(2020, 1, 8)),
            ("bi-weekly", utc(2020, 1, 29), 2, utc(2020, 1, 15)),
            ("monthly", utc(2020, 4, 1), 3, utc(2020, 2, 1)),
            ("quarterly", utc(2021, 1, 1), 4, utc(2020, 4, 1)),
            ("semiannually", utc(2021, 1, 1), 2, utc(2020, 7, 1)),
            ("annually", utc(2022, 1, 1), 2, utc(2021, 1, 1)),
        ):
            with self.subTest(pattern):
                dates = self.get_report(end_date)._get_time_series_dates(pattern)
                self.assertEqual(len(dates), count, dates)
                self.assertEqual(dates[0][1], first_end)
                self.assertEqual(dates[-1][1], end_date + datetime.timedelta(seconds=1))

    def test_end_one_second_past_a_boundary_keeps_its_own_period(self):
        dates = self.get_report(utc(2020, 4, 1, 0, 0, 1))._get_time_series_dates()
        self.assertEqual(dates[-2:], [(utc(2020, 3, 1), utc(2020, 4, 1)), (utc(2020, 4, 1), utc(2020, 4, 1, 0, 0, 2))])

    def get_names_and_buckets(self, report):
        """Return the time series column names and the figures by column name for the first row."""
        row = report.get_report_data()[0]
        names = [col["name"] for col in report.get_time_series_parsed_columns()]
        return names, {name: row[name] for name in names}

    def test_typed_end_time_on_a_daily_boundary_names_the_last_period_to_the_second(self):
        report = self.get_report(utc(2020, 2, 1, 15), time_series_pattern="daily")
        names, buckets = self.get_names_and_buckets(report)
        self.assertEqual(names[-2:], ["__total__TS20200201", "__total__TS20200201150001"])
        self.assertEqual(buckets["__total__TS20200201"], 1)
        self.assertEqual(buckets["__total__TS20200201150001"], 10)

    def test_typed_end_time_on_a_monthly_boundary_keeps_the_previous_month(self):
        names, buckets = self.get_names_and_buckets(self.get_report(utc(2020, 2, 1, 15)))
        self.assertEqual(names, ["__total__TS20200201", "__total__TS20200201150001"])
        self.assertEqual(list(buckets.values()), [1, 10])

    def test_crosstab_on_a_typed_end_time_has_unique_columns(self):
        report = self.get_report(
            utc(2020, 2, 1, 15),
            crosstab_field="product",
            crosstab_columns=["__total__"],
            crosstab_compute_remainder=False,
        )
        names = [col["name"] for col in report.get_time_series_parsed_columns()]
        self.assertEqual(len(names), len(set(names)), names)

    def test_window_of_one_instant_keeps_its_period(self):
        report = self.get_report(utc(2020, 1, 1))
        self.assertEqual(report._get_time_series_dates(), [(utc(2020, 1, 1), utc(2020, 1, 1, 0, 0, 1))])


class TestEndDateFormField(TestCase):
    def get_form(self, end_date):
        form = report_form_factory(SimpleSales)(data={"end_date": end_date})
        self.assertTrue(form.is_valid(), form.errors)
        return form

    def test_default_initial_is_end_of_today(self):
        initial = report_form_factory(SimpleSales)().fields["end_date"].initial
        self.assertEqual(initial.time(), datetime.time(23, 59, 59))
        self.assertEqual(app_settings.get_end_date().time(), datetime.time(23, 59, 59))

    def test_date_only_input_becomes_end_of_that_day(self):
        form = self.get_form("2020-12-31")
        self.assertEqual(form.get_end_date().strftime("%Y-%m-%d %H:%M:%S"), "2020-12-31 23:59:59")
        self.assertIn('value="2020-12-31 23:59:59"', str(form["end_date"]))

    def test_typed_time_is_kept(self):
        form = self.get_form("2020-12-31 15:00")
        self.assertEqual(form.get_end_date().strftime("%Y-%m-%d %H:%M:%S"), "2020-12-31 15:00:00")
        self.assertIn('value="2020-12-31 15:00"', str(form["end_date"]))

    def test_typed_midnight_stays_midnight(self):
        form = self.get_form("2020-12-31 00:00")
        self.assertEqual(form.get_end_date().strftime("%Y-%m-%d %H:%M:%S"), "2020-12-31 00:00:00")


ROW_COUNT = ComputationField.create(Count, "id", name="row_count")


class JoinedPerUserReport(ReportView):
    """A group-by report over a DateField."""

    report_model = UserJoined
    date_field = "date_joined"
    group_by = "username"
    columns = ["username", ROW_COUNT]


class OrdersPerClientReport(ReportView):
    """A group-by report over a DateTimeField."""

    report_model = Order
    date_field = "date_placed"
    group_by = "client"
    columns = ["name", ROW_COUNT]


class TestDefaultDatesFollowTheClock(TestCase):
    """A server process started on an earlier day still defaults the report to today and counts today's rows."""

    today = datetime.datetime(2031, 6, 15, 10, 0)

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_superuser("viewer")

    def get(self, view_class, data=None, **headers):
        """Call the view as a superuser."""
        request = RequestFactory().get("/", data, **headers)
        request.user = self.user
        return view_class.as_view()(request)

    def load_with_default_dates(self, view_class):
        """Render the form, then load the report JSON with the dates the form shows, as the page does."""
        with patch("slick_reporting.app_settings._get_naive_local_now", return_value=self.today):
            form = self.get(view_class).context_data["form"]
            dates = {name: form[name].value() for name in ("start_date", "end_date")}
            response = self.get(view_class, dates, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(dates["end_date"], datetime.datetime(2031, 6, 15, 23, 59, 59))
        return json.loads(response.content)["data"]

    def test_date_field_row_created_today_counts(self):
        UserJoined.objects.create(username="today", date_joined=self.today.date())
        data = self.load_with_default_dates(JoinedPerUserReport)
        self.assertEqual(data["row_count"], [1])

    def test_datetime_field_row_created_today_counts(self):
        client = Client.objects.create(name="today")
        Order.objects.create(client=client, date_placed=timezone.make_aware(self.today))
        data = self.load_with_default_dates(OrdersPerClientReport)
        self.assertEqual(data["row_count"], [1])

    def test_project_set_default_stays_fixed(self):
        fixed = datetime.datetime(2020, 12, 31, 18, 0)
        project_settings = override_settings(SLICK_REPORTING_SETTINGS={"DEFAULT_END_DATE_TIME": fixed})
        with project_settings, patch("slick_reporting.app_settings._get_naive_local_now", return_value=self.today):
            self.assertEqual(app_settings.SLICK_REPORTING_SETTINGS["DEFAULT_END_DATE_TIME"], fixed)


class TestForeignKeyFilterField(TestCase):
    """A foreign key filter accepts the value its own option carries."""

    def test_key_to_a_multi_table_child_accepts_its_id(self):
        """The key to a child model, whose primary key is a parent link, validates and filters by the child's id."""
        vip = VipClient.objects.create(name="Vip", slug="vip", notes="")
        form = report_form_factory(VipSale)(data={"client_id": [vip.pk]})
        self.assertEqual(form.fields["client_id"].prepare_value(vip), vip.pk)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.get_filters(), (None, {"client_id__in": [vip.pk]}))

    def test_key_with_a_to_field_accepts_that_field(self):
        """The key with ``to_field="name"`` still takes the client's name."""
        client = Client.objects.create(name="Named", slug="named", notes="")
        form = report_form_factory(SimpleSales2)(data={"client_id": ["Named"]})
        self.assertEqual(form.fields["client_id"].prepare_value(client), "Named")
        self.assertTrue(form.is_valid(), form.errors)


class TestCrosstabFormForeignKeyDeduplication(TestCase):
    """A traversing crosstab omits the traversed model foreign key filter by default (#117)."""

    def test_traversing_field_crosstab_omits_root_fk_filter(self):
        from crispy_forms.utils import render_crispy_form

        Client.objects.create(name="Alice", slug="alice", notes="", sex="FEMALE")
        form_cls = report_form_factory(SimpleSales, crosstab_model="client__sex")
        form = form_cls(data={"sex": ["FEMALE"]})

        self.assertIn("sex", form.fields)
        self.assertNotIn("client_id", form.fields)
        self.assertNotIn("client_id", form.foreign_keys)
        self.assertIn("product_id", form.fields)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.get_crosstab_ids(), ["FEMALE"])
        self.assertEqual(form.get_filters(), (None, {}))

        html = render_crispy_form(form, form.get_crispy_helper())
        self.assertIn('name="sex"', html)
        self.assertNotIn('name="client_id"', html)
        self.assertIn('name="product_id"', html)

    def test_traversing_crosstab_tolerates_already_excluded_root_fk(self):
        Client.objects.create(name="Bob", slug="bob", notes="", sex="MALE")
        form_cls = report_form_factory(SimpleSales, crosstab_model="client__sex", excluded_fields=["client_id"])
        form = form_cls()
        self.assertIn("sex", form.fields)
        self.assertNotIn("client_id", form.fields)
        self.assertIn("product_id", form.fields)

    def test_traversing_crosstab_allows_readding_root_fk_via_filter_func(self):
        client = Client.objects.create(name="Carol", slug="carol", notes="", sex="FEMALE")
        form_cls = report_form_factory(
            SimpleSales,
            crosstab_model="client__sex",
            fkeys_filter_func=lambda fks: {**fks, "client_id": SimpleSales._meta.get_field("client")},
        )
        form = form_cls(data={"sex": ["FEMALE"], "client_id": [client.pk]})
        self.assertIn("client_id", form.fields)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.get_crosstab_ids(), ["FEMALE"])
        self.assertEqual(form.get_filters(), (None, {"client_id__in": [client.pk]}))

    def test_direct_fk_crosstab_keeps_its_selector_field(self):
        client = Client.objects.create(name="Dana", slug="dana", notes="", sex="FEMALE")
        form_cls = report_form_factory(SimpleSales, crosstab_model="client")
        form = form_cls(data={"client_id": [client.pk]})
        self.assertIn("client_id", form.fields)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.get_crosstab_ids(), [client.pk])
        self.assertEqual(form.get_filters(), (None, {}))

    def test_non_crosstab_keeps_all_fks_unless_excluded(self):
        form_default = report_form_factory(SimpleSales)()
        self.assertIn("client_id", form_default.fields)
        self.assertIn("product_id", form_default.fields)

        form_excluded = report_form_factory(SimpleSales, excluded_fields=["client_id"])()
        self.assertNotIn("client_id", form_excluded.fields)
        self.assertIn("product_id", form_excluded.fields)

    def test_traversing_fk_crosstab_adds_target_field_and_omits_root_fk(self):
        from crispy_forms.utils import render_crispy_form
        from .models import Agent, Contact

        agent = Agent.objects.create(name="Agent 1")
        contact = Contact.objects.create(address="1 Main St", agent=agent)
        form_default = report_form_factory(SimpleSales, crosstab_model="client__contact")()
        self.assertIn("contact_id", form_default.fields)
        self.assertNotIn("client_id", form_default.fields)
        self.assertFalse(form_default.fields["contact_id"].required)
        self.assertEqual(form_default.fields["contact_id"].initial, "")

        form_cls = report_form_factory(
            SimpleSales,
            crosstab_model="client__contact",
            required=["contact_id"],
            initial={"contact_id": [contact.pk]},
        )
        form = form_cls(data={"contact_id": [contact.pk]})
        self.assertIn("contact_id", form.fields)
        self.assertNotIn("client_id", form.fields)
        self.assertTrue(form.fields["contact_id"].required)
        self.assertEqual(form.fields["contact_id"].initial, [contact.pk])
        self.assertFalse(form.fields["product_id"].required)
        self.assertEqual(form.fields["product_id"].initial, "")
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.get_crosstab_ids(), [contact.pk])
        self.assertEqual(form.get_filters(), (None, {}))

        html = render_crispy_form(form, form.get_crispy_helper())
        self.assertEqual(html.count('name="contact_id"'), 1)
        self.assertNotIn('name="client_id"', html)

    def test_traversing_crosstab_name_collision_with_fkeys_map(self):
        """When a traversing crosstab shares a field name with an fkeys_map entry, the selector wins cleanly."""
        from crispy_forms.utils import render_crispy_form
        from .models import Agent, Contact

        agent = Agent.objects.create(name="Agent 2")
        contact = Contact.objects.create(address="2 Main St", agent=agent)
        contact_field = Client._meta.get_field("contact")
        form_cls = report_form_factory(
            SimpleSales,
            crosstab_model="client__contact",
            fkeys_filter_func=lambda fks: {**fks, "contact_id": contact_field},
        )
        form = form_cls(data={"contact_id": [contact.pk]})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.get_crosstab_ids(), [contact.pk])
        self.assertEqual(form.get_filters(), (None, {}))
        html = render_crispy_form(form, form.get_crispy_helper())
        self.assertEqual(html.count('name="contact_id"'), 1)

        # Scalar traversing collision with an fkeys_map entry of the same name ('sex')
        Client.objects.create(name="Eve", slug="eve", notes="", sex="FEMALE")
        scalar_cls = report_form_factory(
            SimpleSales,
            crosstab_model="client__sex",
            fkeys_filter_func=lambda fks: {**fks, "sex": contact_field},
        )
        scalar_form = scalar_cls(data={"sex": ["FEMALE"]})
        self.assertTrue(scalar_form.is_valid(), scalar_form.errors)
        self.assertEqual(scalar_form.get_crosstab_ids(), ["FEMALE"])
        self.assertEqual(scalar_form.get_filters(), (None, {}))
        scalar_html = render_crispy_form(scalar_form, scalar_form.get_crispy_helper())
        self.assertEqual(scalar_html.count('name="sex"'), 1)

    def test_traversing_reverse_relation_crosstab_does_not_fail(self):
        form_cls = report_form_factory(Client, crosstab_model="simplesales__flag")
        form = form_cls()
        self.assertIn("flag", form.fields)
        self.assertIn("contact_id", form.fields)
        self.assertEqual(list(form.foreign_keys.keys()), ["contact_id"])


class TestCrosstabGroupedByTraversedRelation(TestCase):
    """A crosstab on a traversing field keeps the filter of the relation the report is grouped by."""

    @classmethod
    def setUpTestData(cls):
        cls.alice = Client.objects.create(name="Alice", slug="alice", notes="", sex="FEMALE")
        cls.carol = Client.objects.create(name="Carol", slug="carol", notes="", sex="FEMALE")
        product = Product.objects.create(name="P1", slug="p1")
        for client, quantity in [(cls.alice, 10), (cls.carol, 30)]:
            SimpleSales.objects.create(doc_date=MID, client=client, product=product, quantity=quantity, price=1)
        cls.request = RequestFactory().get("/")
        cls.request.user = User.objects.create_superuser("owner", "owner@example.com", "x")

    def test_factory_keeps_root_fk_when_grouped_by_it(self):
        for group_by in ("client", "client__contact", ["product", "client"]):
            form = report_form_factory(SimpleSales, crosstab_model="client__sex", group_by=group_by)()
            self.assertIn("client_id", form.fields)
            self.assertIn("sex", form.fields)

    def test_factory_drops_root_fk_when_a_list_group_by_leaves_it_out(self):
        """A list group_by without the traversed relation drops its filter like a single field does."""
        form = report_form_factory(SimpleSales, crosstab_model="client__sex", group_by=["product"])()
        self.assertNotIn("client_id", form.fields)
        self.assertIn("product_id", form.fields)

    def test_model_filter_takes_required_and_initial_by_name(self):
        form = report_form_factory(
            SimpleSales, crosstab_model="client__sex", required=["product_id"], initial={"product_id": [7]}
        )()
        self.assertTrue(form.fields["product_id"].required)
        self.assertEqual(form.fields["product_id"].initial, [7])

    def test_widget_func_receives_the_foreign_key(self):
        """``foreign_key_widget_func`` builds each filter from the foreign key it is given."""
        form = report_form_factory(
            SimpleSales, foreign_key_widget_func=lambda f_field: {"required": False, "label": f"By {f_field.name}"}
        )()
        self.assertEqual(form.fields["client_id"].label, "By client")

    def test_view_filters_rows_by_the_grouped_relation(self):
        class SexPerClient(ReportView):
            report_model = SimpleSales
            date_field = "doc_date"
            group_by = "client"
            crosstab_field = "client__sex"
            crosstab_columns = [ComputationField.create(Count, "id", name="count_id")]
            columns = ["name", "__crosstab__"]

        params = {"start_date": START, "end_date": END, "client_id": [self.alice.pk], "sex": ["FEMALE"]}
        result = SexPerClient.run(self.request, params)
        self.assertEqual(result["data"]["name"], ["Alice"])

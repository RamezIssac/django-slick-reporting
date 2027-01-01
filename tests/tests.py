import datetime
from unittest import skip

from django.contrib.auth import get_user_model
from django.db.models import Count, Q, Sum
from django.test import RequestFactory, TestCase, override_settings

from django.urls import reverse

from slick_reporting.fields import ComputationField, BalanceReportField
from slick_reporting.generator import ReportGenerator
from slick_reporting.templatetags.slick_reporting_tags import get_widget
from slick_reporting.views import ReportView
from slick_reporting.registry import ReportFieldRegistry, field_registry
from tests.report_generators import (
    ClientTotalBalance,
    ProductClientSalesMatrix2,
    GroupByCharField,
    GroupByCharFieldPlusTimeSeries,
    TimeSeriesWithOutGroupBy,
    ProductClientSalesMatrixwSimpleSales2,
)
from . import report_generators, views
from .models import (
    Client,
    Contact,
    Product,
    SimpleSales,
    UserJoined,
    SalesWithFlag,
    ComplexSales,
    TaxCode,
    ProductCustomID,
    SalesProductWithCustomID,
    Agent,
    SimpleSales2,
)

User = get_user_model()
SUPER_LOGIN = dict(username="superlogin", password="password")
year = 2026
# The dates a report without dates opens on: the whole year of the fixture, on any day the suite runs.
FIXTURE_WINDOW = {
    "SLICK_REPORTING_DEFAULT_START_DATE": datetime.datetime(year, 1, 1),
    "SLICK_REPORTING_DEFAULT_END_DATE": datetime.datetime(year, 12, 31, 23, 59, 59),
}


def columnar_to_rows(response_data):
    """
    Convert the columnar ``data`` section of a report response
    (a dict mapping column name -> list of values, one per row)
    back to a list of row dicts.
    """
    names = list(response_data.keys())
    row_count = len(response_data[names[0]]) if names else 0
    return [{name: response_data[name][i] for name in names} for i in range(row_count)]


class BaseTestData:
    databases = "__all__"

    @classmethod
    def setUpClass(cls):
        """Open the reports without dates on the fixture's year."""
        window = override_settings(**FIXTURE_WINDOW)
        window.enable()
        cls.addClassCleanup(window.disable)
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()

        User.objects.create_superuser("super", None, "secret")

        user = User.objects.create(is_superuser=True, is_staff=True, **SUPER_LOGIN)
        limited_user = User.objects.create_user(
            is_superuser=False, is_staff=True, username="limited", password="password"
        )
        cls.user = user
        cls.limited_user = limited_user
        agent = Agent.objects.create(name="John")
        agent2 = Agent.objects.create(name="Frank")
        cls.client1 = Client.objects.create(name="Client 1", sex="MALE")
        cls.client1.contact = Contact.objects.create(address="Street 1", agent=agent)
        cls.client1.save()
        cls.client2 = Client.objects.create(name="Client 2", sex="FEMALE")
        cls.client2.contact = Contact.objects.create(address="Street 2", agent=agent)
        cls.client2.save()
        cls.client3 = Client.objects.create(name="Client 3", sex="OTHER")
        cls.client3.contact = Contact.objects.create(address="Street 3", agent=agent2)
        cls.client3.save()
        cls.clientIdle = Client.objects.create(name="Client Idle")

        cls.product1 = Product.objects.create(name="Product 1", category="small", sku="a1b1")
        cls.product2 = Product.objects.create(name="Product 2", category="medium", sku="a2b2")
        cls.product3 = Product.objects.create(name="Product 3", category="big", sku="3333")

        cls.product_w_custom_id1 = ProductCustomID.objects.create(name="Product 1", category="small")
        cls.product_w_custom_id2 = ProductCustomID.objects.create(name="Product 2", category="medium")

        SimpleSales.objects.create(
            doc_date=datetime.datetime(year, 1, 2),
            client=cls.client1,
            product=cls.product1,
            quantity=10,
            price=10,
            created_at=datetime.datetime(year, 1, 5),
        )
        SimpleSales.objects.create(
            doc_date=datetime.datetime(year, 2, 2),
            client=cls.client1,
            product=cls.product1,
            quantity=10,
            price=10,
            created_at=datetime.datetime(year, 2, 3),
        )

        SimpleSales.objects.create(
            doc_date=datetime.datetime(year, 3, 2),
            client=cls.client1,
            product=cls.product1,
            quantity=10,
            price=10,
            created_at=datetime.datetime(year, 3, 3),
        )

        # client 2
        SimpleSales.objects.create(
            doc_date=datetime.datetime(year, 1, 2),
            client=cls.client2,
            product=cls.product1,
            quantity=20,
            price=10,
        )
        SimpleSales.objects.create(
            doc_date=datetime.datetime(year, 2, 2),
            client=cls.client2,
            product=cls.product1,
            quantity=20,
            price=10,
        )

        SimpleSales.objects.create(
            doc_date=datetime.datetime(year, 3, 2),
            client=cls.client2,
            product=cls.product1,
            quantity=20,
            price=10,
        )

        # client 3
        SimpleSales.objects.create(
            doc_date=datetime.datetime(year, 1, 2),
            client=cls.client3,
            product=cls.product1,
            quantity=30,
            price=10,
        )
        SimpleSales.objects.create(
            doc_date=datetime.datetime(year, 2, 2),
            client=cls.client3,
            product=cls.product1,
            quantity=30,
            price=10,
        )

        SimpleSales.objects.create(
            doc_date=datetime.datetime(year, 3, 2),
            client=cls.client3,
            product=cls.product1,
            quantity=30,
            price=10,
        )

        SimpleSales2.objects.create(
            doc_date=datetime.datetime(year, 1, 2),
            client=cls.client1,
            product=cls.product1,
            quantity=10,
            price=10,
            created_at=datetime.datetime(year, 1, 5),
        )
        SimpleSales2.objects.create(
            doc_date=datetime.datetime(year, 2, 2),
            client=cls.client1,
            product=cls.product1,
            quantity=10,
            price=10,
            created_at=datetime.datetime(year, 2, 3),
        )

        SimpleSales2.objects.create(
            doc_date=datetime.datetime(year, 3, 2),
            client=cls.client1,
            product=cls.product1,
            quantity=10,
            price=10,
            created_at=datetime.datetime(year, 3, 3),
        )

        # client 2
        SimpleSales2.objects.create(
            doc_date=datetime.datetime(year, 1, 2),
            client=cls.client2,
            product=cls.product1,
            quantity=20,
            price=10,
        )
        SimpleSales2.objects.create(
            doc_date=datetime.datetime(year, 2, 2),
            client=cls.client2,
            product=cls.product1,
            quantity=20,
            price=10,
        )

        SimpleSales2.objects.create(
            doc_date=datetime.datetime(year, 3, 2),
            client=cls.client2,
            product=cls.product1,
            quantity=20,
            price=10,
        )

        # client 3
        SimpleSales2.objects.create(
            doc_date=datetime.datetime(year, 1, 2),
            client=cls.client3,
            product=cls.product1,
            quantity=30,
            price=10,
        )
        SimpleSales2.objects.create(
            doc_date=datetime.datetime(year, 2, 2),
            client=cls.client3,
            product=cls.product1,
            quantity=30,
            price=10,
        )

        SimpleSales2.objects.create(
            doc_date=datetime.datetime(year, 3, 2),
            client=cls.client3,
            product=cls.product1,
            quantity=30,
            price=10,
        )

        cls.tax1 = TaxCode.objects.create(name="State", tax=8)  # Added three times
        cls.tax2 = TaxCode.objects.create(name="Vat reduced", tax=5)  # Added two times
        cls.tax3 = TaxCode.objects.create(name="Vat full", tax=20)  # Added one time

        sale1 = ComplexSales.objects.create(
            doc_date=datetime.datetime(year, 3, 2),
            client=cls.client3,
            product=cls.product1,
            quantity=30,
            price=10,
            flag="sales",
        )
        sale2 = ComplexSales.objects.create(
            doc_date=datetime.datetime(year, 3, 2),
            client=cls.client3,
            product=cls.product1,
            quantity=30,
            price=10,
            flag="sales",
        )
        sale3 = ComplexSales.objects.create(
            doc_date=datetime.datetime(year, 3, 2),
            client=cls.client3,
            product=cls.product1,
            quantity=30,
            price=10,
            flag="sales",
        )
        sale4 = ComplexSales.objects.create(
            doc_date=datetime.datetime(year, 3, 2),
            client=cls.client3,
            product=cls.product1,
            quantity=30,
            price=10,
            flag="sales-return",
        )
        sale4 = ComplexSales.objects.create(
            doc_date=datetime.datetime(year, 3, 2),
            client=cls.client3,
            product=cls.product2,
            quantity=34,
            price=10,
            flag="sales-return",
        )
        ComplexSales.objects.create(
            doc_date=datetime.datetime(year, 3, 2),
            client=cls.client2,
            product=cls.product1,
            quantity=77,
            price=10,
            flag="",
        )
        sale1.tax.add(cls.tax1)
        sale1.tax.add(cls.tax2)
        sale2.tax.add(cls.tax1)
        sale2.tax.add(cls.tax3)
        sale3.tax.add(cls.tax1)
        sale4.tax.add(cls.tax2)

        SalesProductWithCustomID.objects.create(
            doc_date=datetime.datetime(year, 1, 2),
            client=cls.client1,
            product=cls.product_w_custom_id1,
            quantity=10,
            price=10,
            created_at=datetime.datetime(year, 1, 5),
        )
        SalesProductWithCustomID.objects.create(
            doc_date=datetime.datetime(year, 2, 2),
            client=cls.client1,
            product=cls.product_w_custom_id1,
            quantity=10,
            price=10,
            created_at=datetime.datetime(year, 2, 3),
        )

        SalesProductWithCustomID.objects.create(
            doc_date=datetime.datetime(year, 3, 2),
            client=cls.client1,
            product=cls.product_w_custom_id2,
            quantity=10,
            price=10,
            created_at=datetime.datetime(year, 3, 3),
        )


# @override_settings(ROOT_URLCONF='reporting_tests.urls', RA_CACHE_REPORTS=False, USE_TZ=False)
class ReportTest(BaseTestData, TestCase):
    def test_client_balance(self):
        report = report_generators.ClientTotalBalance()
        data = report.get_report_data()

        self.assertEqual(data[0].get("__balance__"), 300, data[0])

    def test_compute_from_queryset(self):
        report = report_generators.TotalBalanceWithQueryset()
        data = report.get_report_data()
        self.assertEqual(data, [])

    def test_product_total_sales(self):
        report = report_generators.ProductTotalSalesProductWithCustomID()
        data = report.get_report_data()
        self.assertEqual(data[0]["__balance__"], 200)
        self.assertEqual(data[1]["__balance__"], 100)

    def test_product_total_sales_product_custom_id(self):
        report = report_generators.ProductTotalSales()
        data = report.get_report_data()
        self.assertEqual(data[0]["__balance__"], 1800)
        self.assertEqual(data[0]["get_object_sku"], "A1B1")
        self.assertEqual(
            data[0]["average_value"],
            data[0]["__balance__"] / data[0]["__balance_quantity__"],
        )

    def test_product_total_sales_with_percentage(self):
        report = report_generators.ProductTotalSalesWithPercentage()
        data = report.get_report_data()
        self.assertEqual(data[2]["__percent_to_total_balance__"], 50)

    @override_settings(
        SLICK_REPORTING_DEFAULT_START_DATE=datetime.datetime(2020, 1, 1),
        SLICK_REPORTING_DEFAULT_END_DATE=datetime.datetime(2021, 1, 1),
    )
    def test_product_total_sales_with_changed_dated(self):
        report = report_generators.ProductTotalSales()
        data = report.get_report_data()
        self.assertEqual(len(data), 0)

    def test_client_client_sales_monthly(self):
        report = report_generators.ClientSalesMonthlySeries()

        data = report.get_report_data()

        self.assertEqual(data[0].get("__balance__TS%s0301" % year), 200, data[0])
        self.assertEqual(data[0]["__balance__TS%s0201" % year], 100)

        self.assertEqual(data[0]["__total__TS%s0401" % year], 100)
        self.assertEqual(data[0]["__total__TS%s0301" % year], 100)
        self.assertEqual(data[0]["__total__TS%s0201" % year], 100)

        self.assertEqual(data[0]["__debit__TS%s0401" % year], 100)
        self.assertEqual(data[0]["__debit__TS%s0301" % year], 100)
        self.assertEqual(data[0]["__debit__TS%s0201" % year], 100)

        self.assertEqual(data[2]["__debit__TS%s0401" % year], 300)
        self.assertEqual(data[2]["__debit__TS%s0301" % year], 300)
        self.assertEqual(data[2]["__debit__TS%s0201" % year], 300)

        # todo add __fb__ to time series and check the balance

    def test_productclientsalesmatrix(self):
        report = report_generators.ProductClientSalesMatrix(crosstab_ids=[self.client1.pk, self.client2.pk])
        data = report.get_report_data()
        self.assertEqual(data[0]["__total__CT%s" % self.client1.pk], 300)
        self.assertEqual(data[0]["__total__CT%s" % self.client2.pk], 600)
        self.assertEqual(data[0]["__total__CT----"], 900)

    def test_productclientsalesmatrix_no_remainder(self):
        report = report_generators.ProductClientSalesMatrix(
            crosstab_ids=[self.client1.pk, self.client2.pk],
            crosstab_compute_remainder=False,
        )
        data = report.get_report_data()
        self.assertEqual(data[0]["__total__CT%s" % self.client1.pk], 300)
        self.assertEqual(data[0]["__total__CT%s" % self.client2.pk], 600)

    def test_show_empty_records_is_deprecated(self):
        with self.assertWarns(DeprecationWarning):
            ClientTotalBalance(show_empty_records=False)

    def test_filters(self):
        report = ClientTotalBalance(kwargs_filters={"client": self.client1.pk})
        data = report.get_report_data()
        self.assertEqual(len(data), 1, data)

    def test_view_filter_to_field_set(self):
        report_generator = ReportGenerator(
            report_model=SimpleSales2,
            date_field="doc_date",
            group_by="client",
            columns=["slug", "name"],
            time_series_pattern="monthly",
            time_series_columns=["__total__", "__balance__"],
        )
        data = report_generator.get_report_data()

        self.client.force_login(self.user)
        response = self.client.get(
            reverse("report-to-field-set"),
            data={
                "client_id": [self.client2.name, self.client1.name],
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)

        response.json()
        self.assertTrue(len(data), 2)
        # self.assertEqual(view_report_data['data'], data)

    def test_filter_as_int_n_list(self):
        report = ClientTotalBalance(kwargs_filters={"client": self.client1.pk})
        data = report.get_report_data()
        self.assertEqual(len(data), 1, data)

        report = ClientTotalBalance(kwargs_filters={"client_id__in": [self.client1.pk]})
        data = report.get_report_data()
        self.assertEqual(len(data), 1, data)

    def test_timeseries_without_group(self):
        report = TimeSeriesWithOutGroupBy()
        data = report.get_report_data()
        self.assertEqual(data[0][f"__total__TS{year}0201"], 600)

    def test_many_to_many_group_by(self):
        field_registry.register(ComputationField.create(Count, "tax__name", "tax__count"))

        report_generator = ReportGenerator(
            report_model=ComplexSales,
            date_field="doc_date",
            group_by="tax__name",
            columns=["tax__name", "tax__count"],
        )
        data = report_generator.get_report_data()

        self.assertEqual(len(data), 4)  # 3 taxes + 1 empty
        self.assertEqual(data[0]["tax__name"], "State")
        self.assertEqual(data[0]["tax__count"], 3)
        self.assertEqual(data[1]["tax__name"], "Vat reduced")
        self.assertEqual(data[1]["tax__count"], 2)
        self.assertEqual(data[2]["tax__name"], "Vat full")
        self.assertEqual(data[2]["tax__count"], 1)


class TestView(BaseTestData, TestCase):
    def setUp(self):
        """Log in as a superuser: the default access function needs one when DEBUG is False."""
        self.client.force_login(self.user)

    def test_view(self):
        response = self.client.get(
            reverse("report1"),
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        view_report_data = response.json()["data"]
        report_generator = ReportGenerator(
            report_model=SimpleSales,
            date_field="doc_date",
            group_by="client",
            columns=["slug", "name"],
            time_series_pattern="monthly",
            time_series_columns=["__total__", "__balance__"],
        )
        self.assertTrue(view_report_data)
        self.assertEqual(columnar_to_rows(view_report_data), report_generator.get_report_data())

    def test_report_generator_defaults_to_view_queryset(self):
        view = views.MonthlyProductSalesFilteredQS()
        view.setup(RequestFactory().get("/", data={"start_date": f"{year}-01-01", "end_date": f"{year}-12-31"}))
        view.form = view.get_form()
        view.form.is_valid()
        data = view.get_report_generator().get_report_data()
        self.assertEqual([row["name"] for row in data], ["Client 1"])

    def test_qs_only(self):
        response = self.client.get(
            reverse("queryset-only"),
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        view_report_data = response.json()["data"]
        report_generator = ReportGenerator(
            report_model=SimpleSales,
            date_field="doc_date",
            group_by="client",
            columns=["slug", "name"],
            time_series_pattern="monthly",
            time_series_columns=["__total__", "__balance__"],
        )
        self.assertTrue(view_report_data)
        self.assertEqual(columnar_to_rows(view_report_data), report_generator.get_report_data())

    def test_view_filter(self):
        report_generator = ReportGenerator(
            report_model=SimpleSales,
            date_field="doc_date",
            group_by="client",
            columns=["slug", "name"],
            time_series_pattern="monthly",
            time_series_columns=["__total__", "__balance__"],
            kwargs_filters={"client_id__in": [self.client1.pk, self.client2.pk]},
        )
        data = report_generator.get_report_data()
        response = self.client.get(
            reverse("report1"),
            data={
                "client_id": [self.client2.pk, self.client1.pk],
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(len(data), 2)
        view_report_data = response.json()
        self.assertEqual(columnar_to_rows(view_report_data["data"]), data)

    def test_view_filter_to_field_set(self):
        report_generator = ReportGenerator(
            report_model=SimpleSales2,
            date_field="doc_date",
            group_by="client",
            columns=["slug", "name"],
            time_series_pattern="monthly",
            time_series_columns=["__total__", "__balance__"],
        )
        data = report_generator.get_report_data()
        response = self.client.get(
            reverse("report-to-field-set"),
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)

        self.assertTrue(len(data), 2)

        view_report_data = response.json()

        self.assertEqual(columnar_to_rows(view_report_data["data"]), data)

    def test_ajax(self):
        report_generator = ReportGenerator(
            report_model=SimpleSales,
            date_field="doc_date",
            group_by="client",
            columns=["slug", "name"],
            time_series_pattern="monthly",
            time_series_columns=["__total__", "__balance__"],
        )
        data = report_generator.get_report_data()
        response = self.client.get(reverse("report1"), HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(response.status_code, 200)
        view_report_data = response.json()
        self.assertEqual(columnar_to_rows(view_report_data["data"]), data)

    def test_crosstab_report_view(self):
        from .report_generators import ProductClientSalesMatrix

        data = ProductClientSalesMatrix(
            crosstab_compute_remainder=True,
            crosstab_ids=[self.client1.pk, self.client2.pk],
        ).get_report_data()

        response = self.client.get(reverse("product_crosstab_client"))
        self.assertEqual(response.status_code, 200)
        response = self.client.get(
            reverse("product_crosstab_client"),
            data={
                "client_id": [self.client1.pk, self.client2.pk],
                "crosstab_compute_remainder": True,
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        view_report_data = response.json()
        self.assertEqual(columnar_to_rows(view_report_data["data"]), data)

    def test_crosstab_report_view_clumns_on_fly(self):
        data = ProductClientSalesMatrix2(
            crosstab_compute_remainder=True,
            crosstab_ids=[self.client1.pk, self.client2.pk],
        ).get_report_data()

        response = self.client.get(
            reverse("crosstab-columns-on-fly"),
            data={
                "client_id": [self.client1.pk, self.client2.pk],
                "crosstab_compute_remainder": True,
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        view_report_data = response.json()
        self.assertEqual(columnar_to_rows(view_report_data["data"]), data, view_report_data)

    def test_crosstab_report_view_to_field_set(self):
        from .report_generators import ProductClientSalesMatrixToFieldSet

        data = ProductClientSalesMatrixToFieldSet(
            crosstab_compute_remainder=True,
            crosstab_ids=[self.client1.name, self.client2.name],
        ).get_report_data()

        response = self.client.get(reverse("product_crosstab_client_to_field_set"))
        self.assertEqual(response.status_code, 200)
        response = self.client.get(
            reverse("product_crosstab_client_to_field_set"),
            data={
                "client_id": [self.client1.name, self.client2.name],
                "crosstab_compute_remainder": True,
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        view_report_data = response.json()
        self.assertEqual(columnar_to_rows(view_report_data["data"]), data)

    def test_crosstab_report_view_clumns_on_fly_to_field_set(self):
        data = ProductClientSalesMatrixwSimpleSales2(
            crosstab_compute_remainder=True,
            crosstab_ids=[self.client1.name, self.client2.name],
        ).get_report_data()

        response = self.client.get(
            reverse("crosstab-columns-on-fly-to-field-set"),
            data={
                "client_id": [self.client1.name, self.client2.name],
                "crosstab_compute_remainder": True,
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        view_report_data = response.json()
        self.assertEqual(columnar_to_rows(view_report_data["data"]), data, view_report_data["data"])

    def test_chart_settings(self):
        response = self.client.get(
            reverse("product_crosstab_client"),
            data={
                "client_id": [self.client1.pk, self.client2.pk],
                "crosstab_compute_remainder": True,
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["chart_settings"][0]["id"] != "")
        self.assertTrue(data["chart_settings"][0]["title"], "awesome report title")

    def test_response_data_is_columnar(self):
        # The ajax response carries the data in a columnar shape:
        # one array of values per column instead of one object per row
        response = self.client.get(reverse("report1"), HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        data = payload["data"]
        self.assertIsInstance(data, dict)
        column_names = [col["name"] for col in payload["columns"]]
        self.assertEqual(list(data.keys()), column_names)
        row_count = len(data[column_names[0]])
        self.assertGreater(row_count, 0)
        for name in column_names:
            self.assertEqual(len(data[name]), row_count, name)

    def test_list_report_view_response_is_columnar(self):
        response = self.client.get(reverse("list-report"), HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        data = payload["data"]
        self.assertIsInstance(data, dict)
        column_names = [col["name"] for col in payload["columns"]]
        self.assertEqual(list(data.keys()), column_names)
        row_count = SimpleSales.objects.count()
        self.assertGreater(row_count, 0)
        for name in column_names:
            self.assertEqual(len(data[name]), row_count, name)

    def test_csv_export(self):
        ajax_response = self.client.get(reverse("report1"), HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        payload = ajax_response.json()
        rows = columnar_to_rows(payload["data"])
        column_names = [col["name"] for col in payload["columns"]]

        response = self.client.get(reverse("report1"), data={"_export": "csv"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/csv; charset=utf-8")
        content = b"".join(response.streaming_content).decode()
        lines = content.strip().splitlines()
        self.assertEqual(len(lines), len(rows) + 1)  # header row + one line per report row
        for col in payload["columns"]:
            self.assertIn(str(col["verbose_name"]), lines[0])
        for line, row in zip(lines[1:], rows):
            self.assertIn(str(row[column_names[0]]), line)

    def test_print_export(self):
        ajax_response = self.client.get(reverse("report1"), HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        rows = columnar_to_rows(ajax_response.json()["data"])

        response = self.client.get(reverse("report1"), data={"_export": "print"})
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        for row in rows:
            self.assertIn(str(row["name"]), content)

    def test_export_without_a_matching_method_renders_the_page(self):
        """An ``_export`` value with no callable ``export_<value>`` is ignored, ``export_actions`` included."""
        for export_option in ["unknown", "actions"]:
            with self.subTest(export_option=export_option):
                response = self.client.get(reverse("report1"), data={"_export": export_option})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response["Content-Type"], "text/html; charset=utf-8")

    def test_export_method_error_propagates(self):
        """An AttributeError raised inside a project's export method reaches the caller."""

        class BrokenPDFExport(views.MonthlyProductSales):
            export_actions = ["export_pdf"]

            def export_pdf(self, report_data):
                return report_data.missing_attribute

        request = RequestFactory().get("/", data={"_export": "pdf"})
        request.user = self.user
        with self.assertRaisesMessage(AttributeError, "missing_attribute"):
            BrokenPDFExport.as_view()(request)

    def test_date_window_in_response(self):
        response = self.client.get(
            reverse("report1"),
            data={"start_date": "2020-01-01", "end_date": "2020-12-31"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        date_window = response.json()["metadata"]["date_window"]
        self.assertEqual(date_window["start"], "2020-01-01")
        self.assertEqual(date_window["end"], "2020-12-31")
        self.assertEqual(date_window["label"], "From 2020-01-01 to 2020-12-31")

    def test_date_window_end_date_only(self):
        # open-ended (financial style) request: only an end date is provided
        response = self.client.get(
            reverse("product_crosstab_client"),
            data={"start_date": "", "end_date": "2020-12-31"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        date_window = response.json()["metadata"]["date_window"]
        self.assertIsNone(date_window["start"])
        self.assertEqual(date_window["label"], "As of 2020-12-31")

    def test_date_window_default_when_no_dates(self):
        # a bare widget load: no dates requested, the default window is applied and displayed
        response = self.client.get(
            reverse("report1"),
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        date_window = response.json()["metadata"]["date_window"]
        self.assertTrue(date_window["label"].startswith("From "))
        self.assertTrue(date_window["start"])
        self.assertTrue(date_window["end"])

    def test_widget_template_renders_date_window_placeholder(self):
        html = get_widget(report=views.MonthlyProductSales, report_url="/report1/")
        self.assertIn("data-report-date-window", html)

    @skip
    def test_error_on_missing_date_field(self):
        def test_function():
            class TotalClientSales(ReportView):
                report_model = SimpleSales

        self.assertRaises(TypeError, test_function)


class TestReportFieldRegistry(TestCase):
    def test_unregister(self):
        # unregister a field that we know exists
        field_registry.unregister("__balance__")
        self.assertNotIn("__balance__", field_registry.get_all_report_fields_names())
        # bring it back again as later tests using it would fail
        field_registry.register(BalanceReportField)

    def test_registering_new(self):
        def register():
            class ReportFieldWDuplicatedName(ComputationField):
                name = "__total_field__"
                calculation_field = "field"

            field_registry.register(ReportFieldWDuplicatedName)

        register()
        self.assertIn("__total_field__", field_registry.get_all_report_fields_names())

    def test_already_registered(self):
        def register():
            class ReportFieldWDuplicatedName(ComputationField):
                name = "__total__"

            field_registry.register(ReportFieldWDuplicatedName)

        with self.assertRaises(Exception):
            register()

    def test_unregister_a_non_existent(self):
        def register():
            field_registry.unregister("__a_weird_name__")

        with self.assertRaises(Exception):
            register()

    def test_get_non_existent_field(self):
        def register():
            return field_registry.get_field_by_name("__a_weird_name__")

        with self.assertRaises(Exception):
            register()

    def test_creating_a_report_field_on_the_fly(self):
        from django.db.models import Sum

        name = ComputationField.create(Sum, "value", "__sum_of_value__")
        self.assertNotIn(name, field_registry.get_all_report_fields_names())

    def test_creating_a_report_field_on_the_fly_wo_name(self):
        from django.db.models import Sum

        name = ComputationField.create(Sum, "value")
        self.assertNotIn(name, field_registry.get_all_report_fields_names())


class TestCustomFieldRegistryClass(TestCase):
    def test_generator_resolves_columns_from_its_field_registry_class(self):
        custom_registry = ReportFieldRegistry()
        custom_registry.register(ComputationField.create(Sum, "value", name="__custom_value__"))

        class CustomRegistryReport(ReportGenerator):
            field_registry_class = custom_registry
            report_model = SimpleSales
            date_field = "doc_date"
            group_by = "client"
            columns = ["name", "__custom_value__", "__time_series__", "__crosstab__"]
            time_series_pattern = "monthly"
            time_series_columns = ["__custom_value__"]
            crosstab_field = "product"
            crosstab_columns = ["__custom_value__"]

        self.assertNotIn("__custom_value__", field_registry.get_all_report_fields_names())
        report = CustomRegistryReport(crosstab_ids=[])
        names = [c["name"] for c in report.get_list_display_columns()]
        self.assertIn("__custom_value__", names)
        self.assertTrue(any(n.startswith("__custom_value__TS") for n in names), names)
        self.assertTrue(any(n.startswith("__custom_value__CT") for n in names), names)


class TestGroupByDate(TestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        UserJoined.objects.create(username="adam", date_joined=datetime.date(2020, 1, 2))
        UserJoined.objects.create(username="eve", date_joined=datetime.date(2020, 1, 3))
        UserJoined.objects.create(username="steve", date_joined=datetime.date(2020, 1, 5))
        UserJoined.objects.create(username="smiv", date_joined=datetime.date(2020, 1, 5))

    def test_joined_per_day(self):
        field_registry.register(ComputationField.create(Count, "id", "count__id"))
        report_generator = ReportGenerator(
            report_model=UserJoined,
            date_field="date_joined",
            group_by="date_joined",
            start_date=datetime.date(2020, 1, 1),
            end_date=datetime.date(2020, 1, 10),
            columns=["date_joined", "count__id"],
        )

        data = report_generator.get_report_data()
        self.assertEqual(len(data), 3)
        self.assertEqual(data[0]["count__id"], 1)
        self.assertEqual(data[1]["count__id"], 1)
        self.assertEqual(data[2]["count__id"], 2)


@override_settings(**FIXTURE_WINDOW)
class TestGroupByFlag(TestCase):
    databases = "__all__"

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()

        User.objects.create_superuser("super", None, "secret")

        user = User.objects.create(is_superuser=True, is_staff=True, **SUPER_LOGIN)
        limited_user = User.objects.create_user(
            is_superuser=False, is_staff=True, username="limited", password="password"
        )
        cls.user = user
        cls.limited_user = limited_user
        cls.client1 = Client.objects.create(name="Client 1")
        cls.client2 = Client.objects.create(name="Client 2")
        cls.client3 = Client.objects.create(name="Client 3")
        cls.clientIdle = Client.objects.create(name="Client Idle")

        cls.product1 = Product.objects.create(name="Product 1")
        cls.product2 = Product.objects.create(name="Product 2")
        cls.product3 = Product.objects.create(name="Product 3")

        SalesWithFlag.objects.create(
            doc_date=datetime.datetime(year, 1, 1),
            client=cls.client1,
            product=cls.product1,
            quantity=10,
            price=10,
            created_at=datetime.datetime(year, 1, 5),
        )
        SalesWithFlag.objects.create(
            doc_date=datetime.datetime(year, 2, 1),
            client=cls.client1,
            product=cls.product1,
            quantity=10,
            price=10,
            created_at=datetime.datetime(year, 2, 3),
        )

        SalesWithFlag.objects.create(
            doc_date=datetime.datetime(year, 3, 1),
            client=cls.client1,
            product=cls.product1,
            quantity=10,
            price=10,
            created_at=datetime.datetime(year, 3, 3),
        )

        # client 2
        SalesWithFlag.objects.create(
            doc_date=datetime.datetime(year, 1, 1),
            client=cls.client2,
            product=cls.product1,
            quantity=20,
            price=10,
        )
        SalesWithFlag.objects.create(
            doc_date=datetime.datetime(year, 2, 1),
            client=cls.client2,
            product=cls.product1,
            quantity=20,
            price=10,
        )

        SalesWithFlag.objects.create(
            doc_date=datetime.datetime(year, 3, 1),
            client=cls.client2,
            product=cls.product1,
            quantity=20,
            price=10,
        )

        # client 3
        SalesWithFlag.objects.create(
            doc_date=datetime.datetime(year, 1, 1),
            client=cls.client3,
            product=cls.product1,
            quantity=30,
            price=10,
        )
        SalesWithFlag.objects.create(
            doc_date=datetime.datetime(year, 2, 1),
            client=cls.client3,
            product=cls.product1,
            quantity=30,
            price=10,
        )

        SalesWithFlag.objects.create(
            doc_date=datetime.datetime(year, 3, 1),
            client=cls.client3,
            product=cls.product1,
            quantity=30,
            price=10,
        )
        SalesWithFlag.objects.create(
            doc_date=datetime.datetime(year, 3, 1),
            client=cls.client3,
            product=cls.product1,
            quantity=25,
            price=10,
            flag="sales-return",
        )

    def test_group_by_flag(self):
        report = GroupByCharField()
        data = report.get_report_data()
        self.assertEqual(data[0]["sum__quantity"], 180)
        self.assertEqual(data[1]["sum__quantity"], 25)

    def test_group_by_flag_time_series(self):
        report = GroupByCharFieldPlusTimeSeries()
        data = report.get_report_data()
        self.assertEqual(len(data), 2)
        self.assertEqual(data[1]["sum__quantity"], 25)
        self.assertEqual(data[1][f"sum__quantityTS{year}0401"], 25)


class TestDocTypeSides(TestCase):
    databases = "__all__"

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        client = Client.objects.create(name="Client 1")
        product = Product.objects.create(name="Product 1")
        for flag, value in (("sales", 100), ("returns", 30), ("other", 7)):
            SimpleSales.objects.create(
                doc_date=datetime.datetime(year, 1, 2),
                client=client,
                product=product,
                quantity=1,
                price=value,
                flag=flag,
            )

    def _row(self, plus, minus, columns=("__debit__", "__credit__", "__total__")):
        generator = ReportGenerator(
            report_model=SimpleSales,
            group_by="client",
            columns=["name", *columns],
            date_field="doc_date",
            start_date=datetime.datetime(year, 1, 1),
            end_date=datetime.datetime(year, 12, 31),
            doc_type_plus_list=[Q(flag__in=plus)] if plus else [],
            doc_type_minus_list=[Q(flag__in=minus)] if minus else [],
        )
        return generator.get_report_data()[0]

    def test_plus_and_minus_lists(self):
        row = self._row(["sales"], ["returns"], columns=("__debit__", "__credit__"))
        self.assertEqual((row["__debit__"], row["__credit__"]), (100, 30))

    def test_empty_minus_list_has_no_credit_side(self):
        row = self._row(["sales"], [])
        self.assertEqual((row["__debit__"], row["__credit__"], row["__total__"]), (100, 0, 100))

    def test_empty_plus_list_has_no_debit_side(self):
        row = self._row([], ["returns"])
        self.assertEqual((row["__debit__"], row["__credit__"], row["__total__"]), (0, 30, -30))

    def test_no_lists_leaves_debit_unfiltered(self):
        row = self._row([], [], columns=("__debit__", "__credit__"))
        self.assertEqual((row["__debit__"], row["__credit__"]), (137, 0))


@override_settings(**FIXTURE_WINDOW)
class TestDebitCreditResolve(TestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.client1 = Client.objects.create(name="Client 1")
        cls.product1 = Product.objects.create(name="Product 1")
        for flag, quantity in (("sales", 30), ("sales", 20), ("sales-return", 7)):
            SalesWithFlag.objects.create(
                doc_date=datetime.datetime(year, 1, 1),
                client=cls.client1,
                product=cls.product1,
                quantity=quantity,
                price=10,
                flag=flag,
            )

    def test_resolve_subtracts_credit_from_debit(self):
        net_field = ComputationField.create(Sum, "value", name="net_of_returns")
        net_field.plus_side_q = [Q(flag="sales")]
        net_field.minus_side_q = [Q(flag="sales-return")]
        report = ReportGenerator(
            report_model=SalesWithFlag,
            group_by="client",
            columns=["name", net_field],
        )
        data = report.get_report_data()
        self.assertEqual(data[0]["net_of_returns"], 430)

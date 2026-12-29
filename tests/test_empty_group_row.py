import datetime
import json
import shutil
import subprocess
import unittest

from django.contrib.auth.models import User
from django.contrib.staticfiles import finders
from django.core.exceptions import ValidationError
from django.db.models import Avg, Count, Sum
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.utils import translation
from django.utils.translation import gettext_lazy

from slick_reporting.dynamic_report import run_dynamic_report
from slick_reporting.fields import ComputationField
from slick_reporting.generator import ReportGenerator
from slick_reporting.helpers import compact_response
from slick_reporting.llm.executor import run_llm_report_config
from slick_reporting.views import ReportView

from .models import (
    Agent,
    Architect,
    Client,
    Contact,
    Initiative,
    Order,
    OrderLine,
    Product,
    SimpleSales,
)

ALLOWED = ["tests.OrderLine", "tests.Client", "tests.Product", "tests.Contact"]
QUANTITY = {"method": "Sum", "field": "quantity", "name": "quantity"}
Quantity = ComputationField.create(Sum, "quantity", name="quantity_sum", verbose_name="Quantity")
AverageQuantity = ComputationField.create(Avg, "quantity", name="quantity_avg", verbose_name="Average")
Records = ComputationField.create(Count, "id", name="records", verbose_name="Records")
UTC = datetime.timezone.utc


TEXT_EXPECTED = "Expected a text, on an 'aggregate' report."


def day(month, year=2024):
    """An aware datetime on the 2nd of a month."""
    return datetime.datetime(year, month, 2, tzinfo=UTC)


class EmptyGroupData(TestCase):
    """Order lines of 2024: two without a client, one of a client without a country."""

    @classmethod
    def setUpTestData(cls):
        """Each quantity is a distinct power of two: a line summed into the wrong row shows up."""
        cls.user = User.objects.create_superuser("super", "super@example.com", "pass")
        cls.contact = Contact.objects.create(address="Street A", agent=Agent.objects.create(name="Agent"))
        cls.client_a = Client.objects.create(name="Client A", country="US", sex="FEMALE", contact=cls.contact)
        cls.client_b = Client.objects.create(name="Client B", country="", sex="")
        cls.product_1 = Product.objects.create(name="Product 1")
        cls.product_2 = Product.objects.create(name="Product 2")
        cls.order = Order.objects.create(date_placed=day(1))
        for client, product, month, quantity in [
            (cls.client_a, cls.product_1, 1, 1),
            (cls.client_a, cls.product_2, 2, 2),
            (cls.client_b, cls.product_1, 1, 4),
            (None, cls.product_1, 1, 8),
            (None, cls.product_2, 3, 16),
        ]:
            cls.line(client, product, day(month), quantity)
        cls.documents_total = OrderLine.objects.aggregate(total=Sum("quantity"))["total"]

    @classmethod
    def line(cls, client, product, date_placed, quantity):
        """Add an order line."""
        OrderLine.objects.create(
            date_placed=date_placed, client=client, product=product, order=cls.order, quantity=quantity
        )

    def report(self, **options):
        """An order line report over 2024 that shows the row of the lines without a group value."""
        defaults = dict(
            report_model=OrderLine,
            date_field="date_placed",
            start_date=datetime.datetime(2024, 1, 1, tzinfo=UTC),
            end_date=datetime.datetime(2024, 12, 31, 23, 59, 59, tzinfo=UTC),
            group_by="client",
            columns=["name", Quantity],
            empty_group_row=True,
        )
        return ReportGenerator(**{**defaults, **options})

    def cells(self, *names, **options):
        """The cells `names` of each row of `report(**options)`."""
        return [tuple(row[name] for name in names) for row in self.report(**options).get_report_data()]


class DynamicReportEmptyGroupTest(EmptyGroupData):
    """A report from a spec shows the records without a group value in a last row."""

    def response(self, **spec):
        """Run a spec over the order lines as the superuser."""
        request = RequestFactory().post("/")
        request.user = self.user
        spec = {"report_model": "tests.OrderLine", "columns": [QUANTITY], **spec}
        return run_dynamic_report(spec, request, allowed_models=ALLOWED)

    def rows(self, *names, **spec):
        """The cells `names` of each row of the spec's response."""
        rows = ReportGenerator.columns_to_rows(self.response(**spec)["data"])
        return [tuple(row[name] for name in names) for row in rows]

    def test_group_by_optional_relation_totals_every_document(self):
        """The lines without a client come last, and the rows add up to the documents."""
        response = self.response(group_by="client")
        self.assertEqual(response["data"]["name"], ["Client A", "Client B", "Empty values"])
        self.assertEqual(response["data"]["quantity"], [3, 4, 24])
        self.assertEqual(compact_response(response)["totals"], {"quantity": str(self.documents_total)})
        self.assertEqual(response["metadata"]["empty_group_row"], 2)

    def test_group_by_text_adds_null_and_empty_text(self):
        """A client without a country and a line without a client share one row, aggregated as one group."""
        average = {"method": "Avg", "field": "quantity", "name": "average"}
        rows = self.rows(
            "client__country", "quantity", "average", group_by="client__country", columns=[QUANTITY, average]
        )
        self.assertEqual(rows, [("US", 3, 1.5), ("Empty values", 28, 28 / 3)])

    def test_own_text_and_translations(self):
        """A spec names the row; without a name it reads in the active language."""
        self.assertEqual(
            self.rows("name", group_by="client", empty_group_row="Without client")[-1], ("Without client",)
        )
        with translation.override("ar"):
            self.assertEqual(self.rows("name", group_by="client")[-1], ("قيم فارغة",))
        with translation.override("de"):
            self.assertEqual(self.rows("name", group_by="client")[-1], ("Leere Werte",))

    def test_text_is_checked(self):
        """The row's text is a text, and a list report takes none."""
        on_a_list = {"kind": "list", "columns": ["quantity"], "empty_group_row": "x"}
        for spec in (
            {"group_by": "client", "empty_group_row": 5},
            {"group_by": "client", "empty_group_row": False},
            on_a_list,
        ):
            with self.subTest(spec=spec), self.assertRaises(ValidationError) as caught:
                self.response(**spec)
            errors = caught.exception.error_dict["empty_group_row"]
            self.assertEqual([(error.code, error.message) for error in errors], [("invalid", TEXT_EXPECTED)])
        self.assertEqual(len(self.rows("quantity", kind="list", columns=["quantity"])), 5)
        self.assertEqual(self.rows("name", group_by="client", empty_group_row="")[-1], ("Empty values",))

    def test_row_only_with_such_records(self):
        """A filter naming clients, or a period without such lines, leaves the row out."""
        named = self.response(group_by="client", filters={"client_id__in": [self.client_a.pk, self.client_b.pk]})
        self.assertEqual(named["data"]["name"], ["Client A", "Client B"])
        self.assertIsNone(named["metadata"]["empty_group_row"])
        february = dict(date_field="date_placed", start_date="2024-02-01", end_date="2024-02-29")
        self.assertEqual(self.rows("name", group_by="client", **february), [("Client A",)])
        self.assertEqual(self.rows("client__country", group_by="client__country", **february), [("US",)])
        only = self.rows("name", "quantity", group_by="client", filters={"client__isnull": True})
        self.assertEqual(only, [("Empty values", 24)])

    def test_time_series_and_crosstab(self):
        """The row carries its own value in each period and under each crosstab column."""
        series = self.response(
            group_by="client",
            columns=[],
            date_field="date_placed",
            start_date="2024-01-01",
            end_date="2024-03-31",
            time_series_pattern="monthly",
            time_series_columns=[QUANTITY],
        )
        self.assertEqual(
            ReportGenerator.columns_to_rows(series["data"])[-1],
            {"name": "Empty values", "quantityTS20240201": 8, "quantityTS20240301": 0, "quantityTS20240401": 16},
        )
        crosstab = self.rows(
            "name",
            f"quantityCT{self.product_1.pk}",
            "quantityCT----",
            group_by="client",
            columns=[],
            crosstab_field="product",
            crosstab_ids=[self.product_1.pk],
            crosstab_columns=[QUANTITY],
            crosstab_compute_remainder=True,
        )
        self.assertEqual(crosstab, [("Client A", 1, 2), ("Client B", 4, 0), ("Empty values", 8, 16)])

    def test_assistant_report_shows_the_row(self):
        """A report the assistant plans runs through the same spec."""
        request = RequestFactory().post("/")
        request.user = self.user
        config = {"report_model": "tests.OrderLine", "group_by": "client", "columns": [QUANTITY]}
        response = run_llm_report_config(config, request, allowed_models=ALLOWED)
        self.assertEqual(response["data"], {"name": ["Client A", "Client B", "Empty values"], "quantity": [3, 4, 24]})


class ReadyMadeReportTest(EmptyGroupData):
    """A report class shows the row with `empty_group_row`, and is unchanged without it."""

    def test_off_by_default(self):
        """Without the option the rows, their order and their numbers are those of before."""
        self.assertEqual(self.cells("name", "quantity_sum", empty_group_row=None), [("Client A", 3), ("Client B", 4)])
        by_country = dict(group_by="client__country", columns=["client__country", Quantity], empty_group_row=None)
        self.assertEqual(self.cells("client__country", "quantity_sum", **by_country), [("US", 3), ("", 4), (None, 24)])
        both = dict(group_by=["client__country", "product"], columns=["client__country", "product__name", Quantity])
        self.assertEqual(
            self.cells("client__country", "product__name", "quantity_sum", empty_group_row=False, **both),
            [
                (None, "Product 1", 8),
                (None, "Product 2", 16),
                ("", "Product 1", 4),
                ("US", "Product 1", 1),
                ("US", "Product 2", 2),
            ],
        )
        response = self.report(empty_group_row=None).get_full_response()
        self.assertIsNone(response["metadata"]["empty_group_row"])

    def test_query_counts(self):
        """The row costs one query for a relation, none for a field or several fields."""
        by_country = dict(group_by="client__country", columns=["client__country", Quantity])
        both = dict(group_by=["client", "product"], columns=["client__name", Quantity])
        for options, off, on in (({}, 2, 3), (by_country, 2, 2), (both, 2, 2)):
            with self.subTest(options=options):
                with self.assertNumQueries(off):
                    self.report(empty_group_row=False, **options).get_report_data()
                with self.assertNumQueries(on):
                    self.report(**options).get_report_data()

    def test_relation(self):
        """The lines without a client stand in a last row named by the first database column."""
        self.assertEqual(
            self.cells("slug", "name", "quantity_sum", columns=["slug", "name", Quantity]),
            [("", "Client A", 3), ("", "Client B", 4), ("Empty values", "", 24)],
        )
        self.assertEqual(self.cells("quantity_sum", columns=[Quantity]), [(3,), (4,), (24,)])

    def test_relation_with_to_field(self):
        """A relation to another key than the primary one reads each row's value, the empty row included."""
        Initiative.objects.create(architect=Architect.objects.create(name="Lead"))
        Initiative.objects.create(architect=None)
        Initiative.objects.create(architect=None)
        options = dict(report_model=Initiative, date_field=None, group_by="architect", columns=["name", Records])
        self.assertEqual(self.cells("name", "records", **options), [("Lead", 1), ("Empty values", 2)])
        self.assertEqual(self.cells("name", "records", empty_group_row=False, **options), [("Lead", 1)])

    def test_relation_over_a_path(self):
        """A missing client and a client without a contact share the row."""
        options = dict(group_by="client__contact", columns=["address", Quantity])
        self.assertEqual(self.cells("address", "quantity_sum", **options), [("Street A", 3), ("Empty values", 28)])

    def test_text_number_date_and_choice_fields(self):
        """Null and the empty text share the row; zero and a date keep their own."""
        average = dict(group_by="client__country", columns=["client__country", Quantity, AverageQuantity])
        self.assertEqual(
            self.cells("client__country", "quantity_sum", "quantity_avg", **average),
            [("US", 3, 1.5), ("Empty values", 28, 28 / 3)],
        )
        by_sex = dict(group_by="client__sex", columns=["client__sex", Quantity])
        self.assertEqual(self.cells("client__sex", "quantity_sum", **by_sex), [("FEMALE", 3), ("Empty values", 28)])

        Contact.objects.create(address="Null box", agent=self.contact.agent, po_box=None)
        Contact.objects.create(address="Empty box", agent=self.contact.agent, po_box="")
        Contact.objects.create(address="Box", agent=self.contact.agent, po_box="PO 1")
        boxes = dict(report_model=Contact, date_field=None, group_by="po_box", columns=["po_box", Records])
        self.assertEqual(self.cells("po_box", "records", **boxes), [("PO 1", 1), ("Empty values", 3)])

        for object_id, created_at in ((None, None), (0, day(5)), (0, None), (7, day(5))):
            SimpleSales.objects.create(
                doc_date=day(1),
                client=self.client_a,
                product=self.product_1,
                quantity=1,
                object_id=object_id,
                created_at=created_at,
            )
        sales = dict(report_model=SimpleSales, date_field="doc_date")
        self.assertEqual(
            self.cells("object_id", "quantity_sum", group_by="object_id", columns=["object_id", Quantity], **sales),
            [(0, 2), (7, 1), ("Empty values", 1)],
        )
        self.assertEqual(
            self.cells("created_at", "quantity_sum", group_by="created_at", columns=["created_at", Quantity], **sales),
            [(day(5), 2), ("Empty values", 2)],
        )

    def test_several_group_fields(self):
        """A group field without a value reads the text in its first column and orders after the others."""
        columns = ["client__name", "client__country", "product__name", Quantity]
        self.assertEqual(
            self.cells(
                "client__name",
                "client__country",
                "product__name",
                "quantity_sum",
                group_by=["client", "product"],
                columns=columns,
            ),
            [
                ("Client A", "US", "Product 1", 1),
                ("Client A", "US", "Product 2", 2),
                ("Client B", "", "Product 1", 4),
                ("Empty values", "", "Product 1", 8),
                ("Empty values", "", "Product 2", 16),
            ],
        )
        self.line(self.client_a, self.product_1, day(4), 32)
        by_country = dict(
            group_by=["product", "client__country"], columns=["product__name", "client__country", Quantity]
        )
        self.assertEqual(
            self.cells("product__name", "client__country", "quantity_sum", **by_country),
            [
                ("Product 1", "US", 33),
                ("Product 1", "Empty values", 12),
                ("Product 2", "US", 2),
                ("Product 2", "Empty values", 16),
            ],
        )
        response = self.report(**by_country).get_full_response()
        self.assertIsNone(response["metadata"]["empty_group_row"])

    def test_time_series_and_balances(self):
        """Each period reads the row's movements, and its balance opens on the lines before the report."""
        self.line(None, self.product_1, day(12, 2023), 32)
        self.line(self.client_a, self.product_1, day(12, 2023), 64)
        options = dict(
            end_date=datetime.datetime(2024, 3, 31, 23, 59, 59, tzinfo=UTC),
            columns=["name", "__fb_quantity__", "__balance_quantity__"],
            time_series_pattern="monthly",
            time_series_columns=["__total_quantity__", "__balance_quantity__"],
        )
        rows = self.report(**options).get_report_data()
        self.assertEqual(
            rows[-1],
            {
                "name": "Empty values",
                "__fb_quantity__": 32,
                "__balance_quantity__": 56,
                "__total_quantity__TS20240201": 8,
                "__balance_quantity__TS20240201": 40,
                "__total_quantity__TS20240301": 0,
                "__balance_quantity__TS20240301": 40,
                "__total_quantity__TS20240401": 16,
                "__balance_quantity__TS20240401": 56,
            },
        )
        self.assertEqual([row["__balance_quantity__"] for row in rows], [67, 4, 56])

    def test_crosstab_with_remainder(self):
        """The row reads its own value under each crosstab column and the remainder."""
        options = dict(
            columns=["name"],
            crosstab_field="product",
            crosstab_ids=[self.product_1.pk],
            crosstab_columns=[Quantity],
            crosstab_compute_remainder=True,
        )
        names = ("name", f"quantity_sumCT{self.product_1.pk}", "quantity_sumCT----")
        self.assertEqual(
            self.cells(*names, **options), [("Client A", 1, 2), ("Client B", 4, 0), ("Empty values", 8, 16)]
        )

    def test_precomputed_crosstab(self):
        """A precomputed crosstab reads the row's stored values; a null and an empty text group add up."""
        options = dict(crosstab_field="product", crosstab_columns=["quantity"], crosstab_precomputed=True)
        product_1, product_2 = f"quantityCT{self.product_1.pk}", f"quantityCT{self.product_2.pk}"
        rows = self.cells("name", product_1, product_2, columns=["name"], **options)
        self.assertEqual(rows, [("Client A", 1, 2), ("Client B", 4, 0), ("Empty values", 8, 16)])
        by_country = dict(group_by="client__country", columns=["client__country"], **options)
        rows = self.cells("client__country", product_1, product_2, **by_country)
        self.assertEqual(rows, [("US", 1, 2), ("Empty values", 12, 16)])
        both = dict(group_by=["client__country", "order"], columns=["client__country"], **options)
        rows = self.cells("client__country", product_1, product_2, **both)
        self.assertEqual(rows, [("US", 1, 2), ("Empty values", 12, 16)])
        rows = self.cells("client__country", product_1, product_2, empty_group_row=False, **by_country)
        self.assertEqual(rows, [("US", 1, 2), ("", 4, 0), (None, 8, 16)])

    def test_precomputed_crosstab_adds_only_the_rows_without_a_group(self):
        """Two stored rows of one client and product keep the last one, as without the option."""
        options = dict(crosstab_field="product", crosstab_columns=["quantity"], crosstab_precomputed=True)
        self.line(self.client_a, self.product_1, day(4), 32)
        self.line(None, self.product_1, day(4), 64)
        names = ("name", f"quantityCT{self.product_1.pk}", f"quantityCT{self.product_2.pk}")
        rows = self.cells(*names, columns=["name"], **options)
        self.assertEqual(rows, [("Client A", 32, 2), ("Client B", 4, 0), ("Empty values", 72, 16)])
        rows = self.cells(*names, columns=["name"], empty_group_row=False, **options)
        self.assertEqual(rows, [("Client A", 32, 2), ("Client B", 4, 0)])


class EmptyGroupRowCellsTest(EmptyGroupData):
    """The cells of the row, its text and where it stands."""

    def test_attribute_columns_are_empty(self):
        """A column computed from the related record is not asked for a record that does not exist."""

        class ClientReport(ReportGenerator):
            def shout(self, obj, row):
                """The client's name in capitals."""
                return obj["name"].upper()

        report = ClientReport(
            report_model=OrderLine, group_by="client", columns=["shout", "name", Quantity], empty_group_row=True
        )
        rows = [(row["shout"], row["name"], row["quantity_sum"]) for row in report.get_report_data()]
        self.assertEqual(rows, [("CLIENT A", "Client A", 3), ("CLIENT B", "Client B", 4), ("", "Empty values", 24)])
        only_attribute = ClientReport(
            report_model=OrderLine, group_by="client", columns=["shout", Quantity], empty_group_row=True
        )
        self.assertEqual(only_attribute.get_report_data()[-1], {"shout": "Empty values", "quantity_sum": 24})

    def test_text_stands_in_the_group_column(self):
        """The group's own column reads the text, also after an attribute column; the class can set the option."""

        class CountryReport(ReportGenerator):
            report_model = OrderLine
            group_by = "client__country"
            columns = ["mark", "client__country", Quantity]
            empty_group_row = True

            def mark(self, obj, row):
                """A mark on every country."""
                return "*"

        rows = [(row["mark"], row["client__country"], row["quantity_sum"]) for row in CountryReport().get_report_data()]
        self.assertEqual(rows, [("*", "US", 3), ("", "Empty values", 28)])

    def test_own_text(self):
        """A report names the row, also with a lazy text read when the report runs."""
        self.assertEqual(self.cells("name", empty_group_row="Without client")[-1], ("Without client",))
        report = self.report(empty_group_row=gettext_lazy("Total"))
        with translation.override("de"):
            name = report.get_report_data()[-1]["name"]
        self.assertEqual((name, type(name)), ("Gesamt", str))
        with override_settings(SLICK_REPORTING_SETTINGS={"MESSAGES": {"empty_values": "Not set"}}):
            self.assertEqual(self.cells("name")[-1], ("Not set",))

    def test_limit_records_cuts_the_row_first(self):
        """The row is the last one, and `limit_records` counts it."""
        self.assertEqual(self.cells("name", limit_records=3), [("Client A",), ("Client B",), ("Empty values",)])
        self.assertEqual(self.cells("name", limit_records=2), [("Client A",), ("Client B",)])


class ClientQuantities(ReportView):
    report_model = OrderLine
    date_field = "date_placed"
    group_by = "client"
    columns = ["name", Quantity]
    empty_group_row = gettext_lazy("Without client")


class ClientQuantitiesByDefault(ClientQuantities):
    empty_group_row = False


class ClientQuantitiesFormatted(ClientQuantities):
    def format_row(self, row_obj):
        """Return a row of its own, with the name in capitals."""
        return {**row_obj, "name": row_obj["name"].upper()}


class EmptyGroupRowViewTest(EmptyGroupData):
    """A report view passes the option on and keeps the row last in its sorted and exported output."""

    def setUp(self):
        self.request = RequestFactory().get("/")
        self.request.user = self.user

    def run_view(self, view=ClientQuantities, **initkwargs):
        """Run the view over 2024."""
        params = {"start_date": "2024-01-01", "end_date": "2024-12-31"}
        return view.run(self.request, params, **initkwargs)

    def test_sorted_rows_keep_the_row_last(self):
        """Ordered either way, the rows with a client are sorted and the row follows them."""
        for order_by, names in (
            ("", ["Client A", "Client B", "Without client"]),
            ("-quantity_sum", ["Client B", "Client A", "Without client"]),
            ("quantity_sum", ["Client A", "Client B", "Without client"]),
            ("-name", ["Client B", "Client A", "Without client"]),
        ):
            with self.subTest(order_by=order_by):
                response = self.run_view(default_order_by=order_by)
                self.assertEqual(response["data"]["name"], names)
                self.assertEqual(response["metadata"]["empty_group_row"], 2)

    def test_a_formatted_row_stays_last(self):
        """The row a `format_row` returns is the one kept last."""
        response = self.run_view(ClientQuantitiesFormatted, default_order_by="-quantity_sum")
        self.assertEqual(response["data"]["name"], ["CLIENT B", "CLIENT A", "WITHOUT CLIENT"])
        self.assertEqual(response["metadata"]["empty_group_row"], 2)

    def test_view_without_the_option(self):
        """A view shows the row only when its class asks for it."""
        response = self.run_view(ClientQuantitiesByDefault, default_order_by="-quantity_sum")
        self.assertEqual(response["data"], {"name": ["Client B", "Client A"], "quantity_sum": [4, 3]})
        self.assertIsNone(response["metadata"]["empty_group_row"])
        self.assertIs(ReportView.empty_group_row, False)

    def test_csv_and_print_carry_the_row(self):
        """The exports read the response rows, the row included."""
        view = ClientQuantities()
        view.setup(self.request)
        report_data = self.run_view()
        csv_lines = b"".join(view.export_csv(report_data).streaming_content).decode().splitlines()
        self.assertEqual(csv_lines, ["Name,Quantity", "Client A,3", "Client B,4", "Without client,24"])
        printed = view.export_print(report_data).content.decode()
        self.assertIn("<td>Without client</td><td>24</td>", printed)
        self.assertEqual(compact_response(report_data)["totals"], {"quantity_sum": str(self.documents_total)})


NODE_ROW_LAST_SCRIPT = """
const [responseJson, ...scripts] = process.argv.slice(1);
global.window = global;
const tables = [];
const element = {text: () => element, appendTo: () => null, css: () => element};
element.DataTable = (options) => tables.push(options);
global.jQuery = global.$ = () => element;
$.extend = Object.assign;
$.fn = {dataTable: {render: {text: () => ({display: (cell) => cell})}}};
scripts.forEach((script) => require(script));
const table = (metadata) => {
    $.slick_reporting.datatable.initializeDataTable('table', {...JSON.parse(responseJson), metadata});
    const options = tables.pop();
    const flag = options.columns[2] || {render: () => null};
    return {
        columns: options.columns.map((column) => [column.data, column.visible, column.searchable]),
        flags: [0, 1, 2].map((row) => flag.render(null, 'sort', {}, {row})),
        orderFixed: options.orderFixed || null,
    };
};
console.log(JSON.stringify([table({empty_group_row: 2}), table({empty_group_row: 0}), table({empty_group_row: null})]));
"""


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class TestRowLastOrdering(SimpleTestCase):
    """The table keeps the `empty_group_row` row under the others, whichever column orders it."""

    def test_a_hidden_column_orders_the_row_last(self):
        """A hidden column flags the row of the response's metadata and orders before the reader's column."""
        response = {
            "report_slug": "sales",
            "columns": [{"name": "name", "visible": True}, {"name": "value", "visible": True, "type": "number"}],
            "data": {"name": ["Cairo", "Giza", "Empty values"], "value": [3, 4, 24]},
        }
        scripts = [
            finders.find(f"slick_reporting/{name}.js") for name in ("slick_reporting", "slick_reporting.datatable")
        ]
        output = subprocess.run(
            ["node", "-e", NODE_ROW_LAST_SCRIPT, json.dumps(response), *scripts],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        columns = [["name", True, None], ["value", True, None]]
        flagged = {"columns": [*columns, [None, False, False]], "orderFixed": {"pre": [[2, "asc"]]}}
        self.assertEqual(
            json.loads(output),
            [
                {**flagged, "flags": [0, 0, 1]},
                {**flagged, "flags": [1, 0, 0]},
                {"columns": columns, "flags": [None, None, None], "orderFixed": None},
            ],
        )

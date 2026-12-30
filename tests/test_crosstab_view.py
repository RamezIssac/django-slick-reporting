import csv
import datetime
import io
import json

from django.db.models import Q
from django.test import RequestFactory, TestCase

from slick_reporting.fields import TotalReportField
from slick_reporting.forms import report_form_factory
from slick_reporting.generator import ReportGenerator
from slick_reporting.views import ReportView

from .models import Agent, Contact, LazyClientSale, LazyContactClient, LazyContactSale, SimpleSales, VipClient, VipSale
from .tests import BaseTestData, year


class SalesPerSexCrosstab(ReportView):
    """A crosstab whose columns come from the class's ``crosstab_ids``."""

    report_model = SimpleSales
    date_field = "doc_date"
    group_by = "product"
    columns = ["name", "__crosstab__"]
    crosstab_field = "client__sex"
    crosstab_columns = [TotalReportField]
    crosstab_ids = ["FEMALE", "MALE"]
    crosstab_compute_remainder = True


class PrecomputedSalesPerSexCrosstab(SalesPerSexCrosstab):
    """The same crosstab, computed in one pass over the rows."""

    crosstab_columns = ["value"]
    crosstab_compute_remainder = False
    crosstab_precomputed = True


class CustomFiltersOverClassIds(SalesPerSexCrosstab):
    """Custom filters set the columns: the class's ``crosstab_ids`` have no effect."""

    crosstab_ids_custom_filters = [(Q(client__sex="MALE"), {}), (None, {"client__sex": "FEMALE"})]


class LazyClientCrosstab(ReportView):
    """A crosstab over a foreign key declared with the model's name as text."""

    report_model = LazyClientSale
    date_field = "doc_date"
    group_by = "client"
    columns = ["name", "__crosstab__"]
    crosstab_field = "client"
    crosstab_columns = [TotalReportField]
    crosstab_compute_remainder = True


class PrecomputedLazyClientCrosstab(LazyClientCrosstab):
    """The same crosstab, computed in one pass over the rows."""

    crosstab_columns = ["value"]
    crosstab_compute_remainder = False
    crosstab_precomputed = True


class LazyContactCrosstab(ReportView):
    """A crosstab ending on a relation whose key names its model as text, grouped by the relation it traverses."""

    report_model = LazyContactSale
    date_field = "doc_date"
    group_by = "client"
    columns = ["name", "__crosstab__"]
    crosstab_field = "client__contact"
    crosstab_columns = [TotalReportField]
    crosstab_compute_remainder = True


class CrosstabViewTestBase(BaseTestData, TestCase):
    def get(self, view_class, data=None, **headers):
        """Run ``view_class`` on a GET request as the superuser and return the response."""
        request = RequestFactory().get("/", data=data or {}, **headers)
        request.user = self.user
        response = view_class.as_view()(request)
        self.assertEqual(response.status_code, 200)
        return response

    def get_ajax_rows(self, view_class, data=None):
        """The rows of the AJAX response."""
        response = self.get(view_class, data, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        return ReportGenerator.columns_to_rows(json.loads(response.content)["data"])


class CrosstabViewTest(CrosstabViewTestBase):
    def get_ajax_columns(self, view_class, data=None):
        """The column names of the AJAX response's first row."""
        return list(self.get_ajax_rows(view_class, data)[0])

    def test_class_crosstab_ids_apply_without_a_selection(self):
        columns = self.get_ajax_columns(SalesPerSexCrosstab)
        self.assertEqual(columns, ["name", "__total__CTFEMALE", "__total__CTMALE", "__total__CT----"])

    def test_a_selection_in_the_form_wins_over_the_class_list(self):
        columns = self.get_ajax_columns(SalesPerSexCrosstab, {"sex": ["OTHER"]})
        self.assertEqual(columns, ["name", "__total__CTOTHER", "__total__CT----"])

    def test_the_remainder_holds_what_the_class_list_leaves_out(self):
        rows = self.get_ajax_rows(SalesPerSexCrosstab)
        expected = SalesPerSexCrosstab.report_generator_class(
            SimpleSales,
            date_field="doc_date",
            group_by="product",
            columns=["name", "__crosstab__"],
            crosstab_field="client__sex",
            crosstab_columns=[TotalReportField],
            crosstab_ids=["OTHER"],
            crosstab_compute_remainder=False,
        ).get_report_data()
        self.assertEqual([row["__total__CT----"] for row in rows], [row["__total__CTOTHER"] for row in expected])

    def test_precomputed_crosstab_keeps_the_class_list(self):
        columns = self.get_ajax_columns(PrecomputedSalesPerSexCrosstab)
        self.assertEqual(columns, ["name", "valueCTFEMALE", "valueCTMALE"])

    def test_precomputed_crosstab_lists_an_id_absent_from_the_data(self):
        class WithAbsentId(PrecomputedSalesPerSexCrosstab):
            crosstab_ids = ["FEMALE", "NOBODY"]

        self.assertEqual(self.get_ajax_columns(WithAbsentId), ["name", "valueCTFEMALE", "valueCTNOBODY"])

    def test_custom_filters_win_over_the_class_list(self):
        columns = self.get_ajax_columns(CustomFiltersOverClassIds)
        self.assertEqual(columns, ["name", "__total__CT0", "__total__CT1"])

    def test_custom_filters_win_over_a_selection(self):
        columns = self.get_ajax_columns(CustomFiltersOverClassIds, {"sex": ["OTHER"]})
        self.assertEqual(columns, ["name", "__total__CT0", "__total__CT1"])

    def test_the_hook_returns_a_list_without_a_class_list_or_selection(self):
        class ExtendsTheHook(SalesPerSexCrosstab):
            crosstab_ids = None

            def get_crosstab_ids(self):
                return [*super().get_crosstab_ids(), "MALE"]

        self.assertEqual(self.get_ajax_columns(ExtendsTheHook), ["name", "__total__CTMALE", "__total__CT----"])

    def test_csv_and_print_keep_the_class_list(self):
        expected = ["Sum of value client__sex FEMALE", "Sum of value client__sex MALE", "The remainder"]
        response = self.get(SalesPerSexCrosstab, {"_export": "csv"})
        content = b"".join(response.streaming_content).decode("utf-8-sig")
        self.assertEqual(next(csv.reader(io.StringIO(content)))[1:], expected)
        html = self.get(SalesPerSexCrosstab, {"_export": "print"}).content.decode()
        for header in expected:
            self.assertIn(header, html)


class LazyForeignKeyCrosstabTest(CrosstabViewTestBase):
    def setUp(self):
        LazyClientSale.objects.create(doc_date=datetime.datetime(year, 1, 2), client=self.client1, value=10)
        LazyClientSale.objects.create(doc_date=datetime.datetime(year, 1, 3), client=self.client2, value=5)

    def get_rows(self, view_class, data):
        """The rows of the AJAX response, keyed by client name."""
        return {row.pop("name"): row for row in self.get_ajax_rows(view_class, data)}

    def test_selection_and_remainder(self):
        rows = self.get_rows(LazyClientCrosstab, {"client_id": [self.client1.pk]})
        selected = f"__total__CT{self.client1.pk}"
        self.assertEqual(
            rows, {"Client 1": {selected: 10, "__total__CT----": 0}, "Client 2": {selected: 0, "__total__CT----": 5}}
        )

    def test_no_selection(self):
        rows = self.get_rows(LazyClientCrosstab, {})
        self.assertEqual(rows, {"Client 1": {"__total__CT----": 10}, "Client 2": {"__total__CT----": 5}})

    def test_precomputed(self):
        rows = self.get_rows(PrecomputedLazyClientCrosstab, {"client_id": [self.client1.pk]})
        self.assertEqual([row[f"valueCT{self.client1.pk}"] for row in rows.values()], [10, 0])

    def test_csv_and_print(self):
        for export in ("csv", "print"):
            with self.subTest(export=export):
                self.get(LazyClientCrosstab, {"client_id": [self.client1.pk], "_export": export})

    def test_selection_on_a_key_to_a_multi_table_child(self):
        vip = VipClient.objects.create(name="Vip", slug="vip", notes="")
        form = report_form_factory(VipSale, crosstab_model="client")(data={"client_id": [vip.pk]})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.get_crosstab_ids(), [vip.pk])


class LazyTraversingRelationCrosstabTest(CrosstabViewTestBase):
    def setUp(self):
        """Alice (contact 1) bought for 10, Bob (contact 2) for 5."""
        agent = Agent.objects.create(name="Agent")
        self.contacts = [Contact.objects.create(address=f"{n} Main St", agent=agent) for n in (1, 2)]
        for name, contact, value in (("Alice", self.contacts[0], 10), ("Bob", self.contacts[1], 5)):
            client = LazyContactClient.objects.create(name=name, contact=contact)
            LazyContactSale.objects.create(doc_date=datetime.datetime(year, 1, 2), client=client, value=value)

    def test_form_has_the_contact_selector(self):
        """The form has the contact selector, and the client filter only when grouped by client."""
        grouped = report_form_factory(LazyContactSale, crosstab_model="client__contact", group_by="client")()
        ungrouped = report_form_factory(LazyContactSale, crosstab_model="client__contact")()
        self.assertEqual([n for n in grouped.fields if n.endswith("_id")], ["client_id", "contact_id"])
        self.assertEqual([n for n in ungrouped.fields if n.endswith("_id")], ["contact_id"])

    def test_selection_and_remainder(self):
        """A selected contact gets its column, the other contact's sales go to the remainder."""
        rows = self.get_ajax_rows(LazyContactCrosstab, {"contact_id": [self.contacts[0].pk]})
        selected = f"__total__CT{self.contacts[0].pk}"
        self.assertEqual(
            {row.pop("name"): row for row in rows},
            {"Alice": {selected: 10, "__total__CT----": 0}, "Bob": {selected: 0, "__total__CT----": 5}},
        )

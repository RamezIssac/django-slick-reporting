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

from .models import LazyClientSale, SimpleSales, VipClient, VipSale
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


class CrosstabViewTest(BaseTestData, TestCase):
    def get(self, view_class, data=None, **headers):
        """Run ``view_class`` on a GET request as the superuser and return the response."""
        request = RequestFactory().get("/", data=data or {}, **headers)
        request.user = self.user
        response = view_class.as_view()(request)
        self.assertEqual(response.status_code, 200)
        return response

    def get_ajax_columns(self, view_class, data=None):
        """The column names of the AJAX response's data."""
        response = self.get(view_class, data, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        return list(json.loads(response.content)["data"])

    def test_class_crosstab_ids_apply_without_a_selection(self):
        columns = self.get_ajax_columns(SalesPerSexCrosstab)
        self.assertEqual(columns, ["name", "__total__CTFEMALE", "__total__CTMALE", "__total__CT----"])

    def test_a_selection_in_the_form_wins_over_the_class_list(self):
        columns = self.get_ajax_columns(SalesPerSexCrosstab, {"sex": ["OTHER"]})
        self.assertEqual(columns, ["name", "__total__CTOTHER", "__total__CT----"])

    def test_the_remainder_holds_what_the_class_list_leaves_out(self):
        response = self.get(SalesPerSexCrosstab, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        rows = ReportGenerator.columns_to_rows(json.loads(response.content)["data"])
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

        response = self.get(WithAbsentId, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        rows = ReportGenerator.columns_to_rows(json.loads(response.content)["data"])
        self.assertEqual([list(row) for row in rows], [["name", "valueCTFEMALE", "valueCTNOBODY"]])

    def test_custom_filters_win_over_the_class_list(self):
        columns = self.get_ajax_columns(CustomFiltersOverClassIds)
        self.assertEqual(columns, ["name", "__total__CT0", "__total__CT1"])

    def test_csv_and_print_keep_the_class_list(self):
        expected = ["Sum of value client__sex FEMALE", "Sum of value client__sex MALE", "The remainder"]
        response = self.get(SalesPerSexCrosstab, {"_export": "csv"})
        content = b"".join(response.streaming_content).decode("utf-8-sig")
        self.assertEqual(next(csv.reader(io.StringIO(content)))[1:], expected)
        html = self.get(SalesPerSexCrosstab, {"_export": "print"}).content.decode()
        for header in expected:
            self.assertIn(header, html)


class LazyForeignKeyCrosstabTest(BaseTestData, TestCase):
    def setUp(self):
        LazyClientSale.objects.create(doc_date=datetime.datetime(year, 1, 2), client=self.client1, value=10)
        LazyClientSale.objects.create(doc_date=datetime.datetime(year, 1, 3), client=self.client2, value=5)

    def get(self, view_class, data, **headers):
        """Run ``view_class`` on a GET request as the superuser and return the response."""
        request = RequestFactory().get("/", data=data, **headers)
        request.user = self.user
        response = view_class.as_view()(request)
        self.assertEqual(response.status_code, 200)
        return response

    def get_rows(self, view_class, data):
        """The rows of the AJAX response, keyed by client name."""
        response = self.get(view_class, data, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        rows = ReportGenerator.columns_to_rows(json.loads(response.content)["data"])
        return {row.pop("name"): row for row in rows}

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

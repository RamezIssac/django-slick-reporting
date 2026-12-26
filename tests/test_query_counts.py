import datetime
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from . import report_generators
from .tests import BaseTestData, year


class ReportQueryCountTest(BaseTestData, TestCase):
    """Pins the number of queries each report type runs: 1 for the group-by rows plus 1 grouped query per
    computation field per column (time-series period, crosstab id or remainder), including required fields.
    A time series reads the opening balance of its first period only and carries it to the next ones."""

    start_date = datetime.datetime(year, 1, 1)
    end_date = datetime.datetime(year, 3, 31, 23, 59, 59)

    def test_group_by(self):
        # 1 client rows + __balance__ 2 (itself, its required __fb__) + __total__ 1 (a plain Sum field here)
        with self.assertNumQueries(4):
            data = report_generators.ClientTotalBalance().get_report_data()
        self.assertEqual(len(data), 3)

    def test_time_series(self):
        # 1 client rows + 3 months x 4 (__debit__, __credit__, __total__, __balance__) + __fb__ of the first month
        with self.assertNumQueries(14):
            report = report_generators.ClientSalesMonthlySeries(start_date=self.start_date, end_date=self.end_date)
            data = report.get_report_data()
        self.assertEqual(len(data), 3)

    def test_crosstab(self):
        # 1 product rows + 3 columns (2 ids, remainder) x 1 (__total__)
        with self.assertNumQueries(4):
            report = report_generators.ProductClientSalesMatrix(
                crosstab_ids=[self.client1.pk, self.client2.pk], start_date=self.start_date, end_date=self.end_date
            )
            data = report.get_report_data()
        self.assertEqual(len(data), 1)

    def test_group_by_several_fields(self):
        # same as test_group_by: the rows stay 1 query, each field groups on both columns in its 1 query
        with self.assertNumQueries(4):
            data = report_generators.ClientProductTotalBalance().get_report_data()
        self.assertEqual(len(data), 3)

    def test_time_series_group_by_several_fields(self):
        # same as test_time_series: 1 client-product rows + 3 months x 4 + __fb__ of the first month
        with self.assertNumQueries(14):
            report = report_generators.ClientProductMonthlySeries(start_date=self.start_date, end_date=self.end_date)
            data = report.get_report_data()
        self.assertEqual(len(data), 3)

    def test_crosstab_group_by_several_fields(self):
        # same as test_crosstab: 1 product-country rows + 3 columns (2 ids, remainder) x 1 (__total__)
        with self.assertNumQueries(4):
            report = report_generators.ProductCountryClientSalesMatrix(
                crosstab_ids=[self.client1.pk, self.client2.pk], start_date=self.start_date, end_date=self.end_date
            )
            data = report.get_report_data()
        self.assertEqual(len(data), 1)

    # Patched here: resolving the real access function caches it (get_callable) and changes later view tests.
    @patch("slick_reporting.views.get_access_function", return_value=lambda view: True)
    def test_view_json(self, _):
        # 1 client rows + 3 months x 2 (__total__, __balance__) + __fb__ of the first month
        with self.assertNumQueries(8) as queries:
            response = self.client.get(
                reverse("report1"),
                data={"start_date": self.start_date.date(), "end_date": self.end_date.date()},
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()["data"]["name"]), 3)
        unfiltered = [q["sql"] for q in queries.captured_queries if "WHERE" not in q["sql"]]
        self.assertEqual(unfiltered, [])

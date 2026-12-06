import datetime
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.db.models import Sum
from django.test import TestCase
from django.urls import reverse

from slick_reporting.generator import ListViewReportGenerator, ReportGenerator

from .models import Agent, Client, Contact, Product, SimpleSales


def day(month, day_of_month=2):
    """An aware datetime in 2024."""
    return datetime.datetime(2024, month, day_of_month, tzinfo=datetime.timezone.utc)


class MultiGroupByTest(TestCase):
    """A list `group_by` gives one row per combination of values, each with its own computed values."""

    @classmethod
    def setUpTestData(cls):
        """Two products sold to three clients, one client without a contact, one combination never sold."""
        agent = Agent.objects.create(name="Agent")
        cls.client_a = Client.objects.create(
            name="Client A", country="US", contact=Contact.objects.create(address="Street A", agent=agent)
        )
        cls.client_b = Client.objects.create(
            name="Client B", country="US", contact=Contact.objects.create(address="Street B", agent=agent)
        )
        cls.client_c = Client.objects.create(name="Client C", country="EG")
        cls.product_1 = Product.objects.create(name="Product 1")
        cls.product_2 = Product.objects.create(name="Product 2")
        # Each quantity is a distinct power of two: a value summed into the wrong row shows up.
        for client, product, month, quantity in [
            (cls.client_a, cls.product_1, 1, 1),
            (cls.client_a, cls.product_1, 2, 2),
            (cls.client_a, cls.product_2, 1, 4),
            (cls.client_b, cls.product_1, 3, 8),
            (cls.client_b, cls.product_2, 2, 16),
            (cls.client_b, cls.product_2, 3, 32),
            (cls.client_c, cls.product_1, 1, 64),
        ]:
            SimpleSales.objects.create(doc_date=day(month), client=client, product=product, quantity=quantity, price=1)

    def report(self, **kwargs):
        """A sales report over January to March 2024."""
        options = dict(
            report_model=SimpleSales,
            date_field="doc_date",
            group_by=["client", "product"],
            columns=["client__name", "product__name", "__total__"],
            start_date=day(1, 1),
            end_date=day(4, 1),
        )
        options.update(kwargs)
        return ReportGenerator(**options)

    def test_one_row_per_sold_combination(self):
        """Rows are the combinations present in the data, ordered by the group fields."""
        data = self.report().get_report_data()
        self.assertEqual(
            [(row["client__name"], row["product__name"], row["__total__"]) for row in data],
            [
                ("Client A", "Product 1", 3),
                ("Client A", "Product 2", 4),
                ("Client B", "Product 1", 8),
                ("Client B", "Product 2", 48),
                ("Client C", "Product 1", 64),
            ],
        )
        self.assertEqual(sum(row["__total__"] for row in data), SimpleSales.objects.aggregate(t=Sum("value"))["t"])

    def test_required_field_resolves_per_combination(self):
        """`__balance__` and its required opening balance are looked up under the same combination."""
        data = self.report(
            columns=["client__name", "product__name", "__balance__"], start_date=day(2, 1)
        ).get_report_data()
        self.assertEqual(
            [(row["client__name"], row["product__name"], row["__balance__"]) for row in data],
            [("Client A", "Product 1", 3), ("Client B", "Product 1", 8), ("Client B", "Product 2", 48)],
        )

    def test_time_series(self):
        """Each period column holds the combination's value for that month."""
        data = self.report(time_series_pattern="monthly", time_series_columns=["__total__"]).get_report_data()
        months = ["__total__TS20240201", "__total__TS20240301", "__total__TS20240401"]
        self.assertEqual(
            {(row["client__name"], row["product__name"]): [row[m] for m in months] for row in data},
            {
                ("Client A", "Product 1"): [1, 2, 0],
                ("Client A", "Product 2"): [4, 0, 0],
                ("Client B", "Product 1"): [0, 0, 8],
                ("Client B", "Product 2"): [0, 16, 32],
                ("Client C", "Product 1"): [64, 0, 0],
            },
        )

    def test_crosstab(self):
        """Crosstab columns split each combination's value by client, the remainder takes the rest."""
        data = self.report(
            group_by=["client__country", "product"],
            columns=["client__country", "product__name"],
            crosstab_field="client",
            crosstab_ids=[self.client_a.pk],
            crosstab_columns=["__total__"],
        ).get_report_data()
        client_a = f"__total__CT{self.client_a.pk}"
        self.assertEqual(
            [(row["client__country"], row["product__name"], row[client_a], row["__total__CT----"]) for row in data],
            [("EG", "Product 1", 0, 64), ("US", "Product 1", 3, 8), ("US", "Product 2", 4, 48)],
        )

    def test_empty_group_value_keeps_its_row(self):
        """A combination whose group value is NULL is a row of its own, and no total is lost."""
        data = self.report(
            group_by=["client__contact", "product"], columns=["client__contact__address", "product__name", "__total__"]
        ).get_report_data()
        self.assertIn({"client__contact__address": None, "product__name": "Product 1", "__total__": 64}, data)
        self.assertEqual(sum(row["__total__"] for row in data), 127)

    def test_list_of_one_field(self):
        """A list of one field uses report model paths for its columns."""
        data = self.report(group_by=["client"], columns=["client__name", "__total__"]).get_report_data()
        self.assertEqual(
            [(row["client__name"], row["__total__"]) for row in data],
            [("Client A", 7), ("Client B", 56), ("Client C", 64)],
        )

    def test_invalid_declarations_raise(self):
        """Columns off the group fields, many-valued paths and unsupported combinations raise early."""
        cases = {
            "column off the group fields": dict(columns=["slug", "__total__"]),
            "many-valued path": dict(columns=["client__simplesales__value", "__total__"]),
            "unknown group field": dict(group_by=["client", "nothing"]),
            "custom querysets": dict(group_by_custom_querysets=[SimpleSales.objects.all()]),
        }
        for case, kwargs in cases.items():
            with self.subTest(case), self.assertRaises(ImproperlyConfigured):
                self.report(**kwargs)
        with self.assertRaises(ImproperlyConfigured):
            ListViewReportGenerator(report_model=SimpleSales, group_by=["client", "product"], columns=["client"])

    # Patched here: resolving the real access function caches it (get_callable) and changes later view tests.
    @patch("slick_reporting.views.get_access_function", return_value=lambda view: True)
    def test_view_json_is_columnar(self, _):
        """The JSON response keeps its columnar shape: one list per declared column, one value per combination."""
        response = self.client.get(
            reverse("client-product-sales"),
            data={"start_date": "2024-01-01", "end_date": "2024-04-01"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()["data"]
        self.assertEqual(list(data), ["client__name", "product__name", "__total__"])
        self.assertEqual(data["client__name"], ["Client A", "Client A", "Client B", "Client B", "Client C"])
        self.assertEqual(data["product__name"], ["Product 1", "Product 2", "Product 1", "Product 2", "Product 1"])
        self.assertEqual([float(v) for v in data["__total__"]], [3, 4, 8, 48, 64])

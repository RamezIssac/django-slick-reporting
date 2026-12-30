import json

import datetime
import pickle
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import Permission, User
from django.db.models import CASCADE, Count, Max, Min, OneToOneField, Sum
from django.core.exceptions import ImproperlyConfigured, PermissionDenied, ValidationError
from django.test import RequestFactory, TestCase, modify_settings, override_settings
from django.utils import translation
from django.utils.functional import lazy
from django.utils.translation import get_language

from slick_reporting.fields import ComputationField
from slick_reporting.dynamic_report import (
    DEFAULT_EXCLUDED_MODELS,
    DYNAMIC_REPORT_SPEC_SCHEMA,
    _group_label_column,
    describe_dynamic_report_models,
    run_dynamic_report,
)
from slick_reporting.generator import ReportGenerator
from slick_reporting.helpers import compact_response
from slick_reporting.registry import field_registry

from .models import Client, Contact, Product, SalesWithFlag, SimpleSales, Task, UserJoined
from .tests import BaseTestData, year

ALLOWED = ["tests.SimpleSales", "tests.Client", "tests.Product"]
VALUE_SUM = {"method": "Sum", "field": "value", "name": "value_sum", "verbose_name": "Sales"}


class DynamicReportTest(BaseTestData, TestCase):
    def setUp(self):
        self.request = RequestFactory().post("/mcp/")
        self.request.user = self.user

    def run_spec(self, spec, **kwargs):
        return run_dynamic_report(spec, self.request, allowed_models=kwargs.pop("allowed_models", ALLOWED), **kwargs)

    def assert_spec_error(self, spec, key, code, **kwargs):
        with self.assertRaises(ValidationError) as caught:
            self.run_spec(spec, **kwargs)
        self.assertIn(code, [error.code for error in caught.exception.error_dict[key]])

    def test_group_by_with_computation(self):
        spec = {"report_model": "tests.SimpleSales", "group_by": "client", "columns": ["name", VALUE_SUM]}
        response = self.run_spec(spec)
        rows = ReportGenerator.columns_to_rows(response["data"])
        self.assertEqual(
            {row["name"]: row["value_sum"] for row in rows}, {"Client 1": 300, "Client 2": 600, "Client 3": 900}
        )
        compact = compact_response(response)
        self.assertEqual(compact["totals"], {"value_sum": "1800"})
        self.assertEqual(compact["columns"][1], {"name": "value_sum", "label": "Sales", "type": "number"})
        json.dumps(compact)

    def test_group_by_rows_start_with_the_group_label(self):
        def names_and_rows(spec, **kwargs):
            compact = compact_response(self.run_spec(spec, **kwargs))
            return [column["name"] for column in compact["columns"]], compact["rows"]

        spec = {"report_model": "tests.SimpleSales", "group_by": "client", "columns": [VALUE_SUM]}
        self.assertEqual(
            names_and_rows(spec),
            (["name", "value_sum"], [["Client 1", "300"], ["Client 2", "600"], ["Client 3", "900"]]),
        )
        self.assertEqual(
            names_and_rows({**spec, "group_by": "client__name"}),
            (["client__name", "value_sum"], [["Client 1", "300"], ["Client 2", "600"], ["Client 3", "900"]]),
        )
        self.assertEqual(
            names_and_rows({**spec, "columns": ["country", VALUE_SUM]})[0], ["name", "country", "value_sum"]
        )
        sum_named_name = {**VALUE_SUM, "name": "name"}
        self.assertEqual(names_and_rows({**spec, "columns": [sum_named_name]})[0], ["name"])
        allowed = [*ALLOWED, "tests.Contact"]
        by_contact = {**spec, "group_by": "client__contact"}
        self.assertEqual(names_and_rows(by_contact, allowed_models=allowed)[0], ["value_sum"])
        self.assertIsNone(_group_label_column("contact", OneToOneField(Contact, on_delete=CASCADE)))
        count = {"method": "Count", "field": "id"}
        clients_by_contact = {"report_model": "tests.Client", "group_by": "contact", "columns": [count]}
        labels = [str(client.contact) for client in (self.client1, self.client2, self.client3)]
        response = self.run_spec(clients_by_contact, allowed_models=allowed)
        labels.append("Empty values")  # the client without a contact
        self.assertEqual(response["data"], {"group_label": labels, "count__id": [1, 1, 1, 1]})

    def test_totals_row_without_group_by_and_avg_is_not_summed(self):
        spec = {
            "report_model": "tests.SimpleSales",
            "columns": [VALUE_SUM, {"method": "Avg", "field": "value"}, {"method": "Count", "field": "id"}],
        }
        compact = compact_response(self.run_spec(spec))
        self.assertEqual(compact["rows"], [["1800", "200", "9"]])
        self.assertEqual(compact["totals"], {"value_sum": "1800", "count__id": "9"})

    def test_date_range_and_label_filter(self):
        spec = {
            "report_model": "tests.SimpleSales",
            "group_by": "client",
            "columns": ["name", VALUE_SUM],
            "date_field": "doc_date",
            "start_date": f"{year}-02-01",
            "end_date": f"{year}-02-28T23:59:59",
            "filters": {"client_id__in": ["Client 1", "Client 3"]},
        }
        compact = compact_response(self.run_spec(spec))
        self.assertEqual(compact["rows"], [["Client 1", "100"], ["Client 3", "300"]])
        self.assertEqual(compact["date_window"]["start"], f"{year}-02-01")

    def test_time_series(self):
        spec = {
            "report_model": "tests.SimpleSales",
            "group_by": "client",
            "columns": ["name"],
            "date_field": "doc_date",
            "start_date": f"{year}-01-01",
            "end_date": f"{year}-03-31",
            "time_series_pattern": "monthly",
            "time_series_columns": [VALUE_SUM],
        }
        compact = compact_response(self.run_spec(spec))
        self.assertEqual(len(compact["columns"]), 4)
        self.assertEqual(compact["rows"][0], ["Client 1", "100", "100", "100"])
        self.assertEqual(sorted(compact["totals"].values()), ["600", "600", "600"])

    def test_crosstab(self):
        spec = {
            "report_model": "tests.SimpleSales",
            "group_by": "product",
            "columns": ["name"],
            "crosstab_field": "client",
            "crosstab_ids": [self.client1.pk],
            "crosstab_compute_remainder": True,
            "crosstab_columns": ["__total__"],
        }
        compact = compact_response(self.run_spec(spec))
        self.assertEqual(
            [col["name"] for col in compact["columns"]], ["name", f"__total__CT{self.client1.pk}", "__total__CT----"]
        )
        self.assertEqual(compact["rows"], [["Product 1", "300", "1500"]])

    def test_series_and_crosstab_columns_take_a_name_declared_in_columns(self):
        columns = ["name", VALUE_SUM, {"method": "Count", "field": "id"}]
        series = {"date_field": "doc_date", "start_date": f"{year}-01-01", "end_date": f"{year}-01-31"}
        spec = {"report_model": "tests.SimpleSales", "group_by": "client", "columns": columns, **series}
        by_name = {**spec, "time_series_pattern": "monthly", "time_series_columns": ["value_sum", "count__id"]}
        by_object = {**by_name, "time_series_columns": columns[1:]}
        self.assertEqual(compact_response(self.run_spec(by_name)), compact_response(self.run_spec(by_object)))
        crosstab = {**spec, "crosstab_field": "product", "crosstab_columns": ["value_sum"]}
        self.assertEqual(
            compact_response(self.run_spec(crosstab)),
            compact_response(self.run_spec({**crosstab, "crosstab_columns": [VALUE_SUM]})),
        )
        with self.assertRaises(ValidationError) as caught:
            self.run_spec({**by_name, "time_series_columns": ["value"]})
        errors = caught.exception.error_dict["time_series_columns"]
        self.assertEqual(
            [(error.code, error.message) for error in errors],
            [("unknown_field", "'value' is not named in columns or registered.")],
        )

    def crosstab_spec(self, **extra):
        return {
            "report_model": "tests.SimpleSales",
            "group_by": "product",
            "columns": ["name"],
            "crosstab_field": "client",
            "crosstab_columns": [VALUE_SUM],
            **extra,
        }

    def crosstab_labels(self, spec, **kwargs):
        compact = compact_response(self.run_spec(spec, **kwargs))
        return [col["label"] for col in compact["columns"][1:]], compact["rows"]

    def test_crosstab_without_ids_pivots_on_the_ids_in_the_data(self):
        compact = compact_response(self.run_spec(self.crosstab_spec()))
        clients = (self.client1, self.client2, self.client3)
        self.assertEqual([col["name"] for col in compact["columns"][1:]], [f"value_sumCT{c.pk}" for c in clients])
        labels = [col["label"] for col in compact["columns"][1:]]
        self.assertEqual(labels, ["Sales Client 1", "Sales Client 2", "Sales Client 3"])
        self.assertEqual(compact["rows"], [["Product 1", "300", "600", "900"]])

    def test_crosstab_without_ids_follows_filters_dates_and_scope(self):
        SimpleSales.objects.create(
            doc_date=datetime.datetime(year - 1, 6, 1),
            client=self.clientIdle,
            product=self.product1,
            quantity=1,
            price=5,
        )
        labels = self.crosstab_labels(self.crosstab_spec())[0]
        self.assertEqual(labels, ["Sales Client 1", "Sales Client 2", "Sales Client 3", "Sales Client Idle"])
        dated = self.crosstab_spec(date_field="doc_date", start_date=f"{year}-01-01", end_date=f"{year}-12-31")
        self.assertEqual(self.crosstab_labels(dated), (labels[:3], [["Product 1", "300", "600", "900"]]))
        filtered = self.crosstab_spec(filters={"value__gte": 200})
        self.assertEqual(self.crosstab_labels(filtered), (labels[1:3], [["Product 1", "600", "900"]]))
        scoped = {Client: Client.objects.exclude(pk=self.client3.pk)}
        self.assertEqual(self.crosstab_labels(self.crosstab_spec(), base_querysets=scoped)[0], labels[:2] + labels[3:])
        contacts = self.crosstab_spec(crosstab_field="client__contact")
        with_contacts = self.crosstab_labels(contacts, allowed_models=ALLOWED + ["tests.Contact"])[0]
        self.assertEqual(len(with_contacts), 3)  # Client Idle has no contact

    def test_crosstab_labels_stay_ids_out_of_scope_and_on_plain_fields(self):
        scoped = {Client: Client.objects.exclude(pk=self.client3.pk)}
        spec = self.crosstab_spec(crosstab_ids=[str(self.client3.pk)], crosstab_compute_remainder=True)
        labels = self.crosstab_labels(spec, base_querysets=scoped)[0]
        self.assertEqual(labels, [f"Sales client {self.client3.pk}", "The remainder"])
        spec = self.crosstab_spec(crosstab_ids=[str(self.client1.pk)], crosstab_compute_remainder=True)
        self.assertEqual(self.crosstab_labels(spec)[0], ["Sales Client 1", "The remainder"])
        labels, rows = self.crosstab_labels(self.crosstab_spec(crosstab_field="client__sex"))
        self.assertEqual(labels, [f"Sales client__sex {sex}" for sex in ("FEMALE", "MALE", "OTHER")])
        self.assertEqual(rows, [["Product 1", "600", "300", "900"]])

    def test_crosstab_without_ids_caps_the_ids_found(self):
        with mock.patch("slick_reporting.dynamic_report.MAX_CROSSTAB_IDS", 3):
            self.assertEqual(len(self.crosstab_labels(self.crosstab_spec())[0]), 3)
        with mock.patch("slick_reporting.dynamic_report.MAX_CROSSTAB_IDS", 2):
            self.assert_spec_error(self.crosstab_spec(), "crosstab_ids", "too_many_ids")

    def test_crosstab_without_ids_counts_the_ids_found_in_the_column_cap(self):
        with mock.patch("slick_reporting.dynamic_report.MAX_COMPUTED_COLUMNS", 4):
            self.assertEqual(len(self.crosstab_labels(self.crosstab_spec())[0]), 3)
        with mock.patch("slick_reporting.dynamic_report.MAX_COMPUTED_COLUMNS", 3):
            self.assert_spec_error(self.crosstab_spec(), "spec", "too_large")

    def test_list(self):
        spec = {
            "report_model": "tests.SimpleSales",
            "kind": "list",
            "columns": ["doc_date", "client__name", "value"],
            "date_field": "doc_date",
            "start_date": f"{year}-02-01",
            "end_date": f"{year}-02-28",
            "filters": {"value__gte": 200},
        }
        compact = compact_response(self.run_spec(spec))
        self.assertEqual(sorted(row[1] for row in compact["rows"]), ["Client 2", "Client 3"])

    def test_list_columns_take_a_title(self):
        """A titled column shows its title under its path's name; a plain path and an empty title keep the field's."""
        spec = {"report_model": "tests.SimpleSales", "kind": "list", "filters": {"value__gte": 300}}
        paths = ["slug", "client__name", "product__name", "value"]
        titled = [
            "slug",
            {"field": "client__name", "verbose_name": "Buyer"},
            {"field": "product__name", "verbose_name": ""},
            {"field": "value"},
        ]
        plain = compact_response(self.run_spec({**spec, "columns": paths}))
        self.assertEqual([column["label"] for column in plain["columns"]], ["slug", "Name", "Name", "value"])
        compact = compact_response(self.run_spec({**spec, "columns": titled}))
        self.assertEqual([column["name"] for column in compact["columns"]], paths)
        self.assertEqual([column["label"] for column in compact["columns"]], ["slug", "Buyer", "Name", "value"])
        self.assertEqual(compact["rows"], plain["rows"])
        self.assertEqual(len(compact["rows"]), 3)

    def test_list_column_errors_name_the_column(self):
        """A malformed titled column is refused with what to pass; its path passes the checks of a plain one."""

        def messages(*columns, **kwargs):
            spec = {"report_model": "tests.SimpleSales", "kind": "list", "columns": list(columns)}
            with self.assertRaises(ValidationError) as caught:
                self.run_spec(spec, **kwargs)
            return caught.exception.message_dict["columns"]

        shape = "A 'list' report takes field paths, or {'field': <path>, 'verbose_name': <title>}"
        for column in (VALUE_SUM, {"verbose_name": "Buyer"}, 5):
            self.assertEqual(messages(column), [f"{shape}, got {column!r}."])
        self.assertEqual(
            messages({"field": "value", "verbose_name": 5}), ["The verbose_name of 'value' must be a text, got 5."]
        )
        self.assertEqual(messages({"field": ["value"]}), ["Expected a field path, got ['value']."])
        self.assertIn("Unknown field 'nope'", messages({"field": "client__nope"})[0])
        self.assertEqual(
            messages("value", {"field": "value", "verbose_name": "Amount"}),
            ["Column name 'value' is used more than once."],
        )
        titled = {"field": "client__name", "verbose_name": "Buyer"}
        self.assertEqual(
            messages(titled, allowed_models=["tests.SimpleSales"]),
            ["Model tests.Client is not available for reports."],
        )
        grouped = {"report_model": "tests.SimpleSales", "group_by": "client", "columns": [titled]}
        self.assert_spec_error(grouped, "columns", "invalid")

    def test_a_list_names_the_keys_it_does_not_take(self):
        """Each key of an aggregate report, and a list without columns, is refused on its own key."""
        spec = {"report_model": "tests.SimpleSales", "kind": "list", "columns": ["value"]}
        message = "A 'list' report takes columns, total_columns, dates and filters only."
        for key, value in (("group_by", "client"), ("time_series_pattern", "daily"), ("crosstab_field", "client")):
            with self.assertRaises(ValidationError) as caught:
                self.run_spec({**spec, key: value})
            self.assertEqual(caught.exception.message_dict, {key: [message]})
        with self.assertRaises(ValidationError) as caught:
            self.run_spec({**spec, "columns": []})
        self.assertEqual(caught.exception.message_dict, {"columns": ["At least one column is required."]})
        self.assertEqual(caught.exception.error_dict["columns"][0].code, "required")

    def test_a_list_reads_its_rows_once(self):
        """The rows, with their total, come from one query."""
        spec = {"report_model": "tests.SimpleSales", "kind": "list", "columns": ["value"], "total_columns": ["value"]}
        with self.assertNumQueries(1):
            self.run_spec(spec)

    def test_list_totals_cover_every_filtered_row(self):
        """The totals add all the rows the filters select, however many are shown; without the key there are none."""
        spec = {
            "report_model": "tests.SimpleSales",
            "kind": "list",
            "columns": ["slug", {"field": "value", "verbose_name": "Amount"}, "quantity"],
            "filters": {"client__name__in": ["Client 1", "Client 3"]},
        }
        self.assertEqual(compact_response(self.run_spec(spec))["totals"], {})
        full = self.run_spec({**spec, "total_columns": ["value"]})
        self.assertEqual([column["is_summable"] for column in full["columns"]], ["", True, ""])
        for max_rows, shown in ((None, 6), (2, 2), (0, 0)):
            compact = compact_response(full, max_rows=max_rows)
            self.assertEqual(len(compact["rows"]), shown)
            self.assertEqual(compact["row_count"], 6)
            self.assertEqual(compact["totals"], {"value": "1200.00"})
        nothing = {**spec, "total_columns": ["value"], "filters": {"value__gt": 10**6}}
        self.assertEqual(compact_response(self.run_spec(nothing))["totals"], {"value": "0"})

    def test_list_totals_add_an_empty_cell_as_zero_and_a_value_over_a_relation(self):
        """A client without sales has an empty value; the total is the sum of the rows shown."""
        spec = {
            "report_model": "tests.Client",
            "kind": "list",
            "columns": ["name", "simplesales__value"],
            "total_columns": ["simplesales__value"],
        }
        compact = compact_response(self.run_spec(spec))
        self.assertIn(["Client Idle", None], compact["rows"])
        self.assertEqual(compact["totals"], {"simplesales__value": "1800.00"})

    def test_list_total_errors_name_the_column(self):
        """A total needs a numeric column of the list; an aggregate report has its own totals."""
        spec = {"report_model": "tests.SimpleSales", "kind": "list", "columns": ["slug", "client", "value"]}

        def messages(total_columns, allowed_models=ALLOWED, **extra):
            with self.assertRaises(ValidationError) as caught:
                self.run_spec({**spec, "total_columns": total_columns, **extra}, allowed_models=allowed_models)
            return caught.exception.message_dict["total_columns"]

        self.assertEqual(messages("value"), ["Expected a list of column names."])
        self.assertEqual(messages(["price", 5]), ["'price' is not one of the columns.", "5 is not one of the columns."])
        self.assertEqual(
            messages(["slug", "client"]),
            [f"Sum needs a numeric field; '{path}' is not numeric." for path in ("slug", "client")],
        )
        self.assertEqual(messages([None], columns=[5]), ["None is not one of the columns."])
        tasks = {"report_model": "tests.Task", "columns": ["priority"], "allowed_models": ["tests.Task"]}
        self.assertEqual(messages(["priority"], **tasks), ["'priority' holds choices, which do not add up."])
        self.assertEqual(
            messages(["value_sum"], kind="aggregate", columns=[VALUE_SUM]),
            ["An 'aggregate' report totals its Sum and Count columns; total_columns is for a 'list' report."],
        )

    def test_schema_lists_the_computation_before_the_titled_column(self):
        """Readers of the schema take the methods from the first object ``columns`` accepts."""
        _path, computation, titled = DYNAMIC_REPORT_SPEC_SCHEMA["properties"]["columns"]["items"]["oneOf"]
        self.assertIn("method", computation["required"])
        self.assertEqual(titled["required"], ["field"])
        self.assertEqual(sorted(titled["properties"]), ["field", "verbose_name"])

    def test_disallowed_models_and_traversals(self):
        spec = {"report_model": "tests.SimpleSales", "columns": [VALUE_SUM]}
        self.assert_spec_error(spec, "report_model", "model_not_allowed", allowed_models=["tests.Client"])
        spec = {"report_model": "tests.SimpleSales", "group_by": "client", "columns": ["name", VALUE_SUM]}
        with self.assertRaises(ValidationError) as caught:
            self.run_spec(spec, allowed_models=["tests.SimpleSales"])
        self.assertEqual(list(caught.exception.error_dict), ["group_by"])
        self.assertEqual(caught.exception.error_dict["group_by"][0].code, "model_not_allowed")
        spec = {"report_model": "tests.SimpleSales", "columns": [VALUE_SUM], "filters": {"client__contact__agent": 1}}
        self.assert_spec_error(spec, "filters", "model_not_allowed")

    def test_invalid_specs(self):
        base = {"report_model": "tests.SimpleSales", "group_by": "client"}
        self.assert_spec_error({**base, "columns": ["nope"]}, "columns", "unknown_field")
        self.assert_spec_error({**base, "columns": [{"method": "Sum", "field": "slug"}]}, "columns", "invalid")
        self.assert_spec_error({**base, "q_raw": 1}, "q_raw", "unknown_key")
        self.assert_spec_error({**base, "filters": {"value__regex": "."}}, "filters", "unknown_lookup")
        self.assert_spec_error({**base, "start_date": "2024-01-01"}, "date_field", "required")
        self.assert_spec_error({**base, "date_field": "doc_date", "start_date": "soon"}, "start_date", "invalid")
        self.assert_spec_error({"report_model": "tests.Nope"}, "report_model", "invalid")
        self.assert_spec_error({**base, "kind": "list", "columns": ["value"]}, "group_by", "invalid")

    def test_unknown_model_names_the_closest_model_the_user_may_use(self):
        def message(report_model, **kwargs):
            with self.assertRaises(ValidationError) as caught:
                self.run_spec({"report_model": report_model}, **kwargs)
            return caught.exception.error_dict["report_model"][0].message

        self.assertEqual(
            message("sales.SimpleSales"), "Unknown model 'sales.SimpleSales'; did you mean 'tests.SimpleSales'?"
        )
        self.assertEqual(message("tests.Nope"), "Unknown model 'tests.Nope'; use 'app_label.ModelName'.")
        self.assertEqual(message("accounting.Prdct"), "Unknown model 'accounting.Prdct'; did you mean 'tests.Product'?")
        self.assertIn("did you mean 'tests.Contact'", message("sales.Contact", allowed_models=None))
        self.assertNotIn("tests.Contact'", message("sales.Contact", allowed_models=None, excluded_models=[Contact]))
        self.request.user = self.limited_user
        self.assertNotIn("tests.Contact'", message("sales.Contact", allowed_models=None))

    def test_series_and_crosstab_keys_need_their_driving_key(self):
        base = {"report_model": "tests.SimpleSales", "group_by": "client", "columns": ["name", VALUE_SUM]}
        self.assert_spec_error({**base, "time_series_columns": [VALUE_SUM]}, "time_series_pattern", "required")
        for key, value in (("crosstab_ids", [self.client1.pk]), ("crosstab_columns", [VALUE_SUM])):
            self.assert_spec_error({**base, key: value}, "crosstab_field", "required")
        self.assert_spec_error({**base, "crosstab_compute_remainder": True}, "crosstab_field", "required")
        placeholder_columns = {"time_series_pattern": "__time_series__", "crosstab_field": "__crosstab__"}
        for key, placeholder in placeholder_columns.items():
            self.assert_spec_error({**base, "columns": ["name", placeholder, VALUE_SUM]}, key, "required")
        list_spec = {"report_model": "tests.SimpleSales", "kind": "list", "columns": ["value"]}
        self.assert_spec_error({**list_spec, "crosstab_ids": [self.client1.pk]}, "crosstab_ids", "invalid")

    def test_time_series_period_cap(self):
        spec = {
            "report_model": "tests.SimpleSales",
            "date_field": "doc_date",
            "start_date": "2020-01-01",
            "end_date": "2024-12-31",
            "time_series_pattern": "daily",
            "time_series_columns": [VALUE_SUM],
        }
        self.assert_spec_error(spec, "time_series_pattern", "too_many_periods")
        spec["time_series_pattern"] = "annually"
        self.assertEqual(len(compact_response(self.run_spec(spec))["columns"]), 5)

    def daily_spec(self, first_year, *columns):
        """A daily split of the sales of a leap year, or of the years from ``first_year`` to it."""
        return {
            "report_model": "tests.SimpleSales",
            "date_field": "doc_date",
            "start_date": f"{first_year}-01-01",
            "end_date": "2024-12-31",
            "time_series_pattern": "daily",
            "time_series_columns": list(columns) or [VALUE_SUM],
        }

    def test_a_daily_split_holds_a_whole_leap_year(self):
        """One number over 366 days runs and adds up; a day more, or a second number, is refused."""
        SimpleSales.objects.create(
            doc_date=datetime.datetime(2024, 12, 31, 18),
            client=self.client1,
            product=self.product1,
            quantity=1,
            price=7,
        )
        compact = compact_response(self.run_spec(self.daily_spec(2024)))
        self.assertEqual(len(compact["columns"]), 366)
        self.assertEqual(compact["totals"]["value_sum_2024_12_31"], "7")
        in_2024 = SimpleSales.objects.filter(doc_date__year=2024).aggregate(total=Sum("value"))["total"]
        self.assertEqual(sum(map(Decimal, compact["totals"].values())), in_2024)
        day_more = {**self.daily_spec(2024), "start_date": "2023-12-31"}
        self.assert_spec_error(day_more, "time_series_pattern", "too_many_periods")
        count = {"method": "Count", "field": "id"}
        self.assert_spec_error(self.daily_spec(2024, VALUE_SUM, count), "spec", "too_large")

    def test_a_project_sets_its_own_period_limit(self):
        """The setting is read at each run, in both directions; the argument wins over it."""
        with override_settings(SLICK_REPORTING_SETTINGS={"MAX_TIME_SERIES_PERIODS": 400}):
            longer = {**self.daily_spec(2023), "start_date": "2023-12-01"}
            self.assertEqual(len(compact_response(self.run_spec(longer))["columns"]), 397)
        with override_settings(SLICK_REPORTING_SETTINGS={"MAX_TIME_SERIES_PERIODS": 30}):
            with self.assertRaises(ValidationError) as caught:
                self.run_spec(self.daily_spec(2024))
            self.assertEqual(
                caught.exception.message_dict["time_series_pattern"],
                ["More than 30 periods; use a longer pattern or a shorter date range."],
            )
            self.assertEqual(len(self.run_spec(self.daily_spec(2024), max_time_series_periods=366)["columns"]), 366)

    def test_view_permission_is_required_on_every_model(self):
        self.request.user = self.limited_user
        spec = {"report_model": "tests.SimpleSales", "group_by": "client", "columns": ["name", VALUE_SUM]}
        with self.assertRaises(PermissionDenied):
            self.run_spec(spec)
        self.limited_user.user_permissions.add(Permission.objects.get(codename="view_simplesales"))
        self.limited_user = type(self.limited_user).objects.get(pk=self.limited_user.pk)
        self.request.user = self.limited_user
        with self.assertRaises(PermissionDenied):
            self.run_spec(spec)
        self.limited_user.user_permissions.add(Permission.objects.get(codename="change_client"))
        self.request.user = type(self.limited_user).objects.get(pk=self.limited_user.pk)
        self.assertEqual(len(self.run_spec(spec)["data"]["name"]), 3)

    def test_request_with_a_user_is_required(self):
        spec = {"report_model": "tests.SimpleSales", "columns": [VALUE_SUM]}
        for request in (None, RequestFactory().get("/")):
            with self.assertRaises(PermissionDenied):
                run_dynamic_report(spec, request, ALLOWED)
            with self.assertRaises(PermissionDenied):
                describe_dynamic_report_models(request, ALLOWED)

    def test_default_allowed_models_are_the_ones_the_user_may_view(self):
        spec = {"report_model": "tests.SimpleSales", "columns": [VALUE_SUM]}
        self.limited_user.user_permissions.add(Permission.objects.get(codename="view_simplesales"))
        self.request.user = type(self.limited_user).objects.get(pk=self.limited_user.pk)
        catalog = describe_dynamic_report_models(self.request)
        self.assertEqual([entry["identifier"] for entry in catalog], ["tests.SimpleSales"])
        response = run_dynamic_report(spec, self.request)
        self.assertEqual(response["data"]["value_sum"], [SimpleSales.objects.aggregate(total=Sum("value"))["total"]])
        with self.assertRaises(PermissionDenied):
            run_dynamic_report({"report_model": "tests.Client"}, self.request)

    def test_auth_and_sessions_are_excluded_by_default(self):
        for spec in (
            {"report_model": "auth.User", "kind": "list", "columns": ["username", "password"]},
            {"report_model": "sessions.Session", "kind": "list", "columns": ["session_key"]},
        ):
            with self.assertRaises(ValidationError) as caught:
                run_dynamic_report(spec, self.request)
            self.assertEqual(caught.exception.error_dict["report_model"][0].code, "model_not_allowed")
        identifiers = {entry["identifier"] for entry in describe_dynamic_report_models(self.request)}
        self.assertIn("tests.SimpleSales", identifiers)
        self.assertFalse({"auth.User", "auth.Group", "auth.Permission", "sessions.Session"} & identifiers)

    def test_excluded_models_replace_the_default(self):
        spec = {"report_model": "tests.SimpleSales", "group_by": "product", "columns": ["name", VALUE_SUM]}
        with self.assertRaises(ValidationError) as caught:
            run_dynamic_report(spec, self.request, excluded_models=["tests.Product"])
        self.assertEqual(caught.exception.error_dict["group_by"][0].code, "model_not_allowed")
        users = {"report_model": "auth.User", "kind": "list", "columns": ["username"]}
        response = run_dynamic_report(users, self.request, excluded_models=[Product])
        self.assertEqual(len(response["data"]["username"]), User.objects.count())
        catalog = describe_dynamic_report_models(self.request, ALLOWED, excluded_models=["tests.Product"])
        self.assertEqual([entry["identifier"] for entry in catalog], ["tests.Client", "tests.SimpleSales"])
        self.assertNotIn("product", {field["name"] for field in catalog[1]["fields"]})

    def test_wrongly_typed_values_are_invalid_on_their_key(self):
        base = {"report_model": "tests.SimpleSales", "columns": [VALUE_SUM]}
        self.assert_spec_error({**base, "filters": {"doc_date__gte": 20260101}}, "filters", "invalid")
        self.assert_spec_error({**base, "filters": {"doc_date__range": [1, 2]}}, "filters", "invalid")
        self.assert_spec_error({**base, "date_field": "doc_date", "start_date": 2026}, "start_date", "invalid")
        self.assert_spec_error({"report_model": 5}, "report_model", "invalid")
        series = {**base, "date_field": "doc_date", "time_series_columns": [VALUE_SUM]}
        self.assert_spec_error({**series, "time_series_pattern": ["monthly"]}, "time_series_pattern", "invalid")
        self.assert_spec_error({**base, "columns": [{"method": ["Sum"], "field": "value"}]}, "columns", "invalid")
        self.assert_spec_error(
            {**base, "columns": [{"method": "Sum", "field": "value", "name": 5}]}, "columns", "invalid"
        )

    def test_column_names_must_be_unique(self):
        base = {"report_model": "tests.SimpleSales", "group_by": "client"}
        max_value = {"method": "Max", "field": "value", "name": "value_sum"}
        self.assert_spec_error({**base, "columns": ["name", VALUE_SUM, max_value]}, "columns", "invalid")
        name_sum = {**VALUE_SUM, "name": "name"}
        self.assert_spec_error({**base, "columns": ["name", name_sum]}, "columns", "invalid")
        series = {"date_field": "doc_date", "time_series_pattern": "monthly", "columns": ["name", VALUE_SUM]}
        spec = {**base, **series, "time_series_columns": [VALUE_SUM, max_value]}
        self.assert_spec_error(spec, "time_series_columns", "invalid")
        spec = {**base, "columns": ["name"], "crosstab_field": "product", "crosstab_columns": [VALUE_SUM, max_value]}
        self.assert_spec_error(spec, "crosstab_columns", "invalid")
        list_spec = {"report_model": "tests.SimpleSales", "kind": "list", "columns": ["value", "value"]}
        self.assert_spec_error(list_spec, "columns", "invalid")

    def test_base_queryset_of_the_report_model_scopes_rows_and_totals(self):
        scoped = {SimpleSales: SimpleSales.objects.filter(client=self.client1)}
        spec = {"report_model": "tests.SimpleSales", "group_by": "client", "columns": ["name", VALUE_SUM]}
        compact = compact_response(self.run_spec(spec, base_querysets=scoped))
        self.assertEqual(compact["rows"], [["Client 1", "300"]])
        self.assertEqual(compact["totals"], {"value_sum": "300"})
        list_spec = {"report_model": "tests.SimpleSales", "kind": "list", "columns": ["value"]}
        self.assertEqual(compact_response(self.run_spec(list_spec, base_querysets=scoped))["row_count"], 3)

    def test_base_queryset_of_a_traversed_relation_scopes_the_report(self):
        scoped = {"tests.Client": Client.objects.exclude(pk=self.client3.pk)}
        spec = {"report_model": "tests.SimpleSales", "group_by": "client", "columns": ["name", VALUE_SUM]}
        compact = compact_response(self.run_spec(spec, base_querysets=scoped))
        self.assertEqual(compact["rows"], [["Client 1", "300"], ["Client 2", "600"]])
        spec = {
            "report_model": "tests.SimpleSales",
            "columns": [VALUE_SUM],
            "filters": {"client__name__startswith": "C"},
        }
        self.assertEqual(compact_response(self.run_spec(spec))["totals"], {"value_sum": "1800"})
        self.assertEqual(compact_response(self.run_spec(spec, base_querysets=scoped))["totals"], {"value_sum": "900"})
        with self.assertRaises(ImproperlyConfigured):
            self.run_spec(spec, base_querysets={Client: SimpleSales.objects.all()})

    def test_partial_scope_sums_only_in_scope_rows(self):
        SimpleSales.objects.create(
            doc_date=datetime.datetime(year, 1, 3), client=self.client1, product=self.product2, quantity=5, price=10
        )
        scoped = {Product: Product.objects.filter(pk=self.product1.pk)}
        spec = {
            "report_model": "tests.SimpleSales",
            "group_by": "client",
            "columns": ["name", VALUE_SUM],
            "filters": {"product__name__startswith": "Product"},
        }
        compact = compact_response(self.run_spec(spec, base_querysets=scoped))
        # The fixture sales are all product1; the added product2 sale of 5 x 10 is out of scope.
        self.assertEqual(compact["rows"], [["Client 1", "300"], ["Client 2", "600"], ["Client 3", "900"]])
        self.assertEqual(compact["totals"], {"value_sum": "1800"})

    def test_reverse_path_into_a_scoped_model_is_rejected(self):
        scoped = {SimpleSales: SimpleSales.objects.filter(product=self.product1)}
        base = {"report_model": "tests.Client"}
        sales_sum = {"method": "Sum", "field": "simplesales__value", "name": "sales"}
        count = {"method": "Count", "field": "id", "name": "clients"}
        for spec, key in (
            ({**base, "columns": [sales_sum]}, "columns"),
            ({**base, "columns": [count], "filters": {"simplesales__product__name": "Product 2"}}, "filters"),
            ({**base, "columns": [count], "date_field": "simplesales__doc_date"}, "date_field"),
            ({**base, "group_by": "simplesales", "columns": [count]}, "group_by"),
        ):
            self.assert_spec_error(spec, key, "model_not_allowed", base_querysets=scoped)
        products = {Product: Product.objects.filter(pk=self.product1.pk)}
        spec = {**base, "columns": [count], "crosstab_field": "simplesales__product", "crosstab_columns": [count]}
        self.assert_spec_error(spec, "crosstab_field", "model_not_allowed", base_querysets=products)
        self.assertEqual(compact_response(self.run_spec({**base, "columns": [sales_sum]}))["totals"], {"sales": "1800"})

    def test_excluded_app_labels_must_exist(self):
        spec = {"report_model": "tests.SimpleSales", "columns": [VALUE_SUM]}
        for excluded in (["auht", "sessions"], None):
            with self.assertRaises(ImproperlyConfigured):
                run_dynamic_report(spec, self.request, excluded_models=excluded)
            with self.assertRaises(ImproperlyConfigured):
                describe_dynamic_report_models(self.request, excluded_models=excluded)

    @modify_settings(INSTALLED_APPS={"remove": ["django.contrib.sessions"]})
    def test_default_exclusion_skips_apps_that_are_not_installed(self):
        spec = {"report_model": "tests.SimpleSales", "columns": [VALUE_SUM]}
        self.assertEqual(compact_response(self.run_spec(spec))["totals"], {"value_sum": "1800"})
        identifiers = {entry["identifier"] for entry in describe_dynamic_report_models(self.request)}
        self.assertIn("tests.SimpleSales", identifiers)
        self.assertFalse({"auth.User", "auth.Group"} & identifiers)
        with self.assertRaises(ImproperlyConfigured):
            run_dynamic_report(spec, self.request, excluded_models=[*DEFAULT_EXCLUDED_MODELS, "payrol"])
        response = run_dynamic_report(spec, self.request, excluded_models=[*DEFAULT_EXCLUDED_MODELS, "tests.Product"])
        self.assertEqual(compact_response(response)["totals"], {"value_sum": "1800"})

    def test_rows_with_a_null_relation_stay_in_scope(self):
        no_contact = Client.objects.create(name="Client 4", sex="MALE")
        SimpleSales.objects.create(
            doc_date=datetime.datetime(year, 1, 3), client=no_contact, product=self.product1, quantity=5, price=10
        )
        scoped = {Contact: Contact.objects.exclude(pk=self.client3.contact_id)}
        spec = {"report_model": "tests.SimpleSales", "kind": "list", "columns": ["value", "client__contact__address"]}
        compact = compact_response(self.run_spec(spec, allowed_models=[*ALLOWED, Contact], base_querysets=scoped))
        self.assertEqual(sorted(row[0] for row in compact["rows"]), ["100.00"] * 3 + ["200.00"] * 3 + ["50.00"])

    def test_runs_leave_the_field_registry_unchanged(self):
        names = field_registry.get_all_report_fields_names()
        for _ in range(3):
            self.run_spec(
                {"report_model": "tests.SimpleSales", "columns": [VALUE_SUM, {"method": "Max", "field": "value"}]}
            )
        self.assertEqual(field_registry.get_all_report_fields_names(), names)

    def test_schema_and_catalog(self):
        self.assertEqual(DYNAMIC_REPORT_SPEC_SCHEMA["required"], ["report_model"])
        self.assertIn(
            {
                "type": "string",
                "description": "A computation name from columns, or a registered one, e.g. '__total__'.",
            },
            DYNAMIC_REPORT_SPEC_SCHEMA["properties"]["crosstab_columns"]["items"]["oneOf"],
        )
        json.dumps(DYNAMIC_REPORT_SPEC_SCHEMA)
        catalog = describe_dynamic_report_models(self.request, allowed_models=[SimpleSales, Client])
        self.assertEqual([entry["identifier"] for entry in catalog], ["tests.Client", "tests.SimpleSales"])
        sales_fields = {field["name"] for field in catalog[1]["fields"]}
        self.assertIn("client", sales_fields)
        self.assertNotIn("product", sales_fields)
        json.dumps(catalog)


class FlaggedSalesTotal(ComputationField):
    name = "__flagged_sales_total__"
    report_model = SalesWithFlag
    calculation_field = "value"
    calculation_method = Sum


class FlaggedSalesQuerysetTotal(ComputationField):
    """A registered total that reads its model from its own queryset."""

    name = "__flagged_sales_queryset_total__"
    queryset = SalesWithFlag.objects.all()
    calculation_field = "value"
    calculation_method = Sum


class SalesWithClientCount(ComputationField):
    """A registered count on the report model through the client relation."""

    name = "__sales_with_client_count__"
    calculation_field = "client__id"
    calculation_method = Count


class FlaggedClientCount(ComputationField):
    """A registered count on another model through its client relation."""

    name = "__flagged_client_count__"
    report_model = SalesWithFlag
    calculation_field = "client__id"
    calculation_method = Count


class MissingPathTotal(ComputationField):
    """A registered total on a field the report model does not have."""

    name = "__missing_path_total__"
    calculation_field = "missing"


class NeedsFlaggedTotal(ComputationField):
    """A registered total that requires a field reading another model."""

    name = "__needs_flagged_total__"
    requires = [FlaggedSalesTotal]


class DynamicReportEdgeCasesTest(BaseTestData, TestCase):
    def setUp(self):
        self.request = RequestFactory().get("/")
        self.request.user = self.user

    def run_spec(self, spec, allowed_models=ALLOWED):
        return run_dynamic_report(spec, self.request, allowed_models=allowed_models)

    def assert_spec_error(self, spec, key, code, allowed_models=ALLOWED):
        with self.assertRaises(ValidationError) as caught:
            self.run_spec(spec, allowed_models)
        self.assertIn(code, [error.code for error in caught.exception.error_dict[key]])

    def test_date_only_end_date_covers_the_whole_day(self):
        SimpleSales.objects.create(
            doc_date=datetime.datetime(year, 2, 28, 15, 0),
            client=self.client1,
            product=self.product1,
            quantity=1,
            price=7,
        )
        spec = {
            "report_model": "tests.SimpleSales",
            "columns": [VALUE_SUM],
            "date_field": "doc_date",
            "start_date": f"{year}-02-01",
            "end_date": f"{year}-02-28",
        }
        self.assertEqual(compact_response(self.run_spec(spec))["rows"], [["607"]])

    def test_filter_values_are_checked_against_the_field(self):
        base = {"report_model": "tests.SimpleSales", "columns": [VALUE_SUM]}
        self.assert_spec_error({**base, "filters": {"value__gte": "abc"}}, "filters", "invalid")
        self.assert_spec_error({**base, "filters": {"doc_date__gte": "soon"}}, "filters", "invalid")
        self.assert_spec_error({**base, "filters": {"doc_date__year": "2026"}}, "filters", "invalid")
        self.assert_spec_error({**base, "filters": {"client_id": "No such client"}}, "filters", "invalid")

    def test_empty_result(self):
        spec = {
            "report_model": "tests.SimpleSales",
            "group_by": "client",
            "columns": ["name", VALUE_SUM],
            "filters": {"value__gt": 100000},
        }
        compact = compact_response(self.run_spec(spec))
        self.assertEqual((compact["rows"], compact["row_count"], compact["totals"]), ([], 0, {"value_sum": "0"}))

    def test_registered_field_reading_another_model_is_checked(self):
        field_registry.register(FlaggedSalesTotal)
        self.addCleanup(field_registry.unregister, FlaggedSalesTotal)
        spec = {"report_model": "tests.SimpleSales", "columns": ["__flagged_sales_total__"]}
        self.assert_spec_error(spec, "columns", "model_not_allowed")
        self.assertTrue(self.run_spec(spec, allowed_models=ALLOWED + ["tests.SalesWithFlag"])["data"])

    def test_registered_field_reading_a_scoped_or_own_queryset_model_is_checked(self):
        """A registered field reading a model with a base queryset, or a model of its own queryset, is refused."""
        for field in (FlaggedSalesTotal, FlaggedSalesQuerysetTotal):
            field_registry.register(field)
            self.addCleanup(field_registry.unregister, field)
        spec = {"report_model": "tests.SimpleSales", "columns": ["__flagged_sales_total__"]}
        with self.assertRaises(ValidationError) as caught:
            run_dynamic_report(
                spec,
                self.request,
                allowed_models=[*ALLOWED, "tests.SalesWithFlag"],
                base_querysets={"tests.SalesWithFlag": SalesWithFlag.objects.all()},
            )
        [error] = caught.exception.error_dict["columns"]
        message = "'__flagged_sales_total__' reads tests.SalesWithFlag, which has a base queryset."
        self.assertEqual((error.code, error.message), ("model_not_allowed", message))
        own_queryset = {"report_model": "tests.SimpleSales", "columns": ["__flagged_sales_queryset_total__"]}
        self.assert_spec_error(own_queryset, "columns", "model_not_allowed")

    def test_registered_field_path_on_the_report_model_follows_the_scope(self):
        """The relation a registered field's path crosses on the report model is scoped like a spec path."""
        field_registry.register(SalesWithClientCount)
        self.addCleanup(field_registry.unregister, SalesWithClientCount)
        spec = {"report_model": "tests.SimpleSales", "columns": ["__sales_with_client_count__"]}
        scoped = {Client: Client.objects.exclude(pk=self.client3.pk)}
        response = run_dynamic_report(spec, self.request, allowed_models=ALLOWED, base_querysets=scoped)
        self.assertEqual(compact_response(response)["rows"], [["6"]])

    def test_registered_field_paths_and_requirements_are_checked(self):
        """A registered field's own path, a path on another model into a scoped one, and its requires are checked."""
        for field in (FlaggedSalesTotal, FlaggedClientCount, MissingPathTotal, NeedsFlaggedTotal):
            field_registry.register(field)
            self.addCleanup(field_registry.unregister, field)
        spec = {"report_model": "tests.SimpleSales", "columns": ["__missing_path_total__"]}
        self.assert_spec_error(spec, "columns", "unknown_field")
        self.assert_spec_error({**spec, "columns": ["__needs_flagged_total__"]}, "columns", "model_not_allowed")
        with self.assertRaises(ValidationError) as caught:
            run_dynamic_report(
                {**spec, "columns": ["__flagged_client_count__"]},
                self.request,
                allowed_models=[*ALLOWED, "tests.SalesWithFlag"],
                base_querysets={Client: Client.objects.exclude(pk=self.client3.pk)},
            )
        self.assertEqual([error.code for error in caught.exception.error_dict["columns"]], ["model_not_allowed"])

    def test_computed_column_cap(self):
        spec = {
            "report_model": "tests.SimpleSales",
            "date_field": "doc_date",
            "start_date": f"{year}-01-01",
            "end_date": f"{year}-12-31",
            "time_series_pattern": "monthly",
            "time_series_columns": [VALUE_SUM],
            "crosstab_field": "client",
            "crosstab_ids": list(range(1, 51)),
            "crosstab_columns": [VALUE_SUM],
        }
        self.assert_spec_error(spec, "spec", "too_large")


LOOKUPS = (
    "contains, day, endswith, exact, gt, gte, icontains, iendswith, iexact, in, isnull, istartswith, lt, lte, "
    "month, range, startswith, year"
)


class DynamicReportNamedErrorsTest(BaseTestData, TestCase):
    """Specs that surfaced a raw exception text: each now runs or names what to change."""

    def setUp(self):
        self.request = RequestFactory().post("/mcp/")
        self.request.user = self.user

    def run_spec(self, spec, allowed_models=(*ALLOWED, "tests.UserJoined")):
        """Run ``spec`` on the sales, client, product and joined-user models."""
        return run_dynamic_report(spec, self.request, allowed_models=allowed_models)

    def errors(self, spec):
        """The errors ``spec`` raises, as ``{key: [(code, message), ...]}``."""
        with self.assertRaises(ValidationError) as caught:
            self.run_spec(spec)
        return {
            key: [(error.code, error.messages[0]) for error in errors]
            for key, errors in caught.exception.error_dict.items()
        }

    def filter_errors(self, filters):
        """The errors of a sales total filtered by ``filters``."""
        return self.errors({"report_model": "tests.SimpleSales", "columns": [VALUE_SUM], "filters": filters})

    def test_min_and_max_of_a_date_field_return_the_dates(self):
        """A grouped and a total Min and Max of a datetime and of a date field."""
        first, last = {"method": "Min", "field": "doc_date"}, {"method": "Max", "field": "doc_date", "name": "last"}
        spec = {"report_model": "tests.SimpleSales", "group_by": "client", "columns": [first, last]}
        response = self.run_spec(spec)
        sales = SimpleSales.objects.filter(client=self.client1)
        self.assertEqual(response["data"]["min__doc_date"][0], sales.aggregate(day=Min("doc_date"))["day"])
        self.assertEqual(response["data"]["last"][0], sales.aggregate(day=Max("doc_date"))["day"])
        compact = compact_response(response)
        self.assertEqual([column["type"] for column in compact["columns"]], ["text", "datetime", "datetime"])
        self.assertEqual(compact["rows"][0][2], sales.aggregate(day=Max("doc_date"))["day"].isoformat())
        self.assertEqual(compact["totals"], {})
        total = compact_response(self.run_spec({"report_model": "tests.SimpleSales", "columns": [last]}))
        self.assertEqual(total["rows"], [[SimpleSales.objects.aggregate(day=Max("doc_date"))["day"].isoformat()]])
        UserJoined.objects.create(username="adam", date_joined=datetime.date(year, 1, 5))
        UserJoined.objects.create(username="eve", date_joined=datetime.date(year, 3, 9))
        joined = {"method": "Min", "field": "date_joined"}
        compact = compact_response(self.run_spec({"report_model": "tests.UserJoined", "columns": [joined]}))
        self.assertEqual(compact["columns"][0]["type"], "date")
        self.assertEqual(compact["rows"], [[f"{year}-01-05"]])

    def test_min_and_max_of_a_date_field_leave_cells_without_rows_empty(self):
        """Time series and crosstab cells: the date where the cell has rows, None elsewhere."""
        SimpleSales.objects.create(
            doc_date=datetime.datetime(year, 1, 9), client=self.clientIdle, product=self.product2, quantity=1, price=5
        )
        last = {"method": "Max", "field": "doc_date", "name": "last"}
        spec = {
            "report_model": "tests.SimpleSales",
            "group_by": "client",
            "date_field": "doc_date",
            "start_date": f"{year}-01-01",
            "end_date": f"{year}-02-28",
            "time_series_pattern": "monthly",
            "time_series_columns": [last],
        }
        compact = compact_response(self.run_spec(spec))
        self.assertEqual([column["type"] for column in compact["columns"]], ["text", "datetime", "datetime"])
        idle = next(row for row in compact["rows"] if row[0] == "Client Idle")
        self.assertEqual((idle[1][:10], idle[2]), (f"{year}-01-09", None))
        self.assertEqual(compact["totals"], {})
        crosstab = {
            "report_model": "tests.SimpleSales",
            "group_by": "product",
            "crosstab_field": "client",
            "crosstab_ids": [self.client1.pk, self.clientIdle.pk],
            "crosstab_columns": [last],
        }
        compact = compact_response(self.run_spec(crosstab))
        self.assertEqual(
            [[row[0], row[1] and row[1][:10], row[2] and row[2][:10]] for row in compact["rows"]],
            [["Product 1", f"{year}-03-02", None], ["Product 2", None, f"{year}-01-09"]],
        )

    def test_min_and_max_of_a_text_field_return_the_text(self):
        """Min and Max of a text field, on the report model and through a relation."""
        columns = [{"method": "Min", "field": "client__name"}, {"method": "Max", "field": "flag"}]
        compact = compact_response(self.run_spec({"report_model": "tests.SimpleSales", "columns": columns}))
        self.assertEqual([column["type"] for column in compact["columns"]], ["text", "text"])
        self.assertEqual(compact["rows"], [["Client 1", "sales"]])

    def test_min_and_max_name_the_field_types_they_take(self):
        """Min and Max of a relation are refused by name; of a number they stay a number."""
        base = {"report_model": "tests.SimpleSales", "group_by": "client"}
        self.assertEqual(
            self.errors({**base, "columns": [{"method": "Max", "field": "client"}]}),
            {"columns": [("invalid", "Max needs a number, date or text field; 'client' is a ForeignKey.")]},
        )
        self.assertEqual(
            self.errors({**base, "columns": [{"method": "Sum", "field": "flag"}]}),
            {"columns": [("invalid", "Sum needs a numeric field; 'flag' is not numeric.")]},
        )
        columns = [{"method": "Max", "field": "value"}, {"method": "Count", "field": "flag"}]
        compact = compact_response(self.run_spec({**base, "columns": columns}))
        self.assertEqual([column["type"] for column in compact["columns"]], ["text", "number", "number"])
        self.assertEqual(compact["rows"][0], ["Client 1", "100", "3"])
        self.assertEqual(compact["totals"], {"count__flag": "9"})
        self.assertEqual(
            DYNAMIC_REPORT_SPEC_SCHEMA["properties"]["columns"]["items"]["oneOf"][1]["properties"]["method"],
            {
                "enum": ["Avg", "Count", "Max", "Min", "Sum"],
                "description": "Sum and Avg take a numeric field; Min and Max a numeric, date or text field.",
            },
        )

    def test_unknown_lookup_is_named_with_the_allowed_lookups(self):
        """A lookup outside the allowed list reads as a lookup, not as a relation or a field."""
        for name, lookup in (
            ("client__name__like", "like"),
            ("value__regex", "regex"),
            ("doc_date__date", "date"),
            ("doc_date__year__gte", "year__gte"),
        ):
            message = f"Unknown lookup '{lookup}' in '{name}'; use one of {LOOKUPS}."
            self.assertEqual(self.filter_errors({name: 1}), {"filters": [("unknown_lookup", message)]})
        self.assertEqual(
            self.filter_errors({"client__nam": "x"}),
            {"filters": [("unknown_field", "Unknown field 'nam' on tests.Client (in 'client__nam').")]},
        )
        codes = [code for code, _ in self.filter_errors({"value__regex": ".", "value__gte": "abc"})["filters"]]
        self.assertEqual(codes, ["unknown_lookup", "invalid"])
        no_contact = {"client__contact__isnull": True}
        spec = {"report_model": "tests.SimpleSales", "columns": [VALUE_SUM], "filters": no_contact}
        compact = compact_response(self.run_spec(spec, allowed_models=[*ALLOWED, "tests.Contact"]))
        self.assertEqual(compact["totals"], {"value_sum": "0"})

    def test_lookup_that_does_not_fit_its_field_is_named(self):
        """A text or date-part lookup on a relation, and a date-part lookup on a field that is not a date."""
        relation = "use one of exact, gt, gte, in, isnull, lt, lte, or filter a field of tests.Client."
        for lookup, value in (("contains", "Cli"), ("iexact", "client 1"), ("range", [1, 2]), ("year", 2026)):
            message = f"Lookup '{lookup}' does not apply to the relation 'client'; {relation}"
            self.assertEqual(
                self.filter_errors({f"client__{lookup}": value}), {"filters": [("invalid_lookup", message)]}
            )
        for name, field_type in (("flag__year", "CharField"), ("value__month", "DecimalField")):
            path, _, lookup = name.rpartition("__")
            message = f"Lookup '{lookup}' needs a date field; '{path}' is a {field_type}."
            self.assertEqual(self.filter_errors({name: 3}), {"filters": [("invalid_lookup", message)]})
        dated = {"report_model": "tests.SimpleSales", "columns": [VALUE_SUM], "filters": {"doc_date__month": 2}}
        self.assertEqual(compact_response(self.run_spec(dated))["totals"], {"value_sum": "600"})

    def test_relation_filter_value_that_matches_no_row_is_named(self):
        """A label or a value the related model's key cannot hold names the model and what to pass."""
        hint = "pass an id or its exact name."
        self.assertEqual(
            self.filter_errors({"client_id": "No such client"}),
            {"filters": [("invalid", f"'No such client' matches no tests.Client (in 'client_id'); {hint}")]},
        )
        self.assertEqual(
            self.filter_errors({"client__in": ["Client 1", "Nobody", [1]]}),
            {
                "filters": [
                    ("invalid", f"'Nobody' matches no tests.Client (in 'client__in'); {hint}"),
                    ("invalid", f"[1] matches no tests.Client (in 'client__in'); {hint}"),
                ]
            },
        )
        self.assertEqual(
            self.filter_errors({"client__gt": "abc"}),
            {"filters": [("invalid", f"'abc' matches no tests.Client (in 'client__gt'); {hint}")]},
        )
        named = {"report_model": "tests.SimpleSales", "columns": [VALUE_SUM], "filters": {"client": "client 2"}}
        self.assertEqual(compact_response(self.run_spec(named))["totals"], {"value_sum": "600"})

    def test_numbers_outside_the_database_range_are_named(self):
        """An integer the column cannot hold is an invalid value on its key, in filters and crosstab_ids."""
        huge = 10**30
        self.assertEqual(
            self.filter_errors({"id__in": [huge]}),
            {"filters": [("invalid", f"{huge} is not a valid value for 'id'.")]},
        )
        self.assertEqual(
            self.filter_errors({"client": huge}),
            {"filters": [("invalid", f"{huge} matches no tests.Client (in 'client'); pass an id or its exact name.")]},
        )
        self.assertEqual(
            self.filter_errors({"doc_date__year": huge}),
            {"filters": [("invalid", "'doc_date__year' takes an integer from 2 to 9998.")]},
        )

    def test_empty_filter_value_points_to_isnull(self):
        """None is a value for exact only; any other lookup names isnull."""
        for name, path in (("value__gte", "value"), ("flag__contains", "flag"), ("client__gt", "client")):
            message = f"'{name}' takes a value; use '{path}__isnull' for empty values."
            self.assertEqual(self.filter_errors({name: None}), {"filters": [("invalid", message)]})
        base = {"report_model": "tests.SimpleSales", "columns": [VALUE_SUM]}
        for filters, total in (({"created_at": None}, "1500"), ({"created_at__iexact": None}, "1500")):
            self.assertEqual(
                compact_response(self.run_spec({**base, "filters": filters}))["totals"]["value_sum"], total
            )
        self.assertEqual(compact_response(self.run_spec({**base, "filters": {"value__in": None}}))["row_count"], 1)

    def test_filter_value_shapes_are_named(self):
        """isnull takes a boolean, range two values, any other lookup but in a single value."""
        for name, value, takes in (
            ("created_at__isnull", "yes", "true or false"),
            ("value__range", [1], "a list of two values"),
            ("value__range", 5, "a list of two values"),
            ("value__gte", [1, 2], "a single value"),
            ("flag", {"is": "sales"}, "a single value"),
            ("doc_date__month", "3", "an integer from 1 to 12"),
            ("doc_date__month", 13, "an integer from 1 to 12"),
            ("doc_date__day", 0, "an integer from 1 to 31"),
            ("doc_date__day", 32, "an integer from 1 to 31"),
            ("doc_date__year", 1, "an integer from 2 to 9998"),
            ("doc_date__year", 9999, "an integer from 2 to 9998"),
        ):
            self.assertEqual(self.filter_errors({name: value}), {"filters": [("invalid", f"'{name}' takes {takes}.")]})
        base = {"report_model": "tests.SimpleSales", "columns": [VALUE_SUM]}
        for filters, total in (
            ({"value__range": [150, 250]}, "600"),
            ({"doc_date__month": 1}, "600"),
            ({"doc_date__month": 12, "doc_date__day": 31}, "0"),
            ({"doc_date__day": 2}, "1800"),
            ({"doc_date__year": 2}, "0"),
            ({"doc_date__year": 9998}, "0"),
        ):
            self.assertEqual(
                compact_response(self.run_spec({**base, "filters": filters}))["totals"]["value_sum"], total
            )

    def test_crosstab_ids_are_checked_against_the_crosstab_field(self):
        """A crosstab id of the wrong type is an error on crosstab_ids."""
        base = {"report_model": "tests.SimpleSales", "group_by": "product", "crosstab_columns": [VALUE_SUM]}
        for crosstab_field, bad in (
            ("client", "Client 1"),
            ("client", [1]),
            ("client", 10**30),
            ("doc_date", "soon"),
        ):
            spec = {**base, "crosstab_field": crosstab_field, "crosstab_ids": [bad]}
            message = f"{bad!r} is not a valid value for '{crosstab_field}'."
            self.assertEqual(self.errors(spec), {"crosstab_ids": [("invalid", message)]})
        for not_a_short_list in ("MALE", list(range(51))):
            spec = {**base, "crosstab_field": "client", "crosstab_ids": not_a_short_list}
            message = "Expected a list of at most 50 values."
            self.assertEqual(self.errors(spec), {"crosstab_ids": [("invalid", message)]})
        by_sex = {**base, "crosstab_field": "client__sex", "crosstab_ids": ["MALE"]}
        self.assertEqual(compact_response(self.run_spec(by_sex))["rows"], [["Product 1", "300"]])

    def test_group_by_takes_one_field_path(self):
        """A list is refused by name; a foreign key's column name groups by the relation."""
        spec = {"report_model": "tests.SimpleSales", "group_by": ["client"], "columns": [VALUE_SUM]}
        self.assertEqual(self.errors(spec), {"group_by": [("invalid", "Expected a field path, got ['client'].")]})
        compact = compact_response(self.run_spec({**spec, "group_by": "client_id"}))
        self.assertEqual(compact["rows"], [["Client 1", "300"], ["Client 2", "600"], ["Client 3", "900"]])

    def test_field_path_with_an_empty_part_is_named(self):
        """A registered computation name in a list report and a trailing '__' are not field paths."""
        spec = {"report_model": "tests.SimpleSales", "kind": "list", "columns": ["__total__"]}
        self.assertEqual(self.errors(spec), {"columns": [("invalid", "Expected a field path, got '__total__'.")]})
        self.assertEqual(
            self.filter_errors({"client__": 1}), {"filters": [("invalid", "Expected a field path, got 'client__'.")]}
        )

    def test_time_series_past_the_last_calendar_year_is_named(self):
        """A period that would end after the year 9999 is an error on end_date."""
        spec = {
            "report_model": "tests.SimpleSales",
            "date_field": "doc_date",
            "start_date": "9999-12-01",
            "end_date": "9999-12-31",
            "time_series_pattern": "monthly",
            "time_series_columns": [VALUE_SUM],
        }
        message = "The time series runs past the year 9999; use an earlier end_date."
        self.assertEqual(self.errors(spec), {"end_date": [("invalid", message)]})

    def test_time_series_period_cap_counts_whole_periods(self):
        """Three months ending on a period boundary are three periods: at the cap they run, above it they do not."""
        spec = {
            "report_model": "tests.SimpleSales",
            "date_field": "doc_date",
            "start_date": f"{year}-01-01",
            "end_date": f"{year}-04-01T00:00:00",
            "time_series_pattern": "monthly",
            "time_series_columns": [VALUE_SUM],
        }
        response = run_dynamic_report(spec, self.request, allowed_models=ALLOWED, max_time_series_periods=3)
        self.assertEqual(len(compact_response(response)["columns"]), 3)
        with self.assertRaises(ValidationError) as caught:
            run_dynamic_report(spec, self.request, allowed_models=ALLOWED, max_time_series_periods=2)
        self.assertEqual(caught.exception.error_dict["time_series_pattern"][0].code, "too_many_periods")


def _by_language(**titles):
    """A lazy text that reads ``titles[language]``, English when the language has none."""
    return lazy(lambda: titles.get(get_language(), titles["en"]), str)()


class DynamicReportTitlesTest(BaseTestData, TestCase):
    """A computation without a verbose_name is titled from its method and field, in the reader's language."""

    def setUp(self):
        """A request from the test user."""
        self.request = RequestFactory().post("/mcp/")
        self.request.user = self.user

    def run_spec(self, spec, allowed_models=ALLOWED):
        """Run ``spec`` on the sales, client and product models."""
        return run_dynamic_report(spec, self.request, allowed_models=allowed_models)

    def labels(self, report_model, columns, allowed_models=ALLOWED, **spec):
        """The column titles of a report on ``report_model`` with ``columns``."""
        response = self.run_spec({"report_model": report_model, "columns": columns, **spec}, allowed_models)
        return [column["label"] for column in compact_response(response)["columns"]]

    def test_each_method_names_the_field(self):
        """Sum, Avg, Min and Max name the field, Min and Max of a date say earliest and latest, Count the rows."""
        columns = [
            {"method": "Sum", "field": "value"},
            {"method": "Avg", "field": "value"},
            {"method": "Min", "field": "price"},
            {"method": "Max", "field": "price"},
            {"method": "Min", "field": "doc_date"},
            {"method": "Max", "field": "doc_date"},
            {"method": "Count", "field": "id"},
            {"method": "Count", "field": "client"},
        ]
        self.assertEqual(
            self.labels("tests.SimpleSales", columns),
            [
                "Total value",
                "Average value",
                "Lowest price",
                "Highest price",
                "Earliest date",
                "Latest date",
                "Number of Sales",
                "Number of Sales (client)",
            ],
        )

    def test_a_relation_path_names_its_relations(self):
        """Forward and reverse relations follow in brackets; past a reverse relation Count counts its rows."""
        columns = [
            {"method": "Min", "field": "client__name"},
            {"method": "Max", "field": "client__contact__address"},
        ]
        allowed = [*ALLOWED, "tests.Contact"]
        self.assertEqual(
            self.labels("tests.SimpleSales", columns, allowed_models=allowed),
            ["Lowest Name (client)", "Highest Name (client / contact)"],
        )
        reverse = [
            {"method": "Sum", "field": "simplesales__value"},
            {"method": "Count", "field": "simplesales__id"},
            {"method": "Count", "field": "simplesales__product"},
        ]
        self.assertEqual(
            self.labels("tests.Client", reverse),
            ["Total value (Sale)", "Number of Sales", "Number of Sales (product)"],
        )

    def test_columns_on_different_paths_get_different_titles(self):
        """A count past a later to-many hop, and two reverse relations from one model, keep their relations apart."""
        counts = [{"method": "Count", "field": "id"}, {"method": "Count", "field": "client__simplesales__id"}]
        self.assertEqual(
            self.labels("tests.SimpleSales", counts), ["Number of Sales", "Number of Sales (client / Sale)"]
        )
        transfers = [
            {"method": "Sum", "field": "transfers_out__quantity"},
            {"method": "Sum", "field": "transfers_in__quantity"},
            {"method": "Count", "field": "transfers_in__id"},
            {"method": "Count", "field": "simplesales__product__id"},
        ]
        self.assertEqual(
            self.labels("tests.Client", transfers, allowed_models=[*ALLOWED, "tests.ClientTransfer"]),
            [
                "Total quantity (Transfer from client)",
                "Total quantity (Transfer to client)",
                "Number of Transfers (Transfer to client)",
                "Number of Sales (product / ID)",
            ],
        )

    def test_a_given_title_wins_and_an_empty_one_falls_back(self):
        """A verbose_name in the spec is the title; an empty one gets the default."""
        columns = [VALUE_SUM, {"method": "Sum", "field": "value", "name": "untitled", "verbose_name": ""}]
        self.assertEqual(self.labels("tests.SimpleSales", columns), ["Sales", "Total value"])

    def test_titles_follow_the_reader_language(self):
        """A title read later, or after a pickle round trip, is in the language active at reading."""
        value = mock.patch.object(
            SimpleSales._meta.get_field("value"), "verbose_name", _by_language(en="value", ar="القيمة")
        )
        plural = mock.patch.object(SimpleSales._meta, "verbose_name_plural", _by_language(en="Sales", ar="المبيعات"))
        spec = {
            "report_model": "tests.SimpleSales",
            "columns": [{"method": "Sum", "field": "value"}, {"method": "Count", "field": "id"}],
        }
        with value, plural:
            with translation.override("en"):
                titles = [column["verbose_name"] for column in self.run_spec(spec)["columns"]]
                self.assertEqual([str(title) for title in titles], ["Total value", "Number of Sales"])
            with translation.override("ar"):
                self.assertEqual([str(title) for title in titles], ["إجمالي القيمة", "عدد المبيعات"])
        spec = {"report_model": "tests.SimpleSales", "columns": [{"method": "Avg", "field": "price"}]}
        title = pickle.loads(pickle.dumps(self.run_spec(spec)["columns"][0]["verbose_name"]))
        with translation.override("ar"):
            self.assertEqual(str(title), "متوسط price")
        with translation.override("de"):
            self.assertEqual(str(title), "Durchschnitt price")

    def test_time_series_and_crosstab_columns_carry_the_title(self):
        """Period and crosstab headings start with the default title, also for a column named by reference."""
        total = {"method": "Sum", "field": "value"}
        series = {
            "date_field": "doc_date",
            "start_date": f"{year}-01-01",
            "end_date": f"{year}-02-28",
            "time_series_pattern": "monthly",
        }
        self.assertEqual(
            self.labels("tests.SimpleSales", [], time_series_columns=[total], **series),
            [f"Total value January {year}", f"Total value February {year}"],
        )
        with translation.override("ar"):
            self.assertEqual(
                self.labels("tests.SimpleSales", [], time_series_columns=[total], **series)[0],
                f"إجمالي value يناير {year}",
            )
        crosstab = {"group_by": "product", "crosstab_field": "client"}
        by_name = self.labels("tests.SimpleSales", ["name", total], crosstab_columns=["sum__value"], **crosstab)
        self.assertEqual(
            by_name, ["Name", "Total value", "Total value Client 1", "Total value Client 2", "Total value Client 3"]
        )
        self.assertEqual(
            by_name[2:], self.labels("tests.SimpleSales", ["name"], crosstab_columns=[total], **crosstab)[1:]
        )

    def test_a_computation_built_in_python_keeps_its_title(self):
        """ComputationField.create keeps its 'Sum value' title."""
        self.assertEqual(ComputationField.create(Sum, "value", name="titles_sum_value").verbose_name, "Sum value")


class ChoiceLabelsTest(BaseTestData, TestCase):
    """``choice_labels`` shows choice and yes/no values by their label and keeps the stored values for code."""

    COLUMNS = ("name", "status", "priority", "urgent", "approved", "billable")

    @classmethod
    def setUpTestData(cls):
        """Three tasks: values in a named group of choices, a value outside the choices, empty ones."""
        super().setUpTestData()
        Task.objects.create(
            name="Paint", client=cls.client1, status="done", priority=2, urgent=True, approved=False, hours=5
        )
        Task.objects.create(name="Sand", client=cls.client2, status="todo", billable=False, approved=True, hours=2)
        Task.objects.create(name="Wax", status="", priority=0, hours=1)

    def run_spec(self, language="en", **spec):
        """Run a spec on the tasks as a reader of ``language``; return the full response."""
        request = RequestFactory().get("/")
        request.user = self.user
        allowed = ["tests.Task", "tests.Client"]
        with translation.override(language):
            return run_dynamic_report({"report_model": "tests.Task", **spec}, request, allowed_models=allowed)

    def test_list_values_read_by_their_label(self):
        """Each kind of choice and yes/no value; a value outside the choices and an empty one stay."""
        full = self.run_spec(kind="list", columns=[*self.COLUMNS, "client__sex"], choice_labels=True)
        compact = compact_response(full)
        self.assertEqual([column["name"] for column in compact["columns"]], [*self.COLUMNS, "client__sex"])
        self.assertEqual({column["type"] for column in compact["columns"]}, {"text"})
        self.assertEqual(
            compact["rows"],
            [
                ["Paint", "Done", "High", "Yes", "No", "Billed", "Male"],
                ["Sand", "To do", "Low", "No", "Yes", "Free", "Female"],
                ["Wax", None, "0", "No", None, "Billed", None],
            ],
        )
        self.assertEqual({column["type"] for column in full["columns"][1:]}, {"choice"})
        self.assertTrue(all(isinstance(value, str) for value in full["data"]["urgent"]))

    def test_stored_values_stay_for_code(self):
        """``<column>__raw`` holds the stored value of each row, also for a report without rows."""
        full = self.run_spec(kind="list", columns=["name", "status", "urgent"], choice_labels=True)
        self.assertEqual(sorted(full["data"]), ["name", "status", "status__raw", "urgent", "urgent__raw"])
        self.assertEqual(full["data"]["status__raw"], ["done", "todo", ""])
        self.assertEqual(full["data"]["urgent__raw"], [True, False, False])
        spec = {"kind": "list", "columns": ["status"], "filters": {"status": "dropped"}, "choice_labels": True}
        self.assertEqual(self.run_spec(**spec)["data"], {"status": [], "status__raw": []})

    def test_values_are_stored_ones_by_default(self):
        """Without the key, or with false, a response has the stored values and no other key."""
        plain = self.run_spec(kind="list", columns=list(self.COLUMNS))
        self.assertEqual(sorted(plain["data"]), sorted(self.COLUMNS))
        self.assertEqual(plain["data"]["status"], ["done", "todo", ""])
        self.assertEqual(plain["data"]["urgent"], [True, False, False])
        self.assertEqual(plain, self.run_spec(kind="list", columns=list(self.COLUMNS), choice_labels=False))

    def test_labels_are_in_the_reader_language(self):
        """The yes/no words are translated, and a project may set its own."""
        spec = {"kind": "list", "columns": ["urgent"], "choice_labels": True}
        self.assertEqual(self.run_spec("ar", **spec)["data"]["urgent"], ["نعم", "لا", "لا"])
        self.assertEqual(self.run_spec("de", **spec)["data"]["urgent"], ["Ja", "Nein", "Nein"])
        with override_settings(SLICK_REPORTING_SETTINGS={"MESSAGES": {"yes": "On"}}):
            self.assertEqual(self.run_spec(**spec)["data"]["urgent"], ["On", "No", "No"])

    def test_group_values_read_by_their_label(self):
        """Grouped by a choice, by a yes/no field, by a choice over a relation and by a record with a choice column."""
        hours = {"method": "Sum", "field": "hours", "name": "hours"}

        def rows(**spec):
            compact = compact_response(self.run_spec(columns=spec.pop("columns", [hours]), choice_labels=True, **spec))
            return sorted(compact["rows"], key=str), compact["totals"]

        self.assertEqual(
            rows(group_by="status"), ([["Done", "5"], ["Empty values", "1"], ["To do", "2"]], {"hours": "8"})
        )
        self.assertEqual(rows(group_by="urgent")[0], [["No", "3"], ["Yes", "5"]])
        self.assertEqual(rows(group_by="client__sex")[0], [["Empty values", "1"], ["Female", "2"], ["Male", "5"]])
        self.assertEqual(
            rows(group_by="client", columns=["sex", hours])[0],
            [["Client 1", "Male", "5"], ["Client 2", "Female", "2"], ["Empty values", None, "1"]],
        )

    def test_the_row_without_a_group_value_keeps_its_text(self):
        """Its text is no stored value, also when it reads like one."""
        hours = {"method": "Sum", "field": "hours", "name": "hours"}
        full = self.run_spec(group_by="status", columns=[hours], choice_labels=True, empty_group_row="done")
        self.assertEqual(full["data"]["status"][-1], "done")
        self.assertIsNone(full["data"]["status__raw"][-1])
        self.assertEqual(sorted(full["data"]["status__raw"][:-1]), ["done", "todo"])

    def test_crosstab_headings_read_by_their_label(self):
        """A choice or yes/no crosstab_field heads its columns by label; without the key by the stored value."""
        hours = {"method": "Sum", "field": "hours", "name": "hours", "verbose_name": "Hours"}

        def labels(field, language="en", **spec):
            full = self.run_spec(language, columns=[], crosstab_field=field, crosstab_columns=[hours], **spec)
            return [str(column["verbose_name"]) for column in full["columns"]]

        self.assertEqual(labels("priority", choice_labels=True), ["Hours priority 0", "Hours Low", "Hours High"])
        self.assertEqual(labels("urgent", "ar", choice_labels=True), ["Hours لا", "Hours نعم"])
        self.assertEqual(labels("urgent"), ["Hours urgent False", "Hours urgent True"])

    def test_errors_are_on_their_key(self):
        """A value that is not true or false, and a column named as the stored values are."""
        with self.assertRaises(ValidationError) as caught:
            self.run_spec(kind="list", columns=["name"], choice_labels="yes")
        self.assertEqual(caught.exception.message_dict, {"choice_labels": ["Expected true or false."]})
        taken = {"method": "Sum", "field": "hours", "name": "status__raw"}
        self.assertEqual(self.run_spec(group_by="status", columns=[taken])["data"]["status__raw"][-1], 1)
        with self.assertRaises(ValidationError) as caught:
            self.run_spec(group_by="status", columns=[taken], choice_labels=True)
        self.assertEqual(
            caught.exception.message_dict,
            {"columns": ["choice_labels keeps the stored values of 'status' under 'status__raw'; rename that column."]},
        )
        self.assertEqual(caught.exception.error_dict["columns"][0].code, "invalid")

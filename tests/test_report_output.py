import datetime
import json
import shutil
import subprocess
import unittest
from unittest import mock
from zoneinfo import ZoneInfo

from django.contrib.staticfiles import finders
from django.core.serializers.json import DjangoJSONEncoder
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.utils import timezone, translation

from slick_reporting.generator import ReportGenerator
from slick_reporting.templatetags.slick_reporting_tags import get_slick_reporting_settings
from slick_reporting.views import ExportToCSV, ExportToStreamingCSV, ReportView, format_datetime

from .models import SimpleSales

UTC = datetime.timezone.utc
CAIRO = ZoneInfo("Africa/Cairo")
# The 1 December morning shift: 00:00 in Cairo, stored as 22:00 UTC the day before.
SHIFT_UTC = datetime.datetime(2026, 11, 30, 22, 0, tzinfo=UTC)
SHIFT_CAIRO = datetime.datetime(2026, 12, 1, 0, 0, tzinfo=CAIRO)


@override_settings(USE_TZ=True, TIME_ZONE="Africa/Cairo")
class TestReportDatesInLocalTime(SimpleTestCase):
    """Report dates show in the active time zone in the JSON response and in CSV, whatever offset they carry."""

    def test_format_datetime(self):
        """UTC and local values of the same instant format alike; naive values and other types are kept as given."""
        self.assertEqual(format_datetime(SHIFT_UTC), "2026-12-01 00:00")
        self.assertEqual(format_datetime(SHIFT_CAIRO), "2026-12-01 00:00")
        self.assertEqual(format_datetime(datetime.datetime(2026, 11, 30, 22, 0)), "2026-11-30 22:00")  # noqa: DTZ001
        self.assertEqual(format_datetime(datetime.date(2026, 12, 1)), datetime.date(2026, 12, 1))
        self.assertEqual(format_datetime("x"), "x")

    @override_settings(USE_TZ=False)
    def test_format_datetime_without_time_zone_support(self):
        """With USE_TZ off, a naive datetime formats as it is."""
        self.assertEqual(format_datetime(datetime.datetime(2026, 12, 1, 9, 5)), "2026-12-01 09:05")  # noqa: DTZ001

    def test_json_response(self):
        """The JSON response writes both rows of a statement as the same local time."""
        payload = json.loads(ReportView().serialize_to_json({"data": {"date": [SHIFT_CAIRO, SHIFT_UTC]}}))
        self.assertEqual(payload["data"]["date"], ["2026-12-01 00:00", "2026-12-01 00:00"])

    def test_csv_rows(self):
        """The CSV writes local times with no mixed offsets, other values unchanged."""
        report_data = {
            "columns": [{"name": "date", "verbose_name": "Date"}, {"name": "value", "verbose_name": "Value"}],
            "data": {"date": [SHIFT_CAIRO, SHIFT_UTC], "value": [None, 2714]},
        }
        rows = list(ExportToCSV(RequestFactory().get("/"), report_data, "statement").get_rows())
        self.assertEqual(rows, [("Date", "Value"), ["2026-12-01 00:00", None], ["2026-12-01 00:00", 2714]])

    def test_format_datetime_in_given_zone(self):
        """A zone passed in gives the same text as that zone made active, in winter and summer time."""
        summer = datetime.datetime(2026, 7, 1, 9, 0, tzinfo=UTC)
        self.assertEqual(format_datetime(summer), "2026-07-01 12:00")
        self.assertEqual(format_datetime(summer, CAIRO), "2026-07-01 12:00")
        self.assertEqual(format_datetime(SHIFT_UTC, ZoneInfo("Europe/Berlin")), "2026-11-30 23:00")
        naive = datetime.datetime(2026, 11, 30, 22, 0)  # noqa: DTZ001
        self.assertEqual(format_datetime(naive, CAIRO), "2026-11-30 22:00")
        self.assertIsNone(format_datetime(None, CAIRO))

    def _report_data(self):
        """A dated column of three values and a value column."""
        return {
            "columns": [{"name": "date", "verbose_name": "Date"}, {"name": "value", "verbose_name": "Value"}],
            "data": {"date": [SHIFT_CAIRO, SHIFT_UTC, SHIFT_UTC], "value": [1, 2, 3]},
        }

    def test_zone_resolved_once_per_response(self):
        """The JSON response and the CSV each look up the active time zone once, whatever the number of date cells."""
        with mock.patch("django.utils.timezone.get_current_timezone", wraps=timezone.get_current_timezone) as lookup:
            ReportView().serialize_to_json(self._report_data())
            self.assertEqual(lookup.call_count, 1)
            list(ExportToCSV(RequestFactory().get("/"), self._report_data(), "statement").get_rows())
            self.assertEqual(lookup.call_count, 2)

    def test_zone_activated_by_the_request(self):
        """A zone the request activates is the one the JSON response and the CSV write."""
        with timezone.override("Europe/Berlin"):
            self.assertEqual(format_datetime(SHIFT_UTC), "2026-11-30 23:00")
            payload = json.loads(ReportView().serialize_to_json(self._report_data()))
            rows = list(ExportToCSV(RequestFactory().get("/"), self._report_data(), "statement").get_rows())
        self.assertEqual(payload["data"]["date"], ["2026-11-30 23:00"] * 3)
        self.assertEqual([row[0] for row in rows[1:]], ["2026-11-30 23:00"] * 3)


class TestRunningBalanceColumnOption(TestCase):
    """The ``is_running_balance`` column option reaches the front end column definitions."""

    def test_columns_data(self):
        """A column marked as running balance says so; other columns default to False."""
        generator = ReportGenerator(
            report_model=SimpleSales,
            group_by="client",
            columns=["name", ("__balance__", {"is_running_balance": True})],
            date_field="doc_date",
        )
        flags = {col["name"]: col["is_running_balance"] for col in generator.get_columns_data()}
        self.assertEqual(flags, {"name": False, "__balance__": True})


NODE_FOOTER_SCRIPT = """
global.jQuery = {};
require(process.argv[1]);
const sr = jQuery.slick_reporting;
const data = {debit: [null, 2714, 1732], credit: [null, null, 500], balance: [8758076, 8760790, 8761022]};
const columns = [{name: 'debit', is_summable: true}, {name: 'credit', is_summable: true},
                 {name: 'balance', is_summable: '', is_running_balance: true}];
console.log(JSON.stringify({
    footer: sr.calculateFooterTotals(data, columns),
    objects: sr.calculateTotalOnObjectArray([{v: null}, {v: '1,000'}, {v: '-'}, {v: 5}], ['v']),
}));
"""


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class TestFooterTotalsScript(SimpleTestCase):
    """The total row in ``slick_reporting.js``: empty cells count as 0, a running balance shows its last value."""

    def test_footer_totals(self):
        """Debit and credit with empty cells total; the balance shows the closing value, not a sum."""
        script = finders.find("slick_reporting/slick_reporting.js")
        output = subprocess.run(
            ["node", "-e", NODE_FOOTER_SCRIPT, script], capture_output=True, text=True, check=True
        ).stdout
        result = json.loads(output)
        self.assertEqual(result["footer"], {"debit": 4446, "credit": 500, "balance": 8761022})
        self.assertEqual(result["objects"], {"v": 1005})


# A recording jQuery stub: each call on a wrapped node logs "<node> <method> <text args>".
NODE_TABLE_SCROLL_SCRIPT = """
const log = [];
let dtOptions;
const chain = (label) => new Proxy({}, {get: (_, key) => key === 'label' ? label : (...args) => {
    if (key === 'DataTable') { dtOptions = args[0]; return {}; }
    if (key === 'prop') return '';
    log.push([label, key, ...args.filter(a => typeof a === 'string')].join(' '));
    return chain(key === 'parent' ? label + '.parent' : label);
}});
global.jQuery = Object.assign(node => chain(typeof node === 'string' ? node : node.label),
    {extend: Object.assign, fn: {dataTable: {render: {text: () => ({display: String})}}}});
global.$ = jQuery;
require(process.argv[1]);
require(process.argv[2]);
const data = {report_slug: 'r', columns: [{name: 'client', verbose_name: 'Client'}], data: {client: ['a', 'b']}};
const datatable = jQuery.slick_reporting.datatable;
datatable.buildAdnInitializeDatatable(data, chain('container'));
dtOptions.initComplete({oScroll: {sX: '', sY: ''}, nTable: {label: 'table'}});
datatable.buildAdnInitializeDatatable(data, chain('scrollXContainer'), {datatableOptions: {scrollX: true}});
dtOptions.initComplete({oScroll: {sX: '100%', sY: ''}, nTable: {label: 'scrollXTable'},
                        nScrollBody: {label: 'scrollBody'}});
console.log(JSON.stringify(log));
"""


NODE_TOTAL_LABEL_SCRIPT = """
const [settingsJson, jsLabel, ...scripts] = process.argv.slice(1);
const readyCallbacks = [];
function element() {
    const el = {kids: [], label: '', ready: (fn) => readyCallbacks.push(fn), DataTable: () => el};
    for (const name of ['addClass', 'appendTo', 'attr', 'css', 'not', 'each', 'on', 'find']) el[name] = () => el;
    el.append = (...items) => { el.kids.push(...items.flat()); return el; };
    el.text = (label) => { el.label = label; return el; };
    el.prop = () => el;
    el.html = (table) => { el.table = table; return el; };
    return el;
}
global.window = global;
global.location = {search: ""};
global.document = {getElementById: () => ({textContent: settingsJson})};
global.jQuery = global.$ = element;
$.extend = (target, ...sources) => {
    sources.forEach((s) => Object.entries(s || {}).forEach(([k, v]) => { if (v !== undefined) target[k] = v; }));
    return target;
};
$.fn = {dataTable: {render: {text: () => null}, FixedHeader: function () {}}};
scripts.forEach((script) => require(script));
if (jsLabel) $.slick_reporting.datatable.defaults.messages.total = jsLabel;
readyCallbacks.forEach((fn) => fn());
const container = element();
const data = {columns: [{name: 'client', verbose_name: 'Client'}, {name: 'value', is_summable: true}],
              data: {client: ['a', 'b'], value: [1, 2]}};
$.slick_reporting.datatable.buildAdnInitializeDatatable(data, container, {});
const tfoot = container.table.kids[1];
console.log(tfoot.kids[0].kids[0].label);
"""


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class TestTableScrollScript(SimpleTestCase):
    """A wide report table scrolls inside its own box in ``slick_reporting.datatable.js``, not the whole page."""

    def test_table_scroll_box(self):
        """The table fills its box at 100% and the box scrolls on screen only; with scrollX, DataTables' box is used."""
        scripts = [
            finders.find(f"slick_reporting/{name}") for name in ("slick_reporting.js", "slick_reporting.datatable.js")
        ]
        output = subprocess.run(
            ["node", "-e", NODE_TABLE_SCROLL_SCRIPT, *scripts], capture_output=True, text=True, check=True
        ).stdout
        log = json.loads(output)
        style = next(entry for entry in log if entry.startswith("<style> text "))
        self.assertTrue(style.startswith("<style> text @media screen {"))
        self.assertIn("grid-template-columns: minmax(0, 1fr); overflow-x: auto;", style)
        self.assertIn("container css width 100%", log)
        self.assertIn("table wrap <div>", log)
        self.assertIn("table.parent addClass slick-reporting-table-scroll", log)
        self.assertIn("scrollBody.parent addClass slick-reporting-table-scroll", log)
        self.assertFalse([entry for entry in log if entry.startswith(("scrollXTable", "scrollXContainer css"))])


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class TestFooterTotalLabelScript(SimpleTestCase):
    """The table footer label comes from the ``MESSAGES`` setting the page renders, in the active language."""

    def render_footer_label(self, settings, js_label=""):
        """Load the report scripts in media order with ``settings`` on the page; return the footer label text."""
        scripts = [
            finders.find(f"slick_reporting/{name}.js")
            for name in ("slick_reporting", "slick_reporting.report_loader", "slick_reporting.datatable")
        ]
        settings_json = json.dumps(settings, cls=DjangoJSONEncoder)
        return subprocess.run(
            ["node", "-e", NODE_TOTAL_LABEL_SCRIPT, settings_json, js_label, *scripts],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    def test_translated_total(self):
        """Under Arabic, the default ``MESSAGES["total"]`` label reaches the footer."""
        with translation.override("ar"):
            settings = get_slick_reporting_settings()
            self.assertEqual(self.render_footer_label(settings), "الإجمالي")

    def test_total_label_key(self):
        """A ``MESSAGES`` dict that sets the ``TOTAL_LABEL`` key keeps it; with neither key the footer reads Total."""
        messages = {"total": "Total", "TOTAL_LABEL": "Sum"}
        self.assertEqual(self.render_footer_label({"CHARTS": {}, "MESSAGES": messages}), "Sum")
        self.assertEqual(self.render_footer_label({"CHARTS": {}, "MESSAGES": {}}), "Total")

    def test_datatable_option_wins(self):
        """A label set in JS on ``$.slick_reporting.datatable.defaults.messages.total`` overrides the setting."""
        settings = {"CHARTS": {}, "MESSAGES": {"total": "Sum"}}
        self.assertEqual(self.render_footer_label(settings, js_label="Grand total"), "Grand total")


class TestCsvFileName(SimpleTestCase):
    """Both CSV exports name the file after the report title in a Content-Disposition header browsers can read."""

    report_data = {"columns": [{"name": "value", "verbose_name": "Value"}], "data": {"value": [1]}}
    headers = [
        (
            "تقرير المبيعات",
            "attachment; filename*=utf-8''%D8%AA%D9%82%D8%B1%D9%8A%D8%B1%20"
            "%D8%A7%D9%84%D9%85%D8%A8%D9%8A%D8%B9%D8%A7%D8%AA.csv",
        ),
        ("Umsätze Übersicht", "attachment; filename*=utf-8''Ums%C3%A4tze%20%C3%9Cbersicht.csv"),
        ("Sales report", 'attachment; filename="Sales report.csv"'),
        ('Sales "Q1"', 'attachment; filename="Sales \\"Q1\\".csv"'),
        ("Sales; Q1", 'attachment; filename="Sales; Q1.csv"'),
        ("Sales", 'attachment; filename="Sales.csv"'),
        (translation.gettext_lazy("Sales"), 'attachment; filename="Sales.csv"'),
    ]

    def test_content_disposition(self):
        """Non-ASCII titles go as RFC 6266 ``filename*``; ASCII titles are quoted with ``"`` escaped."""
        for export_class in (ExportToCSV, ExportToStreamingCSV):
            for title, header in self.headers:
                with self.subTest(export_class=export_class.__name__, title=title):
                    response = export_class(RequestFactory().get("/"), self.report_data, title).get_response()
                    self.assertEqual(response["Content-Disposition"], header)

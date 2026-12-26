import json
import re
import shutil
import subprocess
import unittest

from django.contrib.staticfiles import finders
from django.core.serializers.json import DjangoJSONEncoder
from django.test import SimpleTestCase, override_settings
from django.utils import translation

from slick_reporting.app_settings import get_slick_reporting_settings
from slick_reporting.templatetags.slick_reporting_tags import get_widget

from .views import SimpleSalesListReport

# Words the package prints from templates and Python code, besides the MESSAGES and DATATABLE_LANGUAGE settings.
TEMPLATE_AND_CODE_WORDS = [
    *("Share", "Copied!", "Filters", "Results", "Week", "Unknown parameter."),
    *("From %(start)s to %(end)s", "As of %(end)s", "From %(start)s", "All time"),  # the period line
    "%(start)s to %(end)s",  # a time series period not starting on the 1st
]


def leaves(value):
    """Every string in a nested dict of words."""
    if isinstance(value, dict):
        return [word for item in value.values() for word in leaves(item)]
    return [value]


class TestCatalogues(SimpleTestCase):
    """Every word the package prints reads in Arabic and in German."""

    def get_words(self):
        """The English words: the MESSAGES and DATATABLE_LANGUAGE defaults and the template and code words."""
        with translation.override("en"):
            settings = get_slick_reporting_settings()
            return [str(word) for word in leaves(settings["MESSAGES"]) + leaves(settings["DATATABLE_LANGUAGE"])] + [
                *TEMPLATE_AND_CODE_WORDS
            ]

    def test_every_word_is_translated(self):
        words = self.get_words()
        for language in ("ar", "de"):
            with translation.override(language):
                untranslated = [word for word in words if translation.gettext(word) == word]
            self.assertEqual(untranslated, [], language)

    @override_settings(SLICK_REPORTING_SETTINGS={"MESSAGES": {"total": "Sum"}})
    def test_project_messages_keep_the_other_words(self):
        messages = get_slick_reporting_settings()["MESSAGES"]
        self.assertEqual(messages["total"], "Sum")
        self.assertEqual(messages["values"], "Values")
        self.assertEqual(messages["chart_menu"], "Menu")


NODE_CHART_WORDS_SCRIPT = """
const [settingsJson, highchartsValues, jsLanguage, ...scripts] = process.argv.slice(1);
const readyCallbacks = [];
function element() {
    // a jQuery object whose methods chain; ready() keeps the document ready callbacks, text() reads empty
    const methods = {ready: (fn) => readyCallbacks.push(fn), text: (value) => (value === undefined ? '' : el)};
    const el = new Proxy({}, {get: (target, name) => methods[name] || (() => el)});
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
$.fn = {dataTable: {render: {text: () => null}}};
$.parseHTML = () => [];
scripts.forEach((script) => require(script));
const datatableOptions = $.slick_reporting.datatable.defaults.datatableOptions;
if (jsLanguage) datatableOptions.language = {search: jsLanguage};
readyCallbacks.forEach((fn) => fn());
if (highchartsValues) $.slick_reporting.highcharts.defaults.messages.values = highchartsValues;
const response = {columns: [{name: 'client', verbose_name: 'Client'}, {name: 'value', verbose_name: 'Value'}],
                  data: {client: ['a'], value: [1]}, metadata: {}};
const options = () => ({type: 'bar', title: 'Sales', data_source: ['value'], title_source: ['client']});
const highcharts = $.slick_reporting.highcharts.createChartObject(response, options());
const apex = $.slick_reporting.apexcharts.createChartObject(response, options());
console.log(JSON.stringify({
    values: highcharts.yAxis.title.text, noData: highcharts.lang.noData,
    locale: apex.chart.defaultLocale, toolbar: apex.chart.locales[0].options.toolbar,
    search: datatableOptions.language.search,
}));
"""


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class TestChartWords(SimpleTestCase):
    """The chart engines print the words of the page's MESSAGES setting, in the active language."""

    def get_chart_words(self, settings, highcharts_values="", js_search=""):
        """Load the report and chart scripts with ``settings`` on the page; return the words the charts print.
        ``js_search`` is a DataTables search label a project sets in JS before the page loads."""
        scripts = [
            finders.find(f"slick_reporting/{name}.js")
            for name in (
                "slick_reporting",
                "slick_reporting.report_loader",
                "slick_reporting.datatable",
                "slick_reporting.highchart",
                "slick_reporting.apexcharts",
            )
        ]
        output = subprocess.run(
            ["node", "-e", NODE_CHART_WORDS_SCRIPT, json.dumps(settings, cls=DjangoJSONEncoder), highcharts_values]
            + [js_search, *scripts],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        return json.loads(output)

    def test_arabic_chart_words(self):
        with translation.override("ar"):
            words = self.get_chart_words(get_slick_reporting_settings())
        self.assertEqual(words["values"], "القيم")
        self.assertEqual(words["search"], "بحث:")
        self.assertEqual(words["noData"], "لا توجد بيانات للعرض")
        self.assertEqual(words["locale"], "slick")
        self.assertEqual(
            words["toolbar"],
            {
                "menu": "القائمة",
                "exportToSVG": "تنزيل SVG",
                "exportToPNG": "تنزيل PNG",
                "exportToCSV": "تنزيل CSV",
                "zoomIn": "تكبير",
                "zoomOut": "تصغير",
                "selectionZoom": "تكبير التحديد",
                "pan": "تحريك",
                "reset": "إعادة التكبير",
            },
        )

    def test_highcharts_messages_override_the_setting(self):
        with translation.override("de"):
            words = self.get_chart_words(get_slick_reporting_settings(), highcharts_values="Betrag")
        self.assertEqual(words["values"], "Betrag")
        self.assertEqual(words["noData"], "Keine Daten vorhanden")

    def test_datatables_language_set_in_js_is_kept(self):
        with translation.override("de"):
            words = self.get_chart_words(get_slick_reporting_settings(), js_search="Filter:")
        self.assertEqual(words["search"], "Filter:")


class TestWidgetHeader(SimpleTestCase):
    """The widget title and its period line share one block in the card header, a flex header keeps them stacked."""

    def test_title_and_period_line_in_one_block(self):
        html = get_widget(SimpleSalesListReport, report_url="/report/")
        header = re.search(r'<div class="card-header">(.*?)</div>\s*<div class="card-body">', html, re.S).group(1)
        self.assertRegex(header, r'^\s*(\{#.*?#\}\s*)?<div>\s*<h5 class="card-title">')
        self.assertRegex(header, r"data-report-date-window></div>\s*</div>\s*$")

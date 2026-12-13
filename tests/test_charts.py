from django.contrib.staticfiles import finders
from django.test import SimpleTestCase, override_settings

from slick_reporting.app_settings import get_slick_reporting_settings
from slick_reporting.generator import Chart, ReportGenerator
from slick_reporting.templatetags.slick_reporting_tags import get_charts_media

APEX_ENTRY_POINT = "$.slick_reporting.apexcharts.displayChart"
APEX_WRAPPER = "slick_reporting/slick_reporting.apexcharts.js"


class TestApexChartsDefaultEngine(SimpleTestCase):
    """ApexCharts ships as a built-in chart engine next to Highcharts and Chart.js."""

    def test_default_engines(self):
        """Highcharts, Chart.js and ApexCharts are the built-in engines, in that order."""
        self.assertEqual(list(get_slick_reporting_settings()["CHARTS"]), ["highcharts", "chartsjs", "apexcharts"])

    def test_chart_settings_resolve_apex_entry_point(self):
        """A report with chart_engine="apexcharts" gets the wrapper entry point; the column type passes through."""
        charts = ReportGenerator.get_chart_settings(
            [Chart("Sales", Chart.COLUMN, data_source=["value__sum"], title_source=["name"])],
            chart_engine="apexcharts",
        )
        self.assertEqual(charts[0]["engine_name"], "apexcharts")
        self.assertEqual(charts[0]["entryPoint"], APEX_ENTRY_POINT)
        self.assertEqual(charts[0]["type"], "column")

    def test_charts_media_loads_apex_library_wrapper_and_css(self):
        """An ApexCharts chart pulls in the pinned library, the wrapper script and the library css."""
        media = get_charts_media([{"engine_name": "apexcharts"}])
        self.assertEqual(
            media.render_js(),
            [
                '<script src="https://cdn.jsdelivr.net/npm/apexcharts@8"></script>',
                f'<script src="/static/{APEX_WRAPPER}"></script>',
            ],
        )
        self.assertIn('href="https://cdn.jsdelivr.net/npm/apexcharts@8/dist/apexcharts.min.css"', str(media))

    def test_wrapper_script_is_a_static_file(self):
        """The wrapper ships as a static file of the slick_reporting app."""
        self.assertIsNotNone(finders.find(APEX_WRAPPER))

    @override_settings(
        SLICK_REPORTING_SETTINGS={
            "CHARTS": {"apexcharts": {"entryPoint": "DisplayApexPieChart", "js": ("custom_apex.js",)}}
        }
    )
    def test_project_apexcharts_entry_replaces_the_default(self):
        """A project that already registers "apexcharts" keeps its own entry."""
        self.assertEqual(
            get_slick_reporting_settings()["CHARTS"]["apexcharts"],
            {"entryPoint": "DisplayApexPieChart", "js": ("custom_apex.js",)},
        )

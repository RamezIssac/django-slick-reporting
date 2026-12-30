import datetime

from django.conf import settings
from django.urls import get_callable
from django.utils import timezone
from django.utils.functional import lazy
from django.utils.translation import gettext_lazy as _


def _get_naive_local_now():
    """Current wall-clock date and time as a naive datetime: in the current time zone under USE_TZ, the server's
    local time without it."""
    if settings.USE_TZ:
        return timezone.localtime().replace(tzinfo=None)
    return datetime.datetime.now(tz=datetime.timezone.utc).astimezone().replace(tzinfo=None)


def report_datetime(value):
    """A report date as the database expects it: aware in the current time zone under USE_TZ, naive without it.
    A callable is called and a lazy datetime becomes a plain one; a date or a string is returned as it is."""
    value = value() if callable(value) else value
    if getattr(value, "utcoffset", None) is None:
        return value
    value = value.replace()  # a plain datetime from a lazy one
    if settings.USE_TZ and timezone.is_naive(value):
        return timezone.make_aware(value)
    if not settings.USE_TZ and timezone.is_aware(value):
        return timezone.make_naive(value)
    return value


def get_first_of_this_year():
    d = _get_naive_local_now()
    return d.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)


def get_end_of_this_year():
    d = _get_naive_local_now()
    return d.replace(year=d.year + 1, month=1, day=1, hour=0, minute=0, second=0, microsecond=0)


def _report_default(value):
    """``report_datetime(value)``, an aware datetime moved into the current time zone."""
    value = report_datetime(value)
    if isinstance(value, datetime.datetime) and timezone.is_aware(value):
        return timezone.localtime(value)
    return value


def get_start_date():
    """The report start date when none is given: ``SLICK_REPORTING_DEFAULT_START_DATE``, else the first of this year."""
    start_date = getattr(settings, "SLICK_REPORTING_DEFAULT_START_DATE", False)
    return _report_default(start_date or get_first_of_this_year())


def get_end_date():
    """The report end date when none is given: ``SLICK_REPORTING_DEFAULT_END_DATE``, else the end of today."""
    end_date = getattr(settings, "SLICK_REPORTING_DEFAULT_END_DATE", False)
    return _report_default(end_date or _get_naive_local_now().replace(hour=23, minute=59, second=59, microsecond=0))


SLICK_REPORTING_DEFAULT_START_DATE = lazy(get_start_date, datetime.datetime)()
SLICK_REPORTING_DEFAULT_END_DATE = lazy(get_end_date, datetime.datetime)()


SLICK_REPORTING_DEFAULT_CHARTS_ENGINE = getattr(settings, "SLICK_REPORTING_DEFAULT_CHARTS_ENGINE", "highcharts")


SLICK_REPORTING_JQUERY_URL = getattr(
    settings, "SLICK_REPORTING_JQUERY_URL", "https://code.jquery.com/jquery-3.7.0.min.js"
)


SLICK_REPORTING_SETTINGS_DEFAULT = {
    "JQUERY_URL": SLICK_REPORTING_JQUERY_URL,
    "DEFAULT_CHARTS_ENGINE": SLICK_REPORTING_DEFAULT_CHARTS_ENGINE,
    "MEDIA": {
        "override": False,
        "js": (
            "https://cdn.jsdelivr.net/momentjs/latest/moment.min.js",
            "https://cdn.datatables.net/1.13.4/js/jquery.dataTables.min.js",
            "https://cdn.datatables.net/1.13.4/js/dataTables.bootstrap5.min.js",
            "slick_reporting/slick_reporting.js",
            "slick_reporting/slick_reporting.report_loader.js",
            "slick_reporting/slick_reporting.datatable.js",
        ),
        "css": {"all": ("https://cdn.datatables.net/1.13.4/css/dataTables.bootstrap5.min.css",)},
    },
    "FONT_AWESOME": {
        "CSS_URL": "https://cdnjs.cloudflare.com/ajax/libs/font-awesome/5.15.3/css/all.min.css",
        "ICONS": {
            "pie": "fas fa-chart-pie",
            "bar": "fas fa-chart-bar",
            "line": "fas fa-chart-line",
            "area": "fas fa-chart-area",
            "column": "fas fa-chart-bar",
        },
    },
    "CHARTS": {
        "highcharts": {
            "entryPoint": "$.slick_reporting.highcharts.displayChart",
            "js": (
                "https://cdn.jsdelivr.net/npm/highcharts@11/highcharts.js",
                "slick_reporting/slick_reporting.highchart.js",
            ),
        },
        "chartsjs": {
            "entryPoint": "$.slick_reporting.chartsjs.displayChart",
            "js": ("https://cdn.jsdelivr.net/npm/chart.js", "slick_reporting/slick_reporting.chartsjs.js"),
        },
        "apexcharts": {
            "entryPoint": "$.slick_reporting.apexcharts.displayChart",
            "js": (
                "https://cdn.jsdelivr.net/npm/apexcharts@8",
                "slick_reporting/slick_reporting.apexcharts.js",
            ),
            "css": {"all": ("https://cdn.jsdelivr.net/npm/apexcharts@8/dist/apexcharts.min.css",)},
        },
    },
    # Words the pages and the chart engines print; a project sets any key and keeps the others.
    "MESSAGES": {
        "total": _("Total"),
        "export_to_csv": _("Export to CSV"),
        "print_report": _("Print"),
        "percent": _("Percent"),
        "values": _("Values"),
        "no_data": _("No data to display"),
        "empty_values": _("Empty values"),
        "yes": _("Yes"),
        "no": _("No"),
        "chart_error": _("Chart could not be loaded:"),
        "chart_menu": _("Menu"),
        "download_svg": _("Download SVG"),
        "download_png": _("Download PNG"),
        "download_csv": _("Download CSV"),
        "zoom_in": _("Zoom In"),
        "zoom_out": _("Zoom Out"),
        "selection_zoom": _("Selection Zoom"),
        "pan": _("Panning"),
        "reset_zoom": _("Reset Zoom"),
    },
    "NUMBER_FORMAT": {
        "decimal_places": 2,
        "use_locale": True,
        "thousands_separator": ",",
    },
    # The most periods a time series of a dynamic report may have; 366 holds a daily split of a leap year.
    "MAX_TIME_SERIES_PERIODS": 366,
    "REPORT_VIEW_ACCESS_FUNCTION": "slick_reporting.helpers.user_test_function",
    # DataTables' `language` option, https://datatables.net/reference/option/language; a project value replaces it.
    "DATATABLE_LANGUAGE": {
        "search": _("Search:"),
        "lengthMenu": _("Show _MENU_ entries"),
        "info": _("Showing _START_ to _END_ of _TOTAL_ entries"),
        "infoEmpty": _("Showing 0 to 0 of 0 entries"),
        "infoFiltered": _("(filtered from _MAX_ total entries)"),
        "zeroRecords": _("No matching records found"),
        "emptyTable": _("No data available in table"),
        "loadingRecords": _("Loading..."),
        "processing": _("Processing..."),
        "paginate": {"first": _("First"), "last": _("Last"), "next": _("Next"), "previous": _("Previous")},
    },
    # LLM assistant defaults.  Override via your own SLICK_REPORTING_SETTINGS.
    "LLM_BACKEND": None,
    "LLM_BACKEND_OPTIONS": None,
    "LLM_CATALOG_MODELS": None,
    "LLM_ASK_URL": None,  # defaults to "ask/" under the dashboard path
    "LLM_PLAIN_TEXT_RESPONSE": False,  # if True, exchange plan/answer as plain text instead of JSON
}


def get_slick_reporting_settings():
    slick_settings = SLICK_REPORTING_SETTINGS_DEFAULT.copy()
    # read on every access: the default dates follow the clock, not the process start
    slick_settings["DEFAULT_START_DATE_TIME"] = get_start_date()
    slick_settings["DEFAULT_END_DATE_TIME"] = get_end_date()
    slick_chart_settings = slick_settings["CHARTS"].copy()

    user_settings = getattr(settings, "SLICK_REPORTING_SETTINGS", {})
    user_chart_settings = user_settings.get("CHARTS", {})

    user_media_settings = user_settings.get("MEDIA", {})
    override_media = user_media_settings.get("override", False)
    if override_media:
        slick_settings["MEDIA"] = user_media_settings
    else:
        slick_settings["MEDIA"]["js"] = slick_settings["MEDIA"]["js"] + user_media_settings.get("js", ())
        slick_settings["MEDIA"]["css"]["all"] = slick_settings["MEDIA"]["css"]["all"] + user_media_settings.get(
            "css", {}
        ).get("all", ())

    slick_chart_settings.update(user_chart_settings)
    slick_settings.update(user_settings)
    slick_settings["CHARTS"] = slick_chart_settings

    for key in ("NUMBER_FORMAT", "MESSAGES"):
        slick_settings[key] = {**SLICK_REPORTING_SETTINGS_DEFAULT[key], **user_settings.get(key, {})}

    # backward compatibility, todo remove in next major release
    if getattr(settings, "SLICK_REPORTING_DEFAULT_START_DATE", False):  # pragma: no mutate
        slick_settings["DEFAULT_START_DATE_TIME"] = get_start_date()
    if getattr(settings, "SLICK_REPORTING_DEFAULT_END_DATE", False):  # pragma: no mutate
        slick_settings["DEFAULT_END_DATE_TIME"] = get_end_date()

    return slick_settings


SLICK_REPORTING_SETTINGS = lazy(get_slick_reporting_settings, dict)()


def get_media():
    return SLICK_REPORTING_SETTINGS["MEDIA"]


def get_access_function():
    return get_callable(SLICK_REPORTING_SETTINGS["REPORT_VIEW_ACCESS_FUNCTION"])

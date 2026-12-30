.. _settings:


Settings
========

.. note::

        Settings are changed in version 1.1.1 to being a dictionary instead of individual variables.
        Variables will continue to work till next major release.


Below are the default settings for django-slick-reporting. You can override them in your settings file.

.. code-block:: python

    SLICK_REPORTING_SETTINGS = {
        "JQUERY_URL": "https://code.jquery.com/jquery-3.7.0.min.js",
        "DEFAULT_START_DATE_TIME": datetime(
            datetime.now().year, 1, 1, 0, 0, 0, tzinfo=timezone.utc
        ),  # Default: 1st Jan of current year
        "DEFAULT_END_DATE_TIME": datetime.datetime.today(),  # Default to today
        "DEFAULT_CHARTS_ENGINE": SLICK_REPORTING_DEFAULT_CHARTS_ENGINE,
        "MEDIA": {
            "override": False,  # set it to True to override the media files,
            # False will append the media files to the existing ones.
            "js": (
                "https://cdn.jsdelivr.net/momentjs/latest/moment.min.js",
                "https://cdn.datatables.net/1.13.4/js/jquery.dataTables.min.js",
                "https://cdn.datatables.net/1.13.4/js/dataTables.bootstrap5.min.js",
                "slick_reporting/slick_reporting.js",
                "slick_reporting/slick_reporting.report_loader.js",
                "slick_reporting/slick_reporting.datatable.js",
            ),
            "css": {
                "all": (
                    "https://cdn.datatables.net/1.13.4/css/dataTables.bootstrap5.min.css",
                )
            },
        },
        "FONT_AWESOME": {
            "CSS_URL": "https://cdnjs.cloudflare.com/ajax/libs/font-awesome/5.15.3/css/all.min.css",
            "ICONS": {
                "pie": "fas fa-chart-pie",
                "bar": "fas fa-chart-bar",
                "line": "fas fa-chart-line",
                "area": "fas fa-chart-area",
                "column": "fas fa-chart-column",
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
                "js": (
                    "https://cdn.jsdelivr.net/npm/chart.js",
                    "slick_reporting/slick_reporting.chartsjs.js",
                ),
            },
            "apexcharts": {
                "entryPoint": "$.slick_reporting.apexcharts.displayChart",
                "js": (
                    "https://cdn.jsdelivr.net/npm/apexcharts@8",
                    "slick_reporting/slick_reporting.apexcharts.js",
                ),
                "css": {
                    "all": (
                        "https://cdn.jsdelivr.net/npm/apexcharts@8/dist/apexcharts.min.css",
                    )
                },
            },
        },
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
        "DATATABLE_LANGUAGE": {
            "search": _("Search:"),
            "lengthMenu": _("Show _MENU_ entries"),
            # ... DataTables' other words, translated
        },
        "MAX_TIME_SERIES_PERIODS": 366,
        # LLM assistant settings
        "LLM_BACKEND": None,
        "LLM_BACKEND_OPTIONS": None,
        "LLM_CATALOG_MODELS": None,
        "LLM_ASK_URL": None,
        "LLM_PLAIN_TEXT_RESPONSE": False,
    }

* JQUERY_URL:

    Link to the jquery file, You can use set it to False and manage the jQuery addition to your liking

* DEFAULT_START_DATE_TIME

    Default date time that would appear on the filter form in the start date.
    Unless you set it, it is computed on each read: the start of the current year.

* DEFAULT_END_DATE_TIME

    Default date time that would appear on the filter form in the end date.
    Unless you set it, it is computed on each read: the end of the current day.

    Under ``USE_TZ`` both defaults are aware in the current time zone, and naive without it.
    A naive, aware, callable or lazy value set in ``SLICK_REPORTING_DEFAULT_START_DATE`` or
    ``SLICK_REPORTING_DEFAULT_END_DATE`` is read the same way.

* FONT_AWESOME:

    Font awesome is used to display the icon next to the chart title. You can override the following settings:

    1. ``CSS_URL``: URL to the font-awesome css file
    2. ``ICONS``: Icons used for different chart types.

* CHARTS:

    The entry points for displaying charts on the front end.
    You can add your own chart engine by adding an entry to this dictionary.

* MESSAGES:

   The words the report pages and the chart engines print, translated in the active language. A project sets only
   the keys it changes and keeps the others. ``total`` labels the table total row and ``percent`` the stacked
   Highcharts tooltip; ``values`` is the Highcharts value axis title and ``no_data`` its empty chart text;
   ``empty_values`` names the row of the records without a group value (:ref:`empty_group_row_topic`);
   ``yes`` and ``no`` are the yes/no values of a dynamic report with ``choice_labels`` (:ref:`headless_reports`);
   ``chart_error`` shows when a chart engine fails; ``chart_menu``, ``download_*``, ``zoom_in``, ``zoom_out``,
   ``selection_zoom``, ``pan`` and ``reset_zoom`` name the ApexCharts toolbar.

* DATATABLE_LANGUAGE:

   DataTables' ``language`` option (https://datatables.net/reference/option/language), translated in the active
   language by default. A project value replaces the whole dict, for example
   ``{"url": "//cdn.datatables.net/plug-ins/1.13.4/i18n/ar.json"}``.

* MAX_TIME_SERIES_PERIODS:

    The most periods the time series of a dynamic report may have (:ref:`headless_reports`), 366 by default: a daily
    split of a whole year. For a daily split of two years set ``"MAX_TIME_SERIES_PERIODS": 731``. The limit of 500
    computed columns per report stays: a daily year holds one number (366 columns), two numbers (732) are refused
    with code ``too_large``.

* LLM_BACKEND:

    Dotted path to an LLM backend class. Built-in options are
    ``slick_reporting.llm.backends.OpenRouterBackend`` (preconfigured for
    `OpenRouter <https://openrouter.ai>`_, key read from the
    ``OPENROUTER_API_KEY`` environment variable, defaults to a free-tier
    model), ``slick_reporting.llm.backends.OpenAICompatibleBackend`` (any
    OpenAI-compatible endpoint, including a local llama.cpp server) and
    ``slick_reporting.llm.backends.EchoBackend``. If unset, the backend is
    auto-detected from the environment (``OPENROUTER_API_KEY``, then
    ``OPENAI_API_KEY``), defaulting to ``EchoBackend``.

* LLM_BACKEND_OPTIONS:

    Dictionary passed as keyword arguments when instantiating the
    ``LLM_BACKEND`` class. For ``OpenAICompatibleBackend`` (and
    ``OpenRouterBackend``) supply:

    * ``api_url``: the full chat-completions URL, or ``base_url``: an
      OpenAI-style base URL (``/chat/completions`` is appended).
    * ``api_key``: the literal API key, or ``api_key_env``: the name of an
      environment variable to read it from (``OpenRouterBackend`` defaults
      to ``OPENROUTER_API_KEY``).
    * ``model``: the model identifier (``OpenRouterBackend`` defaults to
      ``slick_reporting.llm.backends.OPENROUTER_DEFAULT_MODEL``).
    * optionally ``temperature``, ``max_tokens``, ``timeout``,
      ``extra_headers`` (dict merged into request headers),
      ``extra_payload`` (dict merged into every request payload, e.g.
      OpenRouter reasoning controls ``{"reasoning": {"effort": "low"}}``),
      and the llama.cpp reasoning switches ``enable_thinking`` /
      ``reasoning_budget``.

* LLM_CATALOG_MODELS:

    The models the LLM assistant reads, as ``app_label.ModelName`` strings. Required: without it the assistant
    answers that it has no models. A user sees and queries only the listed models they have the view or change
    permission on, and ``auth`` and ``sessions`` models are never read.

* LLM_ASK_URL:

    Optional URL suffix for the assistant endpoint. Defaults to ``ask/``
    under the dashboard path.

* LLM_PLAIN_TEXT_RESPONSE:

    If ``True``, the assistant exchanges reports and answers as structured
    plain text instead of JSON. Useful for smaller/local LLMs. Defaults to
    ``False``.


Old versions settings:

1. ``SLICK_REPORTING_DEFAULT_START_DATE``: Default: the beginning of the current year
2. ``SLICK_REPORTING_DEFAULT_END_DATE``: Default: the end of the current day.
3. ``SLICK_REPORTING_FORM_MEDIA``: Controls the media files required by the search form.
   Defaults is:

.. code-block:: python

    SLICK_REPORTING_FORM_MEDIA = {
        "css": {
            "all": (
                "https://cdn.datatables.net/v/bs4/dt-1.10.20/datatables.min.css",
                "https://cdnjs.cloudflare.com/ajax/libs/Chart.js/2.9.3/Chart.min.css",
            )
        },
        "js": (
            "https://code.jquery.com/jquery-3.3.1.slim.min.js",
            "https://cdn.datatables.net/v/bs4/dt-1.10.20/datatables.min.js",
            "https://cdnjs.cloudflare.com/ajax/libs/Chart.js/2.9.3/Chart.bundle.min.js",
            "https://cdnjs.cloudflare.com/ajax/libs/Chart.js/2.9.3/Chart.min.js",
            "https://code.highcharts.com/highcharts.js",
        ),
    }

4. ``SLICK_REPORTING_DEFAULT_CHARTS_ENGINE``: Controls the default chart engine used.

# Changelog

All notable changes to this project will be documented in this file.

## [Unreleased]

> **Note on reports with a start and an end date field:** a report that sets ``start_date_field_name`` and
> ``end_date_field_name`` counts a record in a period only when it starts and ends inside that period, and this stays
> the default. ``date_filter = "overlap"`` counts the record in every period it is active.

> **Note on dynamic reports grouped by an optional field:** a report from a spec (``run_dynamic_report``) and a report
> the assistant plans now show a last row, "Empty values", for the records without a value in the ``group_by`` field.
> Grouped by a relation, such a report had no row for them: its total is higher from this version on, and complete.
> Report classes are unchanged until they set ``empty_group_row``.

> **Note on crosstab reports with ``crosstab_ids`` on the class:** a ``ReportView`` that sets ``crosstab_ids`` now
> shows those columns when the user selects no value in the filter form: on first load, in the dashboard widget, in
> CSV and in print. Before, the empty selection replaced the list and such a report showed the remainder column
> alone, holding every record. From this version the remainder holds only the values outside the list. A
> precomputed crosstab (``crosstab_precomputed = True``) with ``crosstab_ids`` showed a column for every value in the
> data and now shows the listed values only. A value the user selects still wins over the list, and
> ``crosstab_ids_custom_filters`` still wins over both.

> **Note on crosstab reports on a traversing field:** a report with ``crosstab_field = "client__sex"`` no longer has
> the ``client_id`` filter, unless it is grouped by ``client``. A saved link with ``client_id=`` on such a report
> shows every client, and ``run(params={"client_id": ...})`` raises "Unknown parameter". The docs section "Crosstab
> on a Traversing Field" shows how ``fkeys_filter_func_hook`` brings the filter back. Note: remove that key in a hook
> with ``fkeys_dict.pop("client_id", None)``, not ``del``, because the form drops it before the hook runs.

### Added

- **Choice and yes/no values by their label in a dynamic spec.** ``"choice_labels": true`` shows "Done" for
  ``done`` and "Yes" for ``True``, in the reader's language, in the columns of a list, the group values and the
  crosstab headings. The stored values stay in the full response's ``data`` under ``<column>__raw``. The default is
  ``false``: saved specs, and code that compares the values, read what they read before. ``MESSAGES`` has two new
  words, ``yes`` and ``no``.

- **A total row under a list in a dynamic spec.** ``"total_columns": ["value"]`` names the numeric columns of a
  ``list`` report to total, as ``total_columns`` does on a report class. The totals cover every row the filters
  select, also when ``compact_response(max_rows=...)`` or the table's pages show fewer. A list without the key has
  no totals, as before.

- **A title for each column of a list in a dynamic spec.** ``columns`` of a ``list`` report takes
  ``{"field": "client__name", "verbose_name": "Client"}`` next to a plain path. Two related names in one list both
  read "Name" before. The column's name stays its path, and a plain path keeps the field's own title.

- **A dynamic report splits a whole year by day.** The ``MAX_TIME_SERIES_PERIODS`` setting holds the most periods a
  time series of ``run_dynamic_report`` may have, 366 by default (was a fixed 120). A project sets its own in
  ``SLICK_REPORTING_SETTINGS``; the ``max_time_series_periods`` argument still wins for one run. The limit of 500
  computed columns per report is unchanged.

- **``empty_group_row``: a row for the records without a group value.** ``empty_group_row = True`` on a ``ReportView``
  or a ``ReportGenerator`` adds one last row, "Empty values", for the records whose ``group_by`` field is null or an
  empty text, added together; zero keeps its own row. A text names the row for one report
  (``empty_group_row = _("Without store")``), and ``MESSAGES["empty_values"]`` for the project. The row is there only
  when the filtered data has such records, counts in the footer, charts, CSV and print, and stays last when the rows
  are ordered; ``metadata["empty_group_row"]`` is its index. It works with a relation, a relation with a
  ``to_field``, a traversing field, text, number, date and choice fields, a list ``group_by``, time series,
  crosstab, precomputed crosstab and balance columns. Off by default; one more query when ``group_by`` is a
  relation. A dynamic spec takes the row's text in ``empty_group_row``.

- **``AskLLMView.has_access(request)`` and ``AskLLMView.get_backend()``**: a subclass of the assistant view decides who
  may ask and which backend answers. By default ``REPORT_VIEW_ACCESS_FUNCTION`` decides and ``get_llm_backend()``
  answers. The demo's ``demo_app/assistant.py`` lets every visitor ask within daily limits and logs each question.
- **The demo answers visitors with DEBUG off**: its ``REPORT_VIEW_ACCESS_FUNCTION``, ``demo_app.access.every_visitor``,
  lets every visitor read every report and ask the assistant. Before, the library default let only superusers read a
  report, and 33 of the 35 pages linked from the start page ended in 404.
- **ApexCharts is a built-in chart engine** next to Highcharts and Chart.js: set ``chart_engine = "apexcharts"``.
  The wrapper, ``slick_reporting/slick_reporting.apexcharts.js``, draws group-by, time series and crosstab reports
  as pie, bar, column, line and area charts, with ``plot_total`` and ``stacking``. A project ``CHARTS["apexcharts"]``
  entry still replaces the built-in one.
- **A ``date_filter`` option for records with a start and an end date** (#113). ``date_filter = "overlap"`` on a
  ``ReportView`` or a ``ReportGenerator`` counts a record in every period it is active, and an empty end date means it
  still runs. ``"containment"`` is the default, and any other value raises ``ImproperlyConfigured``.
- **A date filter hook for other rules.** ``ReportGenerator.get_date_filters(start_date, end_date, column=None)``
  returns the ``(q_filters, kwargs_filters)`` for the report rows and for every computation column, time series period
  and crosstab column. A generator subclass overrides it; the docs page "Report on records with a start and an end
  date" shows both.
- **``group_by`` accepts a list of fields**: ``group_by = ["client", "product"]`` gives one row per combination of
  values, with group-by, time series, crosstab and precomputed crosstab reports, and the same number of queries as
  one field. Columns are report model paths that start at a group field (``client__name``). Custom computation
  fields receive the combination as a tuple in ``current_pk``; ``ComputationField.get_group_key()`` builds that key.
  A string ``group_by`` is unchanged.
- **A running balance column shows its closing balance in the table's total row.** Mark it with the column option
  ``("balance", {"is_running_balance": True})``: the footer shows the last row's value. ``get_columns_data()``
  sends ``is_running_balance`` to the front end.


- **Run reports without a page**: `ReportViewBase.run(request, params)` binds the report form from JSON
  params (defaults computed at call time), rejects unknown params and returns the full response, or raises
  `ValidationError` with the form errors. Views declare GET params read outside the form in `extra_params`.
- **Compact output**: `slick_reporting.helpers.compact_response(full_response, max_rows=None)` returns
  columns (name, label, normalized type), positional rows, server-side totals over all rows, `row_count`,
  `truncated` and `date_window`, with Decimal-safe strings and `null` for empty cells.
- **Declared total columns**: a report's `total_columns` (e.g. `["value"]` on a list report) names the columns
  totaled over all rows, in `compact_response()` totals and the datatable footer, on top of the summable
  computation fields. An unknown name raises `ImproperlyConfigured`.
- **Row limit in the database for list reports**: `run(request, params, max_rows=n)` builds at most `n` rows of
  a list report and counts and totals all rows in the database; `compact_response()` reports that `row_count`
  and those totals. The report builds every row when a totaled column is not a numeric database column or the
  view overrides `filter_results` or `format_row`.
- **Dynamic reports from a JSON spec**: `slick_reporting.dynamic_report.run_dynamic_report(spec, request,
  allowed_models=None, excluded_models=DEFAULT_EXCLUDED_MODELS, base_querysets=None)` runs an aggregate, time
  series, crosstab or list report from the keys of the LLM assistant config, after checking every model and
  field path against the user's view permission, `allowed_models` (`None` means every model the user may view)
  and `excluded_models` (default: the `auth` and `sessions` apps). A request with a user is required.
  `base_querysets={Model: queryset}` scopes the report model's rows and every relation the spec traverses;
  rows with an empty relation stay, and a reverse or many-to-many path into a scoped model is rejected.
  `DYNAMIC_REPORT_SPEC_SCHEMA` documents the spec;
  `describe_dynamic_report_models(request)` lists the usable models and fields. See the
  "Running Reports Without a Page" topic.
- **Time series column period**: each time series column in `get_columns_data()` and `compact_response()`
  carries `period`, its first and last included day (`__total__TS20260201`, "Total January 2026", has
  `{"start": "2026-01-01", "end": "2026-01-31"}`). Full-response names are unchanged; their `TS` suffix is the
  period's exclusive end date.
- **Compact column names**: `compact_response()` names a time series column after its period's first day
  (`__total__TS20260201` reads `__total__2026_01_01`), in `columns` and `totals`; `helpers.public_column_name()`
  gives that name. The full response, CSV, HTML and chart keys are unchanged.
- **Unknown model hint**: an unknown `report_model` in a dynamic spec names the closest model the user may use
  ("Unknown model 'cash.ClientPayment'; did you mean 'payment.ClientPayment'?").
- **Min and Max of a date or text field in a dynamic spec**: the column returns the date or text and carries
  its type (`date`, `datetime` or `text` in `compact_response()`); a cell without rows is empty. They raised
  `unsupported operand type(s) for -: 'datetime.date' and 'int'`. On any other non-numeric field they are
  refused by name ("Max needs a number, date or text field; 'client' is a ForeignKey.").
- **Named errors in a dynamic spec**: an unknown filter lookup has code `unknown_lookup` and lists the allowed
  lookups ("Unknown lookup 'like' in 'client__name__like'; use one of ..."); it read "'name' in
  'client__name__like' is not a relation." A lookup its field does not take (`client__contains` on a relation,
  `flag__year` on a text field) has code `invalid_lookup`. A relation value that matches no row, a `null` on a
  lookup other than `exact`, an integer outside the column's range, a `crosstab_ids` value of the wrong type, a
  `group_by` that is not a string and a time series running past the year 9999 each raise `ValidationError` on
  their spec key. `year`, `month` and `day` filters take 2 to 9998, 1 to 12 and 1 to 31. `group_by` takes a
  foreign key's column name (`client_id` groups as `client`).
- **Datatable number formatting** — numeric columns in the datatable can now be displayed
  with locale-aware thousands separators and configurable decimal places.
  Raw values are kept in the JSON response so DataTables sorting and footer summation
  are unaffected; formatting is display-only via a DataTables `render` callback.

  **Global default** — add to Django settings:

  ```python
  SLICK_REPORTING_SETTINGS = {
      "NUMBER_FORMAT": {
          "decimal_places": 2,  # digits after the decimal point
          "use_locale": True,  # use browser Intl.NumberFormat (recommended)
          "thousands_separator": ",",  # used only when use_locale=False
      }
  }
  ```

  **Per-field override** — passed to `ComputationField.create()` or set as a class
  attribute on a `ComputationField` subclass. Only the specified keys override the
  global; omitted keys are inherited:

  ```python
  # Integer quantity — no decimal places
  QuantityField = ComputationField.create(
      Sum, "quantity", name="qty", number_format={"decimal_places": 0}
  )

  # Subclass approach
  class RevenueField(ComputationField):
      calculation_method = Sum
      calculation_field = "value"
      name = "revenue"
      number_format = {"decimal_places": 2}
  ```

### Changed

- **The assistant reads only the models in ``LLM_CATALOG_MODELS``, with the user's view permission.** A report the
  language model plans now runs through ``run_dynamic_report``, which checks the model, every field path and relation
  and every filter against that list and the user's rights; ``auth`` and ``sessions`` models are never read.
  For a project that uses the assistant today:
  - ``LLM_CATALOG_MODELS`` is required; without it the ask endpoint answers that the assistant has no models. The
    old default read the models of an app called ``demo_app``.
  - A user needs the view (or change) permission on a model to ask about it; ``REPORT_VIEW_ACCESS_FUNCTION`` still
    applies first. A user who may view none of the listed models gets 403 before any request to the language model.
  - ``run_llm_report_config(config, request, allowed_models=None)`` and ``build_reporting_catalog(request,
    models=None)`` take the request; ``build_reporting_catalog`` no longer takes ``extra_models``.
  - The prompt lists only the listed models the user may view and their relations to each other.
  - A date-only ``end_date`` covers its whole day, a column that echoes a foreign key ``group_by`` (``product``) is
    dropped for the label column the report adds, and ``report_slug`` is ``dynamic_report``.
  - A failing language model answers 502 with one plain sentence; error responses no longer carry the model's raw
    text.
- **The answer stage reads each row under its column label** (``Sum value July 2026``, not ``value__sumTS20260801``),
  and its prompt asks for the main figure and at most three supporting figures copied from the rows. On the ten demo
  questions with reasoning off, right answers went from 7 of 10 to 9 of 10.
- **``OpenAICompatibleBackend``'s ``timeout`` bounds the whole reply**: a reply that trickles in past it raises
  ``TimeoutError``. Before, it bounded each socket read, and a reply sending a byte every few seconds never timed out.
- **``OPENROUTER_DEFAULT_MODEL`` is ``nvidia/nemotron-3.5-super-vl:free``.** The old default,
  ``nex-agi/nex-n2.5-mini:free``, is gone from OpenRouter. On the demo questions it got 10 of 10 right in 41 to 128
  seconds, and 9 of 10 in seconds with ``"extra_payload": {"reasoning": {"effort": "none"}}``.
- **Django 4.2 or later is required** (``install_requires`` said ``django>=2.2``; the classifiers and CI already
  start at 4.2). The CSV export uses ``django.utils.http.content_disposition_header()``, new in Django 4.2.
- **Dependencies**: `pytz` is no longer installed (nothing imports it). The TOON prompt serializer's
  `toon-format==1.1.0` is now the `toon` extra: `pip install "django-slick-reporting[toon]"`.
- **``ReportView`` passes ``start_date_field_name`` and ``end_date_field_name`` to the generator.** The form used them,
  but the generator filtered on ``date_field``, and a time series view that set only the two names raised
  ``ImproperlyConfigured``. A view that sets them now filters and computes on them, and its figures change.
- **A generator with ``start_date_field_name`` / ``end_date_field_name`` and no ``date_field`` filters its rows by
  date.** The computed columns already did; the rows were selected from the whole table.
- **The opening balance (``__fb__``, ``__balance__``) cuts on ``start_date_field_name``.** With a start field other than
  ``date_field`` it raised ``ValueError: Cannot use None as a query value``. A date filter with no ``<start field>__gte``
  lookup, such as ``date_filter = "overlap"``, now raises ``ImproperlyConfigured`` naming the lookup.
- **Exporting to PDF docs**: the export docs replace the placeholder ``export_pdf`` with a working
  WeasyPrint recipe, ``demo_proj/demo_app/pdf_export.py``, which the demo's Custom Export Report uses.
  WeasyPrint is a demo requirement only.
- **A dynamic report column without a title is named from its method and the field's verbose name, translated.**
  ``{"method": "Sum", "field": "value"}`` was headed "Sum value" in every language; it is now "Total value", and
  "إجمالي القيمة" for an Arabic reader. ``Count`` reads "Number of sales", ``Avg`` "Average", ``Min`` / ``Max``
  "Lowest" / "Highest" ("Earliest" / "Latest" on a date), and the relations of a path follow in brackets:
  "Total value (order)". The title is lazy and follows the language of each reader. This changes the table, chart,
  time series and crosstab headings of ``run_dynamic_report`` and of assistant answers whose plan gives no
  ``verbose_name``; a ``verbose_name`` in the spec still wins. Report classes written in Python, and
  ``ComputationField.create()``, keep "Sum value".

### Fixed

- **A crosstab report ignored the ``crosstab_ids`` set on its class** when the user selected no value in the filter
  form (``ReportView.get_crosstab_ids()``). It now falls back to the class's list.
- **A crosstab with ``crosstab_ids_custom_filters`` failed when the user selected a value** in the filter form, with
  ``ValueError: too many values to unpack``. The custom filters now decide the columns over any id list.
- **A crosstab over a foreign key that names its model as text failed** with ``TypeError: argument of type
  'NoneType' is not iterable``. Django leaves the key's ``to_fields`` empty for ``ForeignKey("Client")``,
  ``ForeignKey("app.Model")`` and ``ForeignKey(settings.AUTH_USER_MODEL)``; the form now reads the column from the
  key's target field.

- **A report grouped by a relation with a ``to_field`` showed 0 in every computed column.** The rows were looked up
  by the related record's primary key while the values were grouped by the ``to_field`` value. They are now looked up
  by the key the relation points to.

- **A monthly or yearly period that does not start on the 1st is named by its dates.** Each period starts on the day
  of the month the report starts on, and its column was named after the month it starts in: a monthly report from
  27 December 2025 to 26 December 2026 showed "December 2025" to "November 2026", the last column holding
  27 November to 26 December. That period now reads "27 Nov 2026 to 26 Dec 2026" ("من 27 نوفمبر 2026 إلى 26 ديسمبر
  2026" in Arabic). A period starting on the 1st (1 January for ``annually``) keeps the month's (year's) name, also
  when the report's end cuts it. ``annually`` periods starting on 1 January read "2026", where they read
  "2026/01/01 - 2027/01/01". Periods and values are unchanged; a ``get_time_series_field_verbose_name`` override
  keeps its result.
- **A balance in a time series reads the records before the report once.** Every period of a ``__balance__`` or
  ``__balance_quantity__`` time series column read its opening balance from all records before its own start: a daily
  balance over a year ran 365 of these queries per side. The first period still reads it; each later period adds the
  movements of the period before. On 1,000,000 invented sales rows of 50 clients (PostgreSQL 17), a daily balance per
  client over 2026 (365 periods) takes 0.8 s and 733 queries, down from 29.5 s and 1,461 queries, and the response is
  the same byte for byte. A period that does not start where the one before ends, a filter per column, a ``distinct()``
  or grouped queryset, and a field with its own ``prepare``, ``init_preparation``, ``apply_aggregation`` or
  ``get_queryset`` read their own opening balance as before. The docs section "The balance in a time series" lists
  every case.
- **A crosstab on a traversing field shows its relation's filter once** (#117). A report with
  ``crosstab_field = "status__description"`` showed a "Description" selector and a "Status" filter, which filtered
  the rows before the pivot. The form now leaves the ``status_id`` filter out, unless the report is grouped by
  ``status``.
- **A crosstab on a traversing relation (``client__contact``) showed no results.** Its form had no selector and the
  results request failed with ``AttributeError``. The form now shows the ``contact_id`` selector.
- **Every word the package prints reads in Arabic and German.** The catalogues lacked "Print", "Share", "Copied!",
  the period line ("From %(start)s to %(end)s", "As of", "All time") and "Week". Highcharts showed its default value
  axis title "Values", the ApexCharts toolbar its English menu and zoom titles ("Download SVG", "Zoom In"...), and a
  failed chart "Chart could not be loaded". These words live in ``MESSAGES`` only (new keys ``percent``, ``values``,
  ``no_data``, ``chart_error``, ``chart_menu``, ``download_svg``, ``download_png``, ``download_csv``, ``zoom_in``,
  ``zoom_out``, ``selection_zoom``, ``pan``, ``reset_zoom``) and the JavaScript reads them from the page's settings.
  The Highcharts and Chart.js wrappers lose their English ``messages`` literals, and Highcharts reads ``no_data``
  (was ``noData``); ``$.slick_reporting.highcharts.defaults.messages`` still overrides the setting. The stacked
  tooltip formatter reads ``percent`` and ``total`` (it called a missing ``String.prototype.format``). A project
  ``MESSAGES`` dict now sets only the keys it names, like ``NUMBER_FORMAT``. ``DATATABLE_LANGUAGE`` defaults to
  DataTables' words, translated ("Search:", "Show _MENU_ entries", "Previous", "Next"...); a project value still
  replaces it whole, and a language set in JS on ``$.slick_reporting.datatable.defaults.datatableOptions`` before
  the page loads is kept.
- **A dashboard widget's period line sits under its title.** In a theme whose card header is a flex row (Tabler)
  the line ran into the title ("Product SalesFrom 2026-01-01 to 2026-12-25"). ``widget_template.html`` and
  ``report.html`` put the title and the line in one block.
- **The default report dates are aware under ``USE_TZ``.** A report run without dates (an ajax or csv request, a
  direct ``ReportGenerator``) filtered on naive datetimes and Django warned ``received a naive datetime while time zone
  support is active``. ``app_settings.report_datetime()`` now gives ``get_start_date()``, ``get_end_date()`` and the
  generator's dates in the current time zone under ``USE_TZ`` and naive without it; a project default may be naive,
  aware (moved into the current time zone), a callable or a lazy datetime, and the page's settings carry it.
  "Today" is the current time zone's day, not the server's. A time series report given a start date and no end
  date no longer fails with ``can't compare offset-naive and offset-aware datetimes``. The figures are the same: a report on sales at midnight and at 23:59 gives the same rows in
  ``Africa/Cairo`` and ``UTC``, with ``USE_TZ`` on and off.
- **A CSV export saves under the report's title in the browser, in any language.** The title went into the
  ``Content-Disposition`` header as it was: Django MIME-encoded a header holding an Arabic title and the browser saved
  ``download.csv``, and ``ExportToCSV`` left the name unquoted (``Sales; Q1`` saved as ``Sales``). ``ExportToCSV`` and
  ``ExportToStreamingCSV`` now build the header in ``ExportToCSV.get_content_disposition()`` with Django's
  ``content_disposition_header()``: ``filename*=utf-8''...`` for a non-ASCII title, a quoted ``filename`` otherwise.
- **A filter on a foreign key to a multi-table child model accepts the chosen record.** The form field compared the
  submitted id with the text of the parent record (the parent link ``client_ptr`` is a relation) and refused every choice with
  "Select a valid choice". ``report_form_factory`` now sets ``to_field_name`` to the key's column.
- **A wide report table scrolls inside its card, the page does not scroll sideways.** On a dashboard or a report page
  a table wider than its card pushed past the card and the whole page scrolled (164 px on a 1440 px dashboard).
  ``slick_reporting.datatable.js`` now puts the table in a scroll box on screen, for every theme and in right-to-left
  pages. A printed report keeps the same columns, and a table narrower than the page fills its width. With DataTables'
  own ``scrollX`` or ``scrollY`` its scroll box is used, and in a CSS grid or an auto ``.col`` column that box no
  longer widens the card.
- **The table's total row shows the translated "Total" label.** The front end read ``MESSAGES["TOTAL_LABEL"]``
  while the setting key is ``total``, and the datatable copied its label before the settings loaded. The footer read
  "Total" in every language. It now shows ``MESSAGES["total"]`` in the active language. A ``MESSAGES`` dict that
  sets ``TOTAL_LABEL`` keeps that label, and ``$.slick_reporting.datatable.defaults.messages.total`` set in JS still
  wins.
- **Report dates show in the active time zone on screen and in CSV.** The JSON response formatted an aware
  datetime in UTC (a midnight row in Cairo read "22:00" of the day before), and the CSV wrote each value with its own
  UTC offset. Both now write ``YYYY-MM-DD HH:MM`` in the active time zone through
  ``views.format_datetime(value, tz=None)``. Each response looks up the active time zone once and passes it as ``tz``.
- **The table's total row adds columns with empty cells.** A summable column holding ``None`` in any row totaled to
  ``NaN`` and showed a blank total (a debit/credit statement left both totals blank). Empty cells now count as 0.
- **The form's default start and end dates follow the clock** (#101). They were computed once when
  ``slick_reporting.app_settings`` was imported, and a server process started before midnight still defaulted the
  report to the day it started and left out rows dated today. A value a project sets in
  ``SLICK_REPORTING_DEFAULT_START_DATE`` / ``SLICK_REPORTING_DEFAULT_END_DATE`` or ``SLICK_REPORTING_SETTINGS`` stays
  fixed.
- **Report rows use the same date window as the computed figures.** Group-by and list reports selected rows
  with ``start < date <= end`` and the precomputed crosstab with ``start <= date <= end``, while computation
  fields summed ``start <= date < end``. Every filter now uses one window. A group whose only row is dated
  exactly ``start_date`` now appears with its total (it was dropped).
- **The end date is inclusive to the second it shows.** The form's end date defaults to the end of today
  (23:59:59, was now); a date typed without a time becomes 23:59:59 of that day; a typed time is kept. A ``date``
  passed as ``end_date`` covers that whole day, a ``datetime`` covers up to and including that second. A report
  from 2020-01-01 to 2020-12-31 now includes rows dated 2020-12-31.
- **The last time series period stops at the report end date.** A monthly series from January 1 to December 15
  built a December 1 to January 1 period and summed rows after the end date; the periods now sum to ``__total__``.
- **A time series ending exactly on a period boundary has no extra one-second period.** A monthly series from
  2024-01-01 to ``datetime(2024, 4, 1)`` built a fourth period for the single second 2024-04-01 00:00:00, named
  ``__total__TS20240401`` like March, and its 0 replaced March's figure. That second now belongs to the last real
  period, for every generated pattern and for time series crosstab columns.
- **Time series columns have unique names when the end date has a time on a period boundary day.** A daily series
  ending ``datetime(2020, 1, 5, 15, 0)`` named the January 4 and the partial January 5 periods both
  ``__total__TS20200105``, and the second replaced the first. A period that ends on the same day as the period before
  it is now named to the second (``__total__TS20200105150001``); every other column keeps its ``%Y%m%d`` name.
- **List reports apply ``q_filters``** (``ListViewReportGenerator`` ignored them).
- **Generator method columns on list reports** are called as ``method(obj, row)``; they raised
  ``TypeError`` before.
- **Empty ``doc_type_minus_list`` / ``doc_type_plus_list`` no longer run that side unfiltered**: with
  one list set and the other empty, the empty side ran over every row (an expense total with only a
  plus list returned 0 because every row also counted as credit). An empty side now contributes 0.
  Fields with neither list set are unchanged.
- **``__total__`` no longer runs unused ``__debit__`` and ``__credit__`` queries.** ``TotalReportField``
  declared both as ``requires`` but computes its own sum; a crosstab of ``__total__`` over 3 columns
  drops from 10 queries to 4.
- **``ReportView`` no longer fetches every ``report_model`` row on each request.**
  ``get_report_generator`` evaluated the queryset with ``queryset or self.get_queryset()``; it now
  checks ``queryset is None``. With both fixes a monthly time-series view request drops from 17
  queries to 10.
- **Debit/credit balance** (`ComputationField.resolve`): `debit_value or 0 - credit_value or 0` ignored the credit side because of operator precedence; it is now `(debit_value or 0) - (credit_value or 0)`, so `__total__` and `__balance__` subtract credit values.
- **The wheel no longer installs a top-level ``tests`` package.** ``setup.cfg`` now excludes ``tests``
  and ``demo_proj`` from ``packages``, and ``slick_reporting.llm.evaluator`` looks up its fixture
  models through the app registry and no longer imports ``tests.models``.
- **``ReportGenerator.field_registry_class`` is now used**: string columns in ``columns``,
  ``time_series_columns`` and ``crosstab_columns`` resolve through it. Before, the attribute was
  documented but every lookup went to the global ``field_registry``.
- **An error inside an export method now propagates.** ``ReportView.get`` caught every ``AttributeError``
  around the ``export_<format>`` call: a bug in a project's exporter returned the report page with
  status 200. An ``_export`` value with no callable ``export_<value>`` still renders the page, and
  ``?_export=actions`` no longer raises ``TypeError``.

- A dynamic `group_by` report starts its rows with the group's label column when `columns` lacks it:
  the `group_by` value, else the related model's `name`, else `group_label` (its `str()`). The rows had no
  label.
- A dynamic report crosstab without `crosstab_ids` pivots on every value of `crosstab_field` in the filtered
  data, up to 50 (code `too_many_ids` above). It returned no crosstab columns. Crosstab column labels on a
  relation read the related object's `str()` ("Sales Client 1"), not its id ("Sales client 1").
- `ListReportView` applies the requested date range. It used the default window whatever dates the
  form held, and `ListViewReportGenerator` dropped rows dated exactly on the start date.
- Time-series and crosstab column metadata was missing the ``type`` key, which would
  silently prevent number formatting from applying to those column types.


### Deprecated

- **``ReportGenerator(show_empty_records=...)``** has had no effect and now emits a
  ``DeprecationWarning``. The argument will be removed in the next release.
- **``slick_reporting.helpers.get_calculation_annotation()``** works as in 1.5.1 and emits a ``DeprecationWarning``.
  It will be removed in 2.0. Use the aggregate's ``default_alias``: ``Sum("value").default_alias`` is
  ``"value__sum"``.

### Removed

- The unused ``ReportGenerator`` attributes ``_prepared_results`` and ``existing_dependencies``.
- ``ReportGenerator.get_primary_key_name()``, which has no caller: a group row is looked up by the field its relation
  points to.


## [1.5.1] - 2026-11-18


### Fixed

- **Escape report table output** (cells, headers, footers and chart tooltips).
- **Assistant label-to-id resolution narrowed to pk lookups** — the assistant resolved a
  human-readable label to a primary key for any filter on a relation, so a lookup on a relation's
  concrete field (e.g. ``product__name``) compared a text field against an integer id and silently
  emptied the report. Resolution now applies only to pk-targeting lookups (``product``,
  ``product_id``, ``product__id__in``, ...); other lookups keep their string value.
- **Assistant ``__in`` filters accept a single value** — plain-text plans parse
  ``product_id__in=Product 1`` to a single scalar, which raised a database error; the value is now
  wrapped into a list.

### Added

- **LLM data-format evaluation harness** (development tooling) — compares JSON, plain-text and TOON
  serialization of prompt data on token usage, plan/answer correctness and latency
  (``python run_benchmark.py``; evidence artifacts under ``eval_evidence/``). No production default
  changed.

## [1.5.0] - 2026-10-10

### New Features

- **Natural-language "Ask the data" assistant** (`slick_reporting.llm`) — users post a plain-English
  business question; the assistant plans a report configuration with an LLM, executes it with the
  reporting engine, and answers with reasoning and data-backed proofs. Ships with a pluggable backend
  interface: ``OpenRouterBackend`` (hosted `OpenRouter <https://openrouter.ai>`_ models, including
  free-tier ones; API key read from the ``OPENROUTER_API_KEY`` environment variable) and
  ``OpenAICompatibleBackend`` (any OpenAI-compatible endpoint, e.g. OpenAI, Groq, or a local llama.cpp
  server via ``base_url``). Backend options support ``api_url``/``base_url``, ``api_key``/``api_key_env``,
  ``model``, ``temperature``, ``max_tokens``, ``timeout``, ``extra_headers``, ``extra_payload`` (e.g.
  OpenRouter reasoning controls) and the llama.cpp ``enable_thinking``/``reasoning_budget`` switches.
  If no backend is configured it is auto-detected from the environment. Planning and answering can
  exchange JSON (default) or structured plain text for smaller/local models
  (``LLM_PLAIN_TEXT_RESPONSE``). Includes an ``evaluate_llm`` management command in the demo project
  to benchmark models against a set of questions. See :doc:`topics/llm_assistant`.
- **Effective date window on report widgets** — widgets and report pages now display the date window the
  report actually covers: ``From <start> to <end>`` when both dates are set, ``As of <end>`` for open-ended
  (financial-style) reports with only an end date, and ``All time`` when the report is not date-filtered.
  Exposed as ``metadata.date_window`` in the report response and rendered by the report loader.

### Breaking Changes

- **Columnar JSON report response** — the AJAX/JSON report response now delivers ``data`` in a columnar
  shape: a dictionary mapping each column name to a list of values (one per row), instead of a list of
  row objects repeating every column key. Applies to all report types (group-by, time-series, crosstab
  and list reports) and makes the payload more compact. ``columns``, ``metadata`` and ``chart_settings``
  are unchanged, as are the row-oriented Python APIs (``get_report_data()``, ``format_row()``,
  ``filter_results()``). The bundled front end (table rendering and the Highcharts / Chart.js engines)
  was updated to match. If you consume the JSON response directly (custom JS or custom export actions),
  update your code; ``ReportGenerator.columns_to_rows(data, column_names)`` rebuilds the row-oriented
  list of dictionaries.

### Fixes

- **"Ask the data" answer polish** — the raw response block is now theme-aware (readable on light and dark
  sections) and collapsed under a ``View raw response`` details toggle; the answer's supporting report
  renders inside the widget (new ``$.slick_reporting.loadReport`` helper).

## [1.4.0] - 2026-05-01

### New Features

- **Dynamic Model support** — generate reports from any database table without defining a Django model.
  New ``get_dynamic_model(table_name, database, schema)`` utility introspects a live table and returns a
  fully usable (unmanaged) Django model. Supports 20+ field types and PostgreSQL schemas
  (``schema`` parameter generates ``"schema"."table_name"`` as the db table).
  Models are cached after first introspection.
- **``table_name`` attribute on ``ReportGenerator`` and ``ReportView``** — shorthand for using a dynamic model.
  Setting ``table_name = "my_table"`` is equivalent to setting ``report_model = get_dynamic_model("my_table")``.
  Column validation is deferred to request time for ``table_name``-based views so imports do not trigger
  database access.
- **Pre-computed crosstab reports** — new ``crosstab_precomputed = True`` flag on ``ReportGenerator``
  switches from live aggregation to reading existing column values and pivoting them.
  Use ``crosstab_columns`` to name the value columns and ``crosstab_field`` to identify the pivot field.
  Distinct values for ``crosstab_field`` are auto-discovered from the database if ``crosstab_ids`` is not set.
  Intended for materialized views, data-warehouse fact tables, and pre-aggregated ETL outputs.
- **Print / HTML export** — new ``PrintHTMLExport`` class renders a clean, RTL-aware, print-ready HTML
  page and triggers ``window.print()`` automatically. Enabled by default on all ``ReportView`` subclasses
  via the new ``print_export_class`` attribute. The print export button opens in a new browser tab.
  Templates are split into ``print_report.html``, ``print_report_header.html``, ``print_report_footer.html``,
  and ``print_report_controls.html`` for easy overriding.
- **Arabic (ar) and German (de) translations** added.

### Improvements

- **Static asset path resolution** — template tags now consistently apply Django's ``static()`` to any
  relative URL in settings (jQuery URL, chart engine JS files, Font Awesome CSS URL). The
  ``slick_reporting_settings`` JSON block written to the page also contains fully resolved static URLs,
  ensuring correct paths with ``ManifestStaticFilesStorage`` or CDN-backed storages.
- **Export action metadata** — ``get_export_actions()`` now includes a ``new_window`` flag per action;
  the JS export handler opens a new tab when the flag is set, used by the print export.
- **Report form extracted** — the filter form markup is now in its own ``report_form.html`` template
  (included by ``report.html``) making it easier to override just the form section.
- **Select2 removed from core assets** — Select2 was a demo-only dependency that made it into the default
  ``SLICK_REPORTING_SETTINGS["MEDIA"]`` JS/CSS lists and was auto-initialised in ``report_loader.js``.
  It is now removed from the library defaults; demo project configures it separately.
- **``fkeys_filter_func_hook``** — new static method on ``ReportViewBase`` that receives the dict of
  detected foreign-key fields before the filter form is built. Override it to exclude or rename fields
  (e.g. remove internal FK columns such as ``polymorphic_ctype_id``).
- **Chart error recovery** — chart rendering errors are now caught in ``report_loader.js`` and displayed
  as an inline message instead of silently breaking the rest of the page.

### Bug Fixes

- Fix ``crosstab_compute_remainder`` class-level attribute being ignored; the value was always read from
  the request instead of falling back to the class default.

### Chart Engine Fixes

- Update Highcharts wrapper to use the modern ``Highcharts.chart()`` API (v11+), replacing the removed
  jQuery plugin syntax. Switch default Highcharts CDN to jsDelivr (``cdn.jsdelivr.net/npm/highcharts@11``).
- Fix Chart.js wrapper: corrected inverted ``is_time_series`` check; update to Chart.js v3/v4 API
  (``plugins.title``, ``plugins.tooltip``, ``scales.y`` / ``scales.x``).
- Add crosstab support to the Chart.js wrapper.
- Fix Chart.js ``area`` chart type to render as ``line`` with ``fill: true``.
- Fix Chart.js pie chart on time-series reports: automatically enables ``plot_total``.
- Fix Chart.js pie chart sizing with ``aspectRatio: 2``.
- Fix Chart.js chart cache key to include the element xpath, preventing chart destruction when
  the same report appears multiple times on a dashboard.

## [1.3.1] - 2024-06-16
- Fix issue with Line Chart on highcharts engine
- Reintroduce the stacking option on highcharts engine.
- Fix issue with having different version of the same chart on the same page.
- Enhanced the demo dashboard to show more capabilities regarding the charts.

## [1.3.0] - 2023-11-08
- Implement Slick reporting media override feature + docs
- Add `Integrating reports into your Admin site` section to the docs
- Group by and crosstab reports do not need date_field set anymore. Only time series do.
- Fix in FirstBalance Computation field if no date is supplied
- Add `REPORT_VIEW_ACCESS_FUNCTION` to control access to the report view


## [1.2.0] - 2023-10-10
- Add ``get_slick_reporting_media`` and ``get_charts_media`` templatetags
- Add `get_group_by_custom_querysets` hook to ReportView
- Enhance and document adding export options and customizing the builtin export to csv button
- Enhance and document adding custom buttons to the report page
- Enhance and document adding a new chart engine
- Fix in SlickReportingListView
- Move all css and js resources to be handled by `Media` governed by `settings.SLICK_REPORTING_SETTINGS`

 
## [1.1.1] - 2023-09-25
- Change settings to be a dict , adding support JQUERY_URL and FONT AWESOME customization #79 & #81
- Fix issue with chartjs not being loaded  #80
- Remove `SLICK_REPORTING_FORM_MEDIA`

## [1.1.0] -
- Breaking: changed ``report_title_context_key`` default value to `report_title`
- Breaking: Renamed simple_report.html to report.html
- Breaking: Renamed ``SlickReportField`` to ``ComputationField``. SlickReportField will continue to work till next release.
- Revised and renamed js files
- Add dashboard capabilities.
- Added auto_load option to ReportView
- Unified report loading to use the report loader
- Fix issue with group_by_custom_queryset with time series
- Fix issue with No group by report 
- Fix issue with traversing fields not showing up on ListViewReport
- Fix issue with date filter not being respected in ListViewReport

## [1.0.2] - 2023-08-31
- Add a demo project for exploration and also containing all documentation code for proofing.
- Revise and Enhancing Tutorial , Group by and Time series documentation.
- Fix issue with error on dev console on report page due to resources duplication
- Fix issue with Custom querysets not being correctly connected in the view
- Fix issue with time series custom dates
- Fix issue with Crosstab on traversing fields


## [1.0.1] - 2023-07-03

- Added missing js files ported from erp_framework package. 
- Document the need for "crispy_bootstrap4" in the docs and add it as a dependency in the setup.

## [1.0.0] - 2023-07-03

- Added crosstab_ids_custom_filters to allow custom filters on crosstab ids
- Added ``group_by_custom_querysets`` to allow custom querysets as group 
- Added ability to have crosstab report in a time series report
- Enhanced Docs content and structure.

## [0.9.0] - 2023-06-07

- Deprecated ``form_factory`` in favor of ``forms``, to be removed next version.
- Deprecated `crosstab_model` in favor of ``crosstab_field``, to be removed next version.
- Deprecated ``slick_reporting.view.SlickReportView`` and ``slick_reporting.view.SlickReportViewBase`` in favor of ``slick_reporting.view.ReportView`` and ``slick_reporting.view.BaseReportView``, to be removed next version.
- Allowed cross tab on fields other than ForeignKey
- Added support for start_date_field_name and end_date_field_name
- Added support to crosstab on traversing fields
- Added support for document types / debit and credit calculations
- Added support for ordering via ``ReportView.default_order_by`` and/or passing the parameter ``order_by`` to the view
- Added return of Ajax response in case of error and request is Ajax
- Made it easy override to the search form. Create you own form and subclass BaseReportForm and implement the mandatory method(s).
- Consolidated the needed resources in ``slick_reporting/js_resource.html`` template, so to use your own template you just need to include it.
- Fixed an issue with report fields not respecting the queryset on the ReportView.
- Fixed an issue if a foreign key have a custom `to_field` set either in ``group_by`` and/or `crosstab_field` .
- Enhancing and adding to the documentation.
- Black format the code and the documentation


## [0.8.0]

- Breaking: [Only if you use Crosstab reports] renamed crosstab_compute_reminder to crosstab_compute_remainder
- Breaking : [Only if you set the templates statics by hand] renamed slick_reporting to ra.hightchart.js and ra.chartjs.js to 
  erp_framework.highchart.js and erp_framework.chartjs.js respectively
- Fix an issue with Crosstab when there crosstab_compute_remainder = False

## [0.7.0]

- Added SlickReportingListView: a Report Class to display content of the model (like a ModelAdmin ChangeList)
- Added `show_time_series_selector` capability to SlickReportView allowing User to change the time series pattern from
  the UI.
- Added ability to export to CSV from UI, using `ExportToStreamingCSV` & `ExportToCSV`
- Now you can have a custom column defined on the SlickReportView (and not needing to customise the report generator).
- You don't need to set date_field if you don't have calculations on the report
- Easier customization of the crispy form layout
- Enhance weekly time series default column name
- Add `Chart` data class to hold chart data

## [0.6.8]

- Add report_title to context
- Enhance SearchForm to be easier to override. Still needs more enhancements.

## [0.6.7]

- Fix issue with `ReportField` when it has a `requires` in time series and crosstab reports

## [0.6.6]

- Now a method on a generator can be effectively used as column
- Use correct model when traversing on group by

## [0.6.5]

- Fix Issue with group_by field pointing to model with custom primary key Issue #58

## [0.6.4]

- Fix highchart cache to target the specific chart
- Added initial and required to report_form_factory
- Added base_q_filters and base_kwargs_filters to SlickReportField to control the base queryset
- Add ability to customize ReportField on the fly
- Adds `prevent_group_by` option to SlickReportField Will prevent group by calculation for this specific field, serves
  when you want to compute overall results.
- Support reference to SlickReportField class directly in `requires` instead of its "registered" name.
- Adds PercentageToBalance report field

## [0.6.3]

- Change the deprecated in Django 4 `request.is_ajax` .

## [0.6.2]

- Fix an issue with time series calculating first day of the month to be of the previous month #46

## [0.6.1]

- Fix Django 4 compatibility (@squio)

## [0.6.0]

- Breaking [ONLY] if you have overridden ReportView.get_report_results()
- Moved the collecting of total report data to the report generator to make easier low level usage.
- Fixed an issue with Charts.js `get_row_data`
- Added ChartsOption 'time_series_support',in both chart.js and highcharts
- Fixed `SlickReportField.create` to use the issuing class not the vanilla one.

## [0.5.8]

- Fix compatibility with Django 3.2

## [0.5.7]

- Add ability to refer to related fields in a group by report(@jrutila)

## [0.5.6]

- Add exclude_field to report_form_factory (@gr4n0t4)
- Added support for group by Many To Many field (@gr4n0t4)

## [0.5.5]

- Add datepicker initialization function call (@squio)
- Fixed an issue with default dates not being functional.

## [0.5.4]

- Added missing prefix on integrity hash (@squio)

## [0.5.3]

- Enhanced Field prepare flow
- Add traversing for group_by
- Allowed tests to run specific tests instead of the whole suit
- Enhanced templates structure for easier override/customization

## [0.5.2]

- Enhanced Time Series Plot total HighChart by accenting the categories
- Enhanced the default verbose names of time series.
- Expanding test coverage

## [0.5.1]

- Allow for time series to operate on a non-group by report
- Allow setting time series custom dates on ReportGenerator attr and init
- Fix a bug with setting the queryset (but not the report model) on SlickReportView
- Fixed an issue if GenericForeignKey is on the report model
- Fixed an issue with Time series annual pattern

## [0.5.0] - 2020-12-11

- Created the demo site https://django-slick-reporting.com/
- Add support to group by date field
- Add `format_row` hook to SlickReportingView
- Add support for several chart engine per same report
- Add `SLICK_REPORTING_FORM_MEDIA` &`SLICK_REPORTING_DEFAULT_CHARTS_ENGINE` setting.
- Documenting SlickReportView response structure.
- Fix issue with special column names `__time_series__` and `__crosstab__`
- Fix issue with Crosstab reminder option.

## [0.4.2] - 2020-11-29

- Properly initialize Datepicker (#12 @squio)
- Use previous date-range for initialization if it exists

## [0.4.1] - 2020-11-26

- Bring back calculateTotalOnObjectArray (#11)
- Bypassing default ordering by when generating the report (#10)
- Fix in dates in template and view

## [0.4.0] - 2020-11-24 [BREAKING]

- Renamed `SampleReportView` to `SlickReportView`
- Renamed `BaseReportField` to `SlickReportField`
- Added `SlickReportViewBase` leaving sanity checks for the `SlickReportView`

## [0.3.0] - 2020-11-23

- Add Sanity checks against incorrect entries in columns or date_field
- Add support to create ReportField on the fly in all report types
- Enhance exception verbosity.
- Removed `doc_date` field reference .

## [0.2.9] - 2020-10-22

### Updated

- Fixed an issue getting a db field verbose column name
- Fixed an issue with the report demo page's filter button not working correctly.

## [0.2.8] - 2020-10-05

### Updated

- Fixed an error with ManyToOne Relation not being able to get its verbose name (@mswastik)

## [0.2.7] - 2020-07-24

### Updates

- Bring back crosstab capability
- Rename `quan` to the more verbose `quantity`
- Minor enhancements around templates

## [0.2.6] - 2020-06-06

### Added

- Adds `is_summable` option for ReportFields, and pass it to response
- Add option to override a report fields while registering it.
- Test ajax Request

### Updates and fixes

- Fix a bug with time series adding one extra period.
- Fix a bug with Crosstab data not passed to `report_form_factory`
- Enhance Time series default column verbose name
- testing: brought back ReportField after unregister test
- Fix Pypi package not including statics.

## [0.2.5] - 2020-06-04

### Added

- Crosstab support
- Chart title defaults to report_title
- Enhance fields naming

## [0.2.4] - 2020-05-27

### Added

- Fix a naming issue with license (@iLoveTux)

## [0.2.3] - 2020-05-13

### Added

- Ability to create a ReportField on the fly.
- Document SLICK_REPORTING_DEFAULT_START_DATE & SLICK_REPORTING_DEFAULT_START_DATE settings
- Test Report Field Registry
- Lift the assumption that a Report field name should start and end with "__". This is only a convention now.

## [0.2.2] - 2020-04-26

- Port Charting from [Ra Framework](https://github.com/ra-systems/RA)
- Enhance ReportView HTML response

## [0.0.1] - 2020-04-24

### Added

- Ported from [Ra Framework](https://github.com/ra-systems/RA) 

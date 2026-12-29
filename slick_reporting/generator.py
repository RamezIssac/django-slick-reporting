import contextlib
import datetime
import logging
import warnings
from dataclasses import dataclass
from decimal import Decimal
from inspect import isclass

from dateutil.relativedelta import relativedelta
from django.core.exceptions import FieldDoesNotExist, ImproperlyConfigured
from django.db.models import CharField, DecimalField, F, ForeignKey, Q, Sum, TextField, Transform
from django.utils.translation import gettext as _

from . import app_settings
from .app_settings import SLICK_REPORTING_DEFAULT_CHARTS_ENGINE
from .fields import ComputationField
from .helpers import get_field_from_query_text, normalize_column_type
from .registry import field_registry

logger = logging.getLogger(__name__)

TIME_SERIES_DELTAS = {
    "daily": datetime.timedelta(days=1),
    "weekly": relativedelta(weeks=1),
    "bi-weekly": relativedelta(weeks=2),
    "monthly": relativedelta(months=1),
    "quarterly": relativedelta(months=3),
    "semiannually": relativedelta(months=6),
    "annually": relativedelta(years=1),
}
"""The period length of each built-in time_series_pattern ("custom" reads time_series_custom_dates)."""


class EmptyAsNull(Transform):
    """A text column whose empty text reads as NULL, as the lookup ``country__slick_empty_as_null``."""

    lookup_name = "slick_empty_as_null"
    function = "NULLIF"
    template = "%(function)s(%(expressions)s, '')"


TEXT_FIELDS = (CharField, TextField)
for text_field in TEXT_FIELDS:
    text_field.register_lookup(EmptyAsNull)


@dataclass
class Chart:
    title: str
    type: str
    data_source: list
    title_source: list
    plot_total: bool = False
    stacking: bool = False
    engine: str = ""
    entryPoint: str = ""
    COLUMN = "column"
    LINE = "line"
    PIE = "pie"
    BAR = "bar"
    AREA = "area"

    def to_dict(self):
        return {
            "title": self.title,
            "type": self.type,
            "data_source": self.data_source,
            "title_source": self.title_source,
            "plot_total": self.plot_total,
            "engine": self.engine,
            "entryPoint": self.entryPoint,
            "stacking": self.stacking,
        }


class ReportGeneratorAPI:
    report_model = None
    """The main model where data is """

    table_name = ""
    """If set, a dynamic model will be created from this database table name"""

    queryset = None
    """If set, the report will use this queryset instead of the report_model"""

    """
    Class to generate a Json Object containing report data.
    """
    date_field = ""
    """Main date field to use whenever date filter is needed"""

    start_date_field_name = None
    """If set, the report will use this field to filter the start date, default to date_field"""

    end_date_field_name = None
    """If set, the report will use this field to filter the end date, default to date_field"""

    date_filter = "containment"
    """How the start and end date fields select a record: "containment" counts it in a period only when it starts and
    ends inside it, "overlap" counts it in every period it is active (an empty end date means it still runs)."""

    print_flag = None

    group_by = None
    """The field to group by, or a list of fields to group on each combination of their values.
    With a list, database columns are report model paths that start at a group field (`client__name`).
    If not set, the report is expected to be a sub version of the report model."""

    empty_group_row = False
    """With a ``group_by``, True adds a last row for the records without a value in the group field (null or an
    empty text), named by the ``empty_values`` message. A text adds that row under the text."""

    group_by_custom_querysets = None
    """A List of querysets representing different group by options"""
    group_by_custom_querysets_column_verbose_name = None

    columns = None
    """A list of column names.
    Columns names can be 

    1. A Computation Field

    2. If group_by is set, then any field on the group_by model

    3. If group_by is not set, then any field name on the report_model / queryset

    4. A callable on the generator

    5. Special __time_series__, and __crosstab__ 
       Those can be use to control the position of the time series inside the columns, defaults it's appended at the end

       Example:
       columns = ['product_id', '__time_series__', 'col_b']
       Same is true with __crosstab__ 

    You can customize aspects of the column by adding it as a tuple like this 
        ('field_name', dict(verbose_name=_('My Enhanced Verbose_name'))


     """

    time_series_pattern = ""
    """
    If set the Report will compute a time series.

    Possible options are: daily, weekly, semimonthly, monthly, quarterly, semiannually, annually and custom.

    if `custom` is set, you'd need to override  `get_custom_time_series_dates`
    """
    time_series_columns = None
    """
    a list of Calculation Field names which will be included in the series calculation.
     Example: ['__total__', '__total_quantity__'] with compute those 2 fields for all the series

    """

    time_series_custom_dates = None
    """
    Used with `time_series_pattern` set to 'custom'
    It's a list of tuple, each tuple represent start date & end date
    Example: [ (start_date_1, end_date_1), (start_date_2, end_date_2), ....]
    """

    crosstab_model = None  # deprecated

    crosstab_field = None
    """
    If set, a cross tab over this model selected ids (via `crosstab_ids`)  
    """

    crosstab_columns = None
    """The computation fields which will be computed for each crosstab-ed ids """

    crosstab_ids = None
    """A list is the ids to create a crosstab report on"""

    crosstab_ids_custom_filters = None

    crosstab_compute_remainder = True
    """Include an an extra crosstab_columns for the outer group ( ie: all expects those `crosstab_ids`) """

    limit_records = None
    """Serves are a main limit to  the returned data of the report_model.
    Can be beneficial if the results may be huge.
    """
    swap_sign = False

    total_columns = None
    """Names of the columns to total over all rows, on top of the summable computation fields.
    Use it for list report columns such as ``["value"]``; a total-column name that is not a report column raises."""

    crosstab_precomputed = False
    """If True, crosstab reads pre-computed values from the database instead of aggregating raw data.
    In this mode, crosstab_columns should be a list of DB column name strings (not ComputationField classes)."""


class ReportGenerator(ReportGeneratorAPI):
    """
    The main class responsible generating the report and managing the flow
    """

    field_registry_class = field_registry
    """The registry used to resolve string column names to computation fields.
    It only needs a `get_field_by_name(name)` method returning a ComputationField class."""

    _empty_group_record = None
    """The `empty_group_row` row of the last `get_report_data()`, None when it has none."""

    def __init__(
        self,
        report_model=None,
        main_queryset=None,
        start_date=None,
        end_date=None,
        date_field=None,
        q_filters=None,
        kwargs_filters=None,
        group_by=None,
        group_by_custom_querysets=None,
        group_by_custom_querysets_column_verbose_name=None,
        columns=None,
        time_series_pattern=None,
        time_series_columns=None,
        time_series_custom_dates=None,
        crosstab_field=None,
        crosstab_columns=None,
        crosstab_ids=None,
        crosstab_ids_custom_filters=None,
        crosstab_compute_remainder=None,
        crosstab_precomputed=None,
        swap_sign=False,
        show_empty_records=None,
        print_flag=False,
        doc_type_plus_list=None,
        doc_type_minus_list=None,
        limit_records=False,
        format_row_func=None,
        container_class=None,
        start_date_field_name=None,
        end_date_field_name=None,
        table_name=None,
        total_columns=None,
        date_filter=None,
        empty_group_row=None,
    ):
        """
        Prepare the report: parse the columns, read the group rows and prepare the computation fields.

        :param report_model: Main model containing the data
        :param main_queryset: Default to report_model.objects
        :param start_date:
        :param end_date:
        :param date_field:
        :param q_filters:
        :param kwargs_filters:
        :param group_by:
        :param columns:
        :param time_series_pattern:
        :param time_series_columns:
        :param crosstab_model:
        :param crosstab_columns:
        :param crosstab_ids:
        :param crosstab_compute_remainder:
        :param swap_sign:
        :param show_empty_records: Deprecated, has no effect.
        :param base_model:
        :param print_flag:
        :param doc_type_plus_list:
        :param doc_type_minus_list:
        :param limit_records:
        :param total_columns: names of the columns to total over all rows
        :param empty_group_row: True, or the row's text, to add a last row for the records without a group value
        """
        super().__init__()

        _table_name = table_name or self.table_name

        # Keep the dates as passed (before falling back to the default window)
        # so we can display the effective date window the report covers.
        self.requested_start_date = start_date
        self.requested_end_date = end_date
        if _table_name and not (report_model or self.report_model):
            from .dynamic_model import get_dynamic_model

            report_model = get_dynamic_model(_table_name)

        self.report_model = self.report_model or report_model
        if self.queryset is None:
            self.queryset = main_queryset

        if not self.report_model and self.queryset is None:
            raise ImproperlyConfigured("report_model or queryset must be set on a class level or via init")

        main_queryset = self.report_model.objects if self.queryset is None else self.queryset

        self.start_date = app_settings.report_datetime(start_date or app_settings.get_start_date())
        self.end_date = app_settings.report_datetime(end_date or app_settings.get_end_date())
        self.date_field = self.date_field or date_field

        self.start_date_field_name = self.start_date_field_name or start_date_field_name or self.date_field
        self.end_date_field_name = self.end_date_field_name or end_date_field_name or self.date_field
        self.date_filter = self._resolve_date_filter(date_filter)

        self.q_filters = q_filters or []
        self.kwargs_filters = kwargs_filters or {}
        self.crosstab_field = self.crosstab_field or crosstab_field

        self.crosstab_columns = crosstab_columns or self.crosstab_columns or []
        self.crosstab_ids = self.crosstab_ids or crosstab_ids or []
        self.crosstab_ids_custom_filters = self.crosstab_ids_custom_filters or crosstab_ids_custom_filters or []

        self.crosstab_compute_remainder = (
            self.crosstab_compute_remainder if crosstab_compute_remainder is None else crosstab_compute_remainder
        )
        self.crosstab_precomputed = self.crosstab_precomputed if crosstab_precomputed is None else crosstab_precomputed
        self._precomputed_crosstab_data = {}

        if self.crosstab_precomputed:
            if not self.crosstab_field:
                raise ImproperlyConfigured("crosstab_precomputed requires crosstab_field to be set")
            if not self.crosstab_columns:
                raise ImproperlyConfigured("crosstab_precomputed requires crosstab_columns to be set")

        self.format_row = format_row_func or self._default_format_row

        main_queryset = self.report_model.objects if main_queryset is None else main_queryset
        # todo revise & move somewhere nicer, List Report need to override the resetting of order
        main_queryset = self._remove_order(main_queryset)

        self.columns = columns or self.columns or []
        self.group_by = group_by or self.group_by

        self.group_by_custom_querysets = group_by_custom_querysets or self.group_by_custom_querysets or []

        self.group_by_custom_querysets_column_verbose_name = (
            group_by_custom_querysets_column_verbose_name or self.group_by_custom_querysets_column_verbose_name or ""
        )
        self.time_series_pattern = self.time_series_pattern or time_series_pattern
        self.time_series_columns = self.time_series_columns or time_series_columns
        self.time_series_custom_dates = self.time_series_custom_dates or time_series_custom_dates
        self.container_class = container_class

        if (
            not (self.date_field or (self.start_date_field_name and self.end_date_field_name))
            and self.time_series_pattern
        ):
            raise ImproperlyConfigured(
                f"date_field or [start_date_field_name and end_date_field_name] must "
                f"be set for {container_class or self}"
            )

        self.report_fields_classes = {}

        self._report_fields_dependencies = {
            "time_series": {},
            "crosstab": {},
            "normal": {},
        }

        self.print_flag = print_flag or self.print_flag
        self.empty_group_row = self.empty_group_row if empty_group_row is None else empty_group_row

        # todo validate columns is not empty (if no time series / cross tab)

        self._set_group_by_field()

        # doc_types = form.get_doc_type_plus_minus_lists()
        doc_types = [], []
        self.doc_type_plus_list = list(doc_type_plus_list) if doc_type_plus_list else doc_types[0]
        self.doc_type_minus_list = list(doc_type_minus_list) if doc_type_minus_list else doc_types[1]

        self.swap_sign = self.swap_sign or swap_sign
        self.limit_records = self.limit_records or limit_records

        if show_empty_records is not None:
            warnings.warn(
                "`show_empty_records` has no effect and will be removed in the next release.",
                DeprecationWarning,
                stacklevel=2,
            )

        self.total_columns = list(total_columns or self.total_columns or [])

        # Preparing actions
        self._parse()
        self._check_total_columns()
        self._grouping = self._get_grouping()
        self._empty_group_columns = self._get_empty_group_columns()

        self.main_queryset = self.prepare_queryset(main_queryset)
        self._prepare_report_dependencies()

    def _set_group_by_field(self):
        """Set `group_by_field` and `group_by_field_attname` for one group field.
        A list of fields is stored as a tuple and leaves `group_by_field_attname` None."""
        self.group_by_field_attname = None  # pragma: no mutate, nothing reads it for a list or an unset group_by
        if isinstance(self.group_by, (list, tuple)):
            if self.group_by_custom_querysets:
                raise ImproperlyConfigured(
                    "group_by with several fields can not be used with group_by_custom_querysets"
                )
            self.group_by = tuple(self.group_by)
        elif self.group_by:
            try:
                self.group_by_field = get_field_from_query_text(self.group_by, self.report_model)

            except (IndexError, AttributeError):
                raise ImproperlyConfigured(
                    f"Can not find group_by field:{self.group_by} in report_model {self.report_model} "
                )
            if "__" not in self.group_by:
                self.group_by_field_attname = self.group_by_field.attname
            else:
                self.group_by_field_attname = self.group_by

    def _grouping_path(self, name):
        """Return the query path the group field `name` is grouped on: with `empty_group_row`, a text field's
        empty text reads as NULL."""
        if self.empty_group_row and isinstance(get_field_from_query_text(name, self.report_model), TEXT_FIELDS):
            return f"{name}__{EmptyAsNull.lookup_name}"
        return name

    def _get_grouping(self):
        """Return `group_by` as the computation fields group on it: `_grouping_path` of each group field."""
        if isinstance(self.group_by, tuple):
            return tuple(self._grouping_path(name) for name in self.group_by)
        return self._grouping_path(self.group_by) if self.group_by else self.group_by

    def _get_fk_group_by_queryset(self, filtered_qs):
        """Return the related-model rows for a ForeignKey group_by field. With `empty_group_row`, an empty row
        follows them when records have no related one."""
        ids = filtered_qs.values_list(self.group_by_field_attname).distinct()
        # uses the same logic that is in Django's query.py when fields is empty in values() call
        concrete_fields = [f.name for f in self.group_by_field.related_model._meta.concrete_fields]
        # add database columns that are not already in concrete_fields
        final_fields = concrete_fields + list(set(self.get_database_columns()) - set(concrete_fields))
        rows = self.group_by_field.related_model.objects.filter(
            **{f"{self.group_by_field.target_field.name}__in": ids}
        ).values(*final_fields)
        without_relation = {f"{self.group_by_field_attname}__isnull": True}
        if self.empty_group_row and filtered_qs.filter(**without_relation).exists():
            return [*rows, {}]
        return rows

    def _get_field_group_by_queryset(self, filtered_qs):
        """Return one row per value of a plain group_by field in the filtered data. With `empty_group_row`, an
        empty row stands last for the records without a value."""
        name = self.group_by_field_attname
        if not self.empty_group_row:
            return filtered_qs.distinct().values(name)
        values = list(filtered_qs.distinct().values_list(self._grouping, flat=True))
        return [{name: value} for value in values if value is not None] + [{} for value in values if value is None]

    def _get_multi_group_by_queryset(self, filtered_qs):
        """Return one row per combination of the group_by fields in the filtered data, with the database columns.
        With `empty_group_row`, a group field without a value is None and orders after the others."""
        columns = [name for name in self.get_database_columns() if name not in self.group_by]
        rows = filtered_qs.values(*dict.fromkeys([*self._grouping, *columns])).distinct()
        if not self.empty_group_row:
            return rows.order_by(*self.group_by)
        rows = rows.order_by(*[F(path).asc(nulls_last=True) for path in self._grouping])
        suffix = f"__{EmptyAsNull.lookup_name}"
        return [{path.removesuffix(suffix): value for path, value in row.items()} for row in rows]

    def prepare_queryset(self, queryset):
        if self.crosstab_precomputed:
            self._build_precomputed_crosstab_data(queryset)
            self._crosstab_parsed_columns = self.get_crosstab_parsed_columns()
        elif self.group_by_custom_querysets:
            return [{"__index__": i} for i, v in enumerate(self.group_by_custom_querysets)]

        if not self.group_by:
            return [{}]
        filtered_qs = self._apply_queryset_options(queryset)
        if isinstance(self.group_by, tuple):
            return self._get_multi_group_by_queryset(filtered_qs)
        if type(self.group_by_field) is ForeignKey:
            return self._get_fk_group_by_queryset(filtered_qs)
        return self._get_field_group_by_queryset(filtered_qs)

    def _remove_order(self, main_queryset):
        """
        Remove order_by from the main queryset
        :param main_queryset:
        :return:
        """
        # if main_queryset.query.order_by:
        main_queryset = main_queryset.order_by()
        return main_queryset

    @staticmethod
    def _exclusive_end(end_date):
        """First instant after an inclusive end date: the next day for a ``date``, the next second for a datetime."""
        if isinstance(end_date, datetime.datetime):
            return end_date.replace(microsecond=0) + datetime.timedelta(seconds=1)
        return end_date + datetime.timedelta(days=1)

    def _resolve_date_filter(self, date_filter):
        """Return the ``date_filter`` rule, an argument overriding the class attribute; raise for an unusable one."""
        rule = self.date_filter if date_filter is None else date_filter
        if rule not in ("containment", "overlap"):
            raise ImproperlyConfigured(f'date_filter must be "containment" or "overlap", got {rule!r}')
        if rule == "overlap" and not (self.start_date_field_name and self.end_date_field_name):
            raise ImproperlyConfigured("date_filter 'overlap' needs start_date_field_name and end_date_field_name")
        return rule

    def get_date_filters(self, start_date, end_date, column=None):
        """Return ``(q_filters, kwargs_filters)`` selecting the records ``date_filter`` counts from ``start_date`` up
        to the exclusive ``end_date``. ``column`` is the computation column being prepared, or None for the report
        rows. Override it for a rule of your own."""
        start, end = self.start_date_field_name, self.end_date_field_name
        if self.date_filter == "overlap":
            active_at_start = Q(**{f"{end}__gte": start_date}) | Q(**{f"{end}__isnull": True})
            return [Q(**{f"{start}__lt": end_date}), active_at_start], {}
        filters = {}
        if start:
            filters[f"{start}__gte"] = start_date
        if end:
            filters[f"{end}__lt"] = end_date
        return [], filters

    def _filter_queryset(self, query):
        """Apply the report date window, ``kwargs_filters`` and ``q_filters`` to the queryset."""
        date_q, filters = self.get_date_filters(self.start_date, self._exclusive_end(self.end_date))
        filters.update(self.kwargs_filters)
        query = query.filter(*date_q, **filters)
        if self.q_filters:
            query = query.filter(*self.q_filters)
        return query

    def _apply_queryset_options(self, query, fields=None):
        """Filter the main queryset the computed results are mapped to, as ``values()`` dicts."""
        return self._filter_queryset(query).values(*(fields or []))

    def _build_precomputed_crosstab_data(self, queryset):
        """Pre-fetch all rows and build the precomputed crosstab lookup dict."""
        filtered_qs = self._apply_queryset_options(queryset)
        group_fields = self._grouping if isinstance(self._grouping, tuple) else [self._grouping]
        rows = filtered_qs.values(*group_fields, self.crosstab_field, *self.crosstab_columns)

        crosstab_values_set = set()
        for row in rows:
            group_key = ComputationField.get_group_key(row, self._grouping)
            crosstab_val = str(row[self.crosstab_field])
            crosstab_values_set.add(row[self.crosstab_field])

            cells = self._precomputed_crosstab_data.setdefault(group_key, {})
            values = {col: row[col] for col in self.crosstab_columns}
            # A null and an empty text group share one row: their values add up.
            without_group = self.empty_group_row and None in [row[field] for field in group_fields]
            shared = cells.get(crosstab_val) if without_group else None
            cells[crosstab_val] = {col: shared[col] + values[col] for col in values} if shared else values

        if not self.crosstab_ids:
            self.crosstab_ids = sorted(crosstab_values_set)

    def _construct_crosstab_filter(self, col_data, queryset_filters=None):
        """
        In charge of adding the needed crosstab filter, specific to the case of is_remainder or not
        :param col_data:
        :return:
        """
        if queryset_filters:
            q_filters, kw_filters = queryset_filters
            return [q_filters] if isinstance(q_filters, Q) else list(q_filters or []), kw_filters

        if "__" in col_data["crosstab_field"]:
            column_name = col_data["crosstab_field"]
        else:
            field = get_field_from_query_text(col_data["crosstab_field"], self.report_model)
            column_name = field.column
        if col_data["is_remainder"] and not queryset_filters:
            filters = [~Q(**{f"{column_name}__in": self.crosstab_ids})]
        else:
            filters = [Q(**{f"{column_name}": col_data["id"]})]
        return filters, {}

    def _prepare_report_dependencies(self):
        from .fields import ComputationField

        all_columns = (
            ("normal", self._parsed_columns),
            ("time_series", self._time_series_parsed_columns),
            ("crosstab", self._crosstab_parsed_columns),
        )
        gte, lt = f"{self.start_date_field_name}__gte", f"{self.start_date_field_name}__lt"
        closings = {}  # field class and crosstab id: its last instance and what its closing balance covers
        for window, window_cols in all_columns:
            for col_data in window_cols:
                klass = col_data["ref"]

                if isclass(klass) and issubclass(klass, ComputationField):
                    dependencies_names = klass.get_full_dependency_list()

                    # check if any of these dependencies is on the report, if found we call the child to
                    # resolve the value for its parent avoiding extra database call
                    fields_on_report = [
                        x
                        for x in window_cols
                        if x["ref"] in dependencies_names
                        and (
                            (
                                window == "time_series"
                                and x.get("start_date", "") == col_data.get("start_date", "")
                                and x.get("end_date") == col_data.get("end_date")
                            )
                            or window == "crosstab"
                            and x.get("id") == col_data.get("id")
                        )
                    ]
                    for field in fields_on_report:
                        self._report_fields_dependencies[window][field["name"]] = col_data["name"]
            for col_data in window_cols:
                klass = col_data["ref"]
                name = col_data["name"]

                # if column has a dependency then skip it
                if not (isclass(klass) and issubclass(klass, ComputationField)):
                    continue
                if self._report_fields_dependencies[window].get(name, False):
                    continue

                report_class = klass(
                    self.doc_type_plus_list,
                    self.doc_type_minus_list,
                    group_by=self._grouping,
                    report_model=self.report_model,
                    date_field=self.start_date_field_name,
                    queryset=self.queryset,
                    group_by_custom_querysets=self.group_by_custom_querysets,
                )

                q_filters, kwargs_filters = self.get_date_filters(
                    col_data.get("start_date", self.start_date),
                    col_data.get("end_date", self._exclusive_end(self.end_date)),
                    column=col_data,
                )
                q_filters = list(q_filters)
                kwargs_filters.update(self.kwargs_filters)
                if window == "crosstab" or col_data.get("computation_flag", "") == "crosstab":
                    crosstab_q, kw_filters = col_data["queryset_filters"]
                    q_filters += crosstab_q
                    kwargs_filters.update(kw_filters)

                # A period whose opening balance covers what the one before closed on carries that balance forward.
                key = klass, str(col_data.get("id"))
                previous, closing = closings.pop(key, (None, None))
                start, end = kwargs_filters.get(gte), kwargs_filters.get(lt)
                until_end = {lookup: value for lookup, value in kwargs_filters.items() if lookup != gte}
                opening = q_filters, {**until_end, lt: start}, getattr(start, "fold", 0)
                with contextlib.suppress(TypeError):  # a start and an end that do not compare close on nothing
                    if start <= end:
                        closings[key] = report_class, (q_filters, until_end, getattr(end, "fold", 0))
                carry = previous._carry_forward(report_class) if closing == opening else {}
                report_class.init_preparation(q_filters, kwargs_filters, **carry)
                self.report_fields_classes[name] = report_class

    def _get_group_by_value(self, obj):
        """Return the key the computed values of the row `obj` are looked up under, None when not grouped."""
        if self.group_by_custom_querysets:
            return str(obj["__index__"])
        if isinstance(self.group_by, tuple):
            return ComputationField.get_group_key(obj, self.group_by)
        if not self.group_by:
            return None
        if self.group_by_field.related_model and "__" not in self.group_by:
            # The key the relation points to: the primary key, or its `to_field`.
            primary_key_name = self.group_by_field.target_field.name
        else:
            primary_key_name = self.group_by_field_attname
        return str(obj.get(primary_key_name, obj.get("id")))

    def _get_empty_group_columns(self):
        """With `empty_group_row`, return per group field the columns a record without a value there fills: the
        first one reads the row's text, the others are empty."""
        if not (self.empty_group_row and self.group_by):
            return {}
        if isinstance(self.group_by, tuple):
            names = self.get_database_columns()
            return {
                group: [name for name in names if name == group or name.startswith(f"{group}__")]
                for group in self.group_by
            }
        # The row has no record to read: the text goes to the group's own column, else the first database one.
        columns = [col for col in self._parsed_columns if col["source"] != "magic_field"]
        columns.sort(key=lambda col: (col["name"] != self.group_by_field_attname, col["source"] != "database"))
        return {self.group_by: [col["name"] for col in columns]}

    def _empty_group_cells(self, obj):
        """Return the cells of the row `obj` that stand for a group field without a value, by column name."""
        if isinstance(self.group_by, tuple):
            fields = [group for group in self._empty_group_columns if obj[group] is None]
        else:
            fields = [] if obj else self._empty_group_columns
        if not fields:
            return {}
        text = self.empty_group_row
        if text is True:
            text = app_settings.SLICK_REPORTING_SETTINGS["MESSAGES"]["empty_values"]
        columns = [self._empty_group_columns[group] for group in fields]
        return {name: "" if index else str(text) for names in columns for index, name in enumerate(names)}

    def _get_record_data(self, obj, columns):
        """
        the function is run for every obj in the main_queryset
        :param obj: current row
        :param: columns： The columns we iterate on
        :return: a dict object containing all needed data
        """

        data = {}
        group_by_val = self._get_group_by_value(obj)
        empty_group_cells = self._empty_group_cells(obj)

        for window, window_cols in columns:
            for col_data in window_cols:
                name = col_data["name"]

                if name in empty_group_cells:
                    data[name] = empty_group_cells[name]
                    continue

                if col_data.get("source", "") == "precomputed_crosstab":
                    crosstab_val = col_data["crosstab_value"]
                    crosstab_col = col_data["crosstab_column"]
                    group_data = self._precomputed_crosstab_data.get(group_by_val, {})
                    data[name] = group_data.get(crosstab_val, {}).get(crosstab_col, 0)

                elif col_data.get("source", "") == "attribute_field":
                    data[name] = col_data["ref"](obj, data)

                elif col_data.get("source", "") == "container_class_attribute_field":
                    data[name] = self._call_container_method(col_data["ref"], obj, data)

                elif self._is_computed_column(col_data):
                    source = self._report_fields_dependencies[window].get(name, False)

                    if source:
                        computation_class = self.report_fields_classes[source]
                        # the computation field is being asked from another computation field that requires it.
                        value = computation_class.get_dependency_value(group_by_val, col_data["ref"].name)
                    else:
                        try:
                            computation_class = self.report_fields_classes[name]
                        except KeyError:
                            continue
                        value = computation_class.do_resolve(group_by_val, data)
                    if self.swap_sign:
                        value = -value
                    data[name] = value

                else:
                    data[name] = obj.get(name, "")
        return data

    def _is_computed_column(self, col_data):
        """Grouped reports compute their computation fields; an ungrouped report computes every column."""
        if self.group_by or self.group_by_custom_querysets:
            return col_data.get("source", "") == "magic_field"
        return True

    def _call_container_method(self, method, obj, row):
        """Call a column method defined on the container class (typically the view)."""
        return method(obj, row)

    def get_report_data(self, max_rows=None):
        main_queryset = self.main_queryset[: self.limit_records] if self.limit_records else self.main_queryset
        if max_rows is not None:
            main_queryset = main_queryset[:max_rows]

        all_columns = (
            ("normal", self._parsed_columns),
            ("time_series", self._time_series_parsed_columns),
            ("crosstab", self._crosstab_parsed_columns),
        )

        get_record_data = self._get_record_data
        format_row = self.format_row
        obj, data = None, []
        for obj in main_queryset:
            data.append(format_row(get_record_data(obj, all_columns)))
        # The records without a group value are read last, from a row object that holds nothing.
        self._empty_group_record = data[-1] if self._empty_group_columns and obj == {} else None
        return data

    def split_empty_group_row(self, data):
        """Return the rows of `data` without the `empty_group_row` row, and that row in a list of its own."""
        rows = [row for row in data if row is not self._empty_group_record]
        return rows, [self._empty_group_record] * (len(data) - len(rows))

    def _default_format_row(self, row_obj):
        """
        Hook where you can format row values like properly format a date
        :param row_obj:
        :return:
        """
        return row_obj

    @classmethod
    def check_columns(
        cls,
        caller,
        columns,
        group_by,
        report_model,
        container_class=None,
        group_by_custom_querysets=None,
    ):
        """
        Check and parse the columns, throw errors in case an item in the columns cant not identified
        :param columns: List of columns
        :param group_by: group by field if any
        :param report_model: the report model
        :param container_class: a class to search for custom columns attribute in, typically the ReportView
        :param group_by_custom_querysets a list of group by custom queries Or None.
        :return: List of dict, each dict contains relevant data to the respective field in `columns`
        """
        if group_by_custom_querysets and "__index__" not in columns:
            columns.insert(0, "__index__")
        group_by_model = cls._get_group_by_model(caller, group_by, report_model)

        parsed_columns = []
        for col in columns:
            col, options = col if type(col) is tuple else (col, {})
            if col in ["__time_series__", "__crosstab__"]:
                # These are placeholders, not real computation fields
                continue

            col_data = cls._parse_attribute_column(caller, col, container_class)
            col_data = col_data or cls._parse_computation_column(col)
            if not col_data and group_by_custom_querysets and col == "__index__":
                col_data = {
                    "name": col,
                    "verbose_name": caller.group_by_custom_querysets_column_verbose_name,
                    "source": "database",
                    "ref": "",
                    "type": "text",
                }
            col_data = col_data or cls._parse_database_column(
                caller, col, group_by, group_by_model, report_model, container_class
            )
            parsed_columns.append({**col_data, **options})
        return parsed_columns

    @staticmethod
    def _get_group_by_model(caller, group_by, report_model):
        if not group_by:
            return None
        if isinstance(group_by, (list, tuple)):
            for name in group_by:
                try:
                    get_field_from_query_text(name, report_model)
                except (FieldDoesNotExist, AttributeError):
                    raise ImproperlyConfigured(
                        f"ReportView {caller}: Could not find the group_by field: `{name}` in "
                        f"report_model: `{report_model}`"
                    )
            return report_model
        group_by_name = group_by.split("__")[0]
        group_by_field = next((x for x in report_model._meta.get_fields() if x.name == group_by_name), None)
        if group_by_field is None:
            raise ImproperlyConfigured(
                f"ReportView {caller}: Could not find the group_by field: `{group_by}` in "
                f"report_model: `{report_model}`"
            )
        return group_by_field.related_model if group_by_field.is_relation else report_model

    @staticmethod
    def _parse_attribute_column(caller, col, container_class):
        """A method or attribute named `col` on the caller, or else on the container class."""
        if not isinstance(col, str):
            return None
        source = "attribute_field"
        attribute_field = getattr(caller, col, None)
        if attribute_field is None:
            source = "container_class_attribute_field"
            attribute_field = getattr(container_class, col, None)
        if not attribute_field:
            return None
        return {
            "name": col,
            "verbose_name": getattr(attribute_field, "verbose_name", col),
            "source": source,
            "ref": attribute_field,
            "type": "text",
        }

    @classmethod
    def _parse_computation_column(cls, col):
        """A ComputationField subclass, or the name of one in the field registry."""
        if not isinstance(col, str) and issubclass(col, ComputationField):
            field_class = col
        else:
            try:
                field_class = cls.field_registry_class.get_field_by_name(col)
            except KeyError:
                return None
        return {
            "name": field_class.name,
            "verbose_name": field_class.verbose_name,
            "source": "magic_field",
            "ref": field_class,
            "type": field_class.type,
            "is_summable": field_class.is_summable,
        }

    @staticmethod
    def _parse_database_column(caller, col, group_by, group_by_model, report_model, container_class):
        """A field on the group-by model (report model when not grouped), `__` traversal allowed."""
        if group_by and "__" in group_by:
            model_to_use = get_field_from_query_text(group_by, report_model).related_model or report_model
        else:
            model_to_use = group_by_model if group_by else report_model

        try:
            if "__" in col:
                field = get_field_from_query_text(col, model_to_use)
            else:
                field = model_to_use._meta.get_field(col)
        except FieldDoesNotExist:
            field = getattr(container_class, col, False)
            if not field:
                raise FieldDoesNotExist(
                    f'Field "{col}" not found either as an attribute to the generator class {caller}, '
                    f'{f"Container class {container_class}," if container_class else ""}'
                    f'or a computation field, or a database column for the model "{model_to_use}"'
                )
        ReportGenerator._check_column_follows_group(caller, col, group_by, report_model)

        return {
            "name": col,
            "verbose_name": getattr(field, "verbose_name", col),
            "source": "database",
            "ref": field,
            "type": "choice" if field.choices else field.get_internal_type(),
        }

    @staticmethod  # pragma: no mutate, called through the class only
    def _check_column_follows_group(caller, col, group_by, report_model):
        """With a list group_by, raise unless `col` is a group field or reaches one value per group through it.
        A many-valued path would split a group into rows that each repeat the group's totals."""
        if not isinstance(group_by, (list, tuple)):
            return
        group_field = next((g for g in group_by if col == g or col.startswith(f"{g}__")), None)
        if group_field is None:
            raise ImproperlyConfigured(
                f"ReportView {caller}: column `{col}` must be one of the group_by fields {list(group_by)} "
                f"or a path that starts at one of them"
            )
        model = get_field_from_query_text(group_field, report_model).related_model
        for name in col[len(group_field) :].split("__")[1:]:
            field = model._meta.get_field(name)
            if field.one_to_many or field.many_to_many:
                raise ImproperlyConfigured(
                    f"ReportView {caller}: column `{col}` crosses the many-valued relation `{name}`"
                )
            model = field.related_model

    def _parse(self):
        self.parsed_columns = self.check_columns(
            self,
            self.columns,
            self.group_by,
            self.report_model,
            self.container_class,
            self.group_by_custom_querysets,
        )
        self._parsed_columns = list(self.parsed_columns)
        self._crosstab_parsed_columns = self.get_crosstab_parsed_columns()
        self._time_series_parsed_columns = self.get_time_series_parsed_columns()

    def _check_total_columns(self):
        parsed = self._parsed_columns + self._time_series_parsed_columns + (self._crosstab_parsed_columns or [])
        unknown = set(self.total_columns) - {col["name"] for col in parsed}
        if unknown:
            raise ImproperlyConfigured(f"total_columns {sorted(unknown)} are not columns of {self}")

    def get_database_columns(self):
        return [col["name"] for col in self.parsed_columns if "source" in col and col["source"] == "database"]

    # def get_method_columns(self):
    #     return [col['name'] for col in self.parsed_columns if col['type'] == 'method']

    def get_list_display_columns(self):
        columns = self.parsed_columns
        if self.time_series_pattern:
            time_series_columns = self.get_time_series_parsed_columns()
            try:
                index = self.columns.index("__time_series__")
                columns[index:index] = time_series_columns
            except ValueError:
                columns += time_series_columns

        if self.crosstab_field:
            crosstab_columns = self.get_crosstab_parsed_columns()

            try:
                index = self.columns.index("__crosstab__")
                columns[index:index] = crosstab_columns
            except ValueError:
                columns += crosstab_columns

        return columns

    def get_time_series_parsed_columns(self):
        """
        Return time series columns with all needed data attached
        :param plain: if True it returns '__total__' instead of '__total_TS011212'
        :return: List if columns
        """
        _values = []

        cols = self.time_series_columns or []
        series = self._get_time_series_dates(self.time_series_pattern)

        previous_day = None  # pragma: no mutate
        for index, dt in enumerate(series):
            day = dt[1].strftime("%Y%m%d")
            # A period ending on the same day as the one before it is named down to the second.
            suffix = "TS" + (dt[1].strftime("%Y%m%d%H%M%S") if day == previous_day else day)
            previous_day = day
            for col in cols:
                magic_field_class = self.field_registry_class.get_field_by_name(col) if isinstance(col, str) else col
                _values.append(
                    {
                        "name": magic_field_class.name + suffix,
                        "original_name": magic_field_class.name,
                        "verbose_name": self.get_time_series_field_verbose_name(magic_field_class, dt, index, series),
                        "ref": magic_field_class,
                        "start_date": dt[0],
                        "end_date": dt[1],
                        "source": "magic_field" if magic_field_class else "",
                        "is_summable": magic_field_class.is_summable,
                        "type": magic_field_class.type,
                    }
                )

            # append the crosstab fields, if they exist, on the time_series
            for parsed_col in self._crosstab_parsed_columns or []:
                parsed_col = parsed_col.copy()
                parsed_col["name"] = parsed_col["name"] + suffix
                parsed_col["start_date"] = dt[0]
                parsed_col["end_date"] = dt[1]
                _values.append(parsed_col)

        return _values

    def get_time_series_field_verbose_name(self, computation_class, date_period, index, series, pattern=None):
        """
        Sent the column data to construct a verbose name.
        Default implementation is delegated to the ReportField.get_time_series_field_verbose_name
        (which is  name + the end date %Y%m%d)

        :param computation_class: the computation field_name
        :param date_period: a tuple of (start_date, end_date)
        :return: a verbose string
        """
        pattern = pattern or self.time_series_pattern
        return computation_class.get_time_series_field_verbose_name(date_period, index, series, pattern)

    def get_custom_time_series_dates(self):
        """
        Hook to get custom , maybe separated date periods
        :return: [ (date1,date2) , (date3,date4), .... ]
        """
        return self.time_series_custom_dates or []

    def _get_time_series_dates(self, series=None, start_date=None, end_date=None):
        """Return the ``(start, exclusive end)`` periods of the ``series`` pattern over the report window."""
        series = series or self.time_series_pattern
        if not series:
            return []
        if series == "custom":
            return self.get_custom_time_series_dates()
        time_delta = TIME_SERIES_DELTAS.get(series)
        if time_delta is None:
            raise NotImplementedError(f'"{series}" is not implemented for time_series_pattern')

        start_date = start_date or self.start_date
        end_date = self._exclusive_end(end_date or self.end_date)
        # A datetime end's own second joins the period reaching it, no one-second period follows.
        last_boundary = (
            end_date - datetime.timedelta(seconds=1) if isinstance(end_date, datetime.datetime) else end_date
        )
        _values = []
        while start_date + time_delta < last_boundary:
            _values.append((start_date, start_date + time_delta))
            start_date += time_delta
        _values.append((start_date, end_date))
        return _values

    def get_crosstab_parsed_columns(self):
        """
        Return a list of the columns analyzed , with reference to computation field and everything
        :return:
        """
        if self.crosstab_precomputed:
            return self._get_precomputed_crosstab_parsed_columns()

        report_columns = self.crosstab_columns or []

        ids = list(self.crosstab_ids) or list(self.crosstab_ids_custom_filters)
        if self.crosstab_compute_remainder and not self.crosstab_ids_custom_filters:
            ids.append("----")
        output_cols = []

        ids_length = len(ids) - 1
        for counter, crosstab_id in enumerate(ids):
            queryset_filters = None

            if self.crosstab_ids_custom_filters:
                queryset_filters = crosstab_id
                crosstab_id = counter

            for col in report_columns:
                magic_field_class = None
                if isinstance(col, str):
                    magic_field_class = self.field_registry_class.get_field_by_name(col)
                elif issubclass(col, ComputationField):
                    magic_field_class = col

                crosstab_column = {
                    "name": f"{magic_field_class.name}CT{crosstab_id}",
                    "original_name": magic_field_class.name,
                    "verbose_name": self.get_crosstab_field_verbose_name(
                        magic_field_class, self.crosstab_field, crosstab_id
                    ),
                    "ref": magic_field_class,
                    "id": crosstab_id,
                    "crosstab_field": self.crosstab_field,
                    "is_remainder": counter == ids_length if self.crosstab_compute_remainder else False,
                    "source": "magic_field" if magic_field_class else "",
                    "is_summable": magic_field_class.is_summable,
                    "type": magic_field_class.type,
                    "computation_flag": "crosstab",  # a flag, todo find a better way probably
                }
                crosstab_column["queryset_filters"] = self._construct_crosstab_filter(crosstab_column, queryset_filters)

                output_cols.append(crosstab_column)

        return output_cols

    def _get_precomputed_crosstab_parsed_columns(self):
        """Build column metadata for precomputed crosstab from discovered values."""
        columns = []
        for crosstab_val in self.crosstab_ids:
            sanitized = _sanitize_crosstab_key(crosstab_val)
            for col_name in self.crosstab_columns:
                columns.append(
                    {
                        "name": f"{col_name}CT{sanitized}",
                        "original_name": col_name,
                        "verbose_name": f"{col_name} {crosstab_val}",
                        "source": "precomputed_crosstab",
                        "is_summable": True,
                        "ref": "",
                        "crosstab_value": str(crosstab_val),
                        "crosstab_column": col_name,
                        "type": "number",
                        "visible": True,
                    }
                )
        return columns

    def get_crosstab_field_verbose_name(self, computation_class, model, id):
        """
        Hook to change the crosstab field verbose name, default it delegate this function to the ReportField
        :param computation_class: ReportField Class
        :param model: the model name as string
        :param id: the current crosstab id
        :return: a verbose string
        """
        return computation_class.get_crosstab_field_verbose_name(model, id)

    @staticmethod
    def _date_window_point(value):
        """Normalize a date/datetime to a date object for display."""
        if isinstance(value, datetime.datetime):
            return value.date()
        return value

    @staticmethod
    def _last_day_of_period(end):
        """The last day a time series period covers: its ``end_date`` bound is exclusive. A period whose last
        second is a midnight, the boundary second of an inclusive end, ends the day before."""
        if isinstance(end, datetime.datetime):
            return (end - datetime.timedelta(seconds=1, microseconds=1)).date()
        return end - datetime.timedelta(days=1)

    def get_date_window(self):
        """
        Compute the effective date window the report covers, for display on widgets and report pages.

        :return: a dict {"start": date|None, "end": date|None, "label": str}
            - both dates: the report is limited to that window ("From X to Y")
            - only an end date: the report is open-ended ("As of Y")
            - neither: no date filtering is applied ("All time")
        """
        if not (self.date_field or (self.start_date_field_name and self.end_date_field_name)):
            # No date filtering is applied at all
            start = end = None
        else:
            start, end = self.requested_start_date, self.requested_end_date
            if not (start or end):
                # Nothing was requested; the report falls back to the default window
                start, end = self.start_date, self.end_date

        start = self._date_window_point(start)
        end = self._date_window_point(end)

        if start and end:
            label = _("From %(start)s to %(end)s") % {"start": start, "end": end}
        elif end:
            label = _("As of %(end)s") % {"end": end}
        elif start:
            label = _("From %(start)s") % {"start": start}
        else:
            label = _("All time")

        return {"start": start, "end": end, "label": label}

    def get_metadata(self):
        """
        A hook to send data about the report for front end which can later be used in charting
        :return:
        """
        time_series_columns = self.get_time_series_parsed_columns()
        crosstab_columns = self.get_crosstab_parsed_columns()
        metadata = {
            "time_series_pattern": self.time_series_pattern,
            "time_series_column_names": [x["name"] for x in time_series_columns],
            "time_series_column_verbose_names": [x["verbose_name"] for x in time_series_columns],
            "crosstab_model": self.crosstab_field or "",
            "crosstab_column_names": [x["name"] for x in crosstab_columns],
            "crosstab_column_verbose_names": [x["verbose_name"] for x in crosstab_columns],
            "date_window": self.get_date_window(),
            "total_columns": list(self.total_columns),
        }
        return metadata

    def get_columns_data(self):
        """
        Hook to get the columns information to front end
        :param columns:
        :return:
        """
        from .app_settings import SLICK_REPORTING_SETTINGS

        columns = self.get_list_display_columns()
        global_number_format = SLICK_REPORTING_SETTINGS.get("NUMBER_FORMAT", {})
        data = []

        for col in columns:
            col_type = col.get("type", "text")
            entry = {
                "name": col["name"],
                "computation_field": col.get("original_name", ""),
                "verbose_name": col["verbose_name"],
                "visible": col.get("visible", True),
                "type": col_type,
                "is_summable": True if col["name"] in self.total_columns else col.get("is_summable", ""),
                "is_running_balance": col.get("is_running_balance", False),
            }
            if "start_date" in col:
                entry["period"] = {
                    "start": self._date_window_point(col["start_date"]),
                    "end": self._last_day_of_period(col["end_date"]),
                }
            if col_type == "number":
                field_fmt = getattr(col.get("ref"), "number_format", None) or {}
                entry["number_format"] = {**global_number_format, **field_fmt}
            data.append(entry)
        return data

    @staticmethod
    def rows_to_columns(data, columns):
        """
        Convert row-oriented report data (a list of dicts, one dict per row) into the columnar
        structure used in the JSON response: a dict mapping each column name to a list holding
        one value per row.

        :param data: list of dicts as returned by ``get_report_data()``
        :param columns: list of column definition dicts as returned by ``get_columns_data()``
        :return: dict mapping column name -> list of values, one per row
        """
        names = [col["name"] for col in columns]
        seen = set(names)
        for row in data:
            for key in row:
                if key not in seen:
                    # keep keys added by format_row hooks that are not in the columns definition
                    seen.add(key)
                    names.append(key)
        columnar = {name: [None] * len(data) for name in names}
        for index, row in enumerate(data):
            for key, value in row.items():
                columnar[key][index] = value
        return columnar

    @staticmethod
    def columns_to_rows(columnar_data, column_names=None):
        """
        Inverse of ``rows_to_columns``: rebuild the row-oriented list of dicts from the columnar
        structure. Used by exports (CSV / print) that consume the full response.

        :param columnar_data: dict mapping column name -> list of values, one per row
        :param column_names: order of the columns in the returned rows; defaults to all keys
        :return: list of dicts, one per row
        """
        column_names = list(column_names) if column_names is not None else list(columnar_data.keys())
        if not column_names:
            return []
        first_values = columnar_data.get(column_names[0]) or []
        rows = []
        for i in range(len(first_values)):
            row = {}
            for name in column_names:
                values = columnar_data.get(name)
                row[name] = values[i] if values is not None and i < len(values) else None
            rows.append(row)
        return rows

    def get_full_response(
        self, data=None, report_slug=None, chart_settings=None, default_chart_title=None, default_chart_engine=None
    ):
        data = data or self.get_report_data()
        columns_data = self.get_columns_data()
        empty_group_row = next((index for index, row in enumerate(data) if row is self._empty_group_record), None)
        data = {
            "report_slug": report_slug or self.__class__.__name__,
            "data": self.rows_to_columns(data, columns_data),
            "columns": columns_data,
            "metadata": {**self.get_metadata(), "empty_group_row": empty_group_row},
            "chart_settings": self.get_chart_settings(
                chart_settings, default_chart_title=default_chart_title, chart_engine=default_chart_engine
            ),
        }
        return data

    @staticmethod
    def get_chart_settings(chart_settings=None, default_chart_title=None, chart_engine=None):
        """
        Ensure the sane settings are passed to the front end. ?
        """
        chart_engine = (
            chart_engine
            or app_settings.SLICK_REPORTING_SETTINGS.get("DEFAULT_CHARTS_ENGINE")
            or SLICK_REPORTING_DEFAULT_CHARTS_ENGINE
        )
        output = []
        chart_settings = chart_settings or []
        report_title = default_chart_title or ""
        for i, chart in enumerate(chart_settings):
            if type(chart) is Chart:
                chart = chart.to_dict()
            chart["id"] = chart.get("id", f"{i}")
            chart["engine_name"] = chart.get("engine_name", chart_engine)
            chart_type = chart.get("type", "line")
            if chart_type == "column" and chart["engine_name"] == "chartsjs":
                chart["type"] = "bar"
            if not chart.get("title", False):
                chart["title"] = report_title
            chart["entryPoint"] = (
                chart.get("entryPoint")
                or app_settings.SLICK_REPORTING_SETTINGS["CHARTS"][chart["engine_name"]]["entryPoint"]
            )
            chart["stacking"] = chart.get("stacking", False)

            output.append(chart)
        return output


class ListViewReportGenerator(ReportGenerator):
    def prepare_queryset(self, queryset):
        if isinstance(self.group_by, tuple):
            raise ImproperlyConfigured("ListViewReportGenerator does not support group_by with several fields")
        fields = self.get_database_columns()
        queryset = self._filter_queryset(queryset)
        # a list of method columns only gets model instances
        return queryset.values(*fields) if fields else queryset

    def get_database_totals(self):
        """Return ``{"row_count": n, "totals": {name: value}}`` counted and summed in the database over all rows,
        or ``None`` when a totaled column is not a numeric database column."""
        totaled = [
            col
            for col in self.parsed_columns
            if col["name"] in self.total_columns
            or (normalize_column_type(col.get("type")) == "number" and col.get("is_summable") is True)
        ]
        database_columns = set(self.get_database_columns())
        if any(
            col["name"] not in database_columns or normalize_column_type(col.get("type")) != "number" for col in totaled
        ):
            return None
        queryset = self.main_queryset[: self.limit_records] if self.limit_records else self.main_queryset
        sums = queryset.aggregate(**{f"total_{index}": Sum(col["name"]) for index, col in enumerate(totaled)})
        totals = {}
        for index, col in enumerate(totaled):
            total = sums[f"total_{index}"] or 0
            if total and isinstance(col["ref"], DecimalField):
                # SQLite drops the scale of a decimal sum; keep the one a Python sum of the values has.
                total = Decimal(total).quantize(Decimal(1).scaleb(-col["ref"].decimal_places))
            totals[col["name"]] = total
        return {"row_count": queryset.count(), "totals": totals}

    def _is_computed_column(self, col_data):
        """A list row is a record: without a group by, columns are computed only in a time series report."""
        if self.group_by:
            return col_data.get("source", "") == "magic_field"
        return bool(self.time_series_pattern)

    def _call_container_method(self, method, obj, row):
        """List report views define column methods as ``method(self, obj)``."""
        return method(obj)

    def _remove_order(self, main_queryset):
        return main_queryset


def _sanitize_crosstab_key(value):
    """Sanitize a crosstab value for use in column names. Replace non-alphanumeric chars with underscores."""
    import re

    return re.sub(r"[^a-zA-Z0-9_]", "_", str(value))

import contextlib
import datetime
import logging
from dataclasses import dataclass
from decimal import Decimal
from inspect import isclass

from dateutil.relativedelta import relativedelta
from django.core.exceptions import FieldDoesNotExist, ImproperlyConfigured
from django.db.models import DecimalField, ForeignKey, Q, Sum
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


@dataclass
class Chart:
    title: str
    type: str
    data_source: list
    title_source: list
    plot_total: bool = False
    stacking: bool = False  # only for highcharts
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

    print_flag = None

    group_by = None
    """The field to use for grouping, if not set then the report is expected to be a sub version of the report model"""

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
    """You can have a custom computation field locator! It only needs a `get_field_by_name(string)` 
    and returns a ReportField`"""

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
    ):
        """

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
        :param show_empty_records:
        :param base_model:
        :param print_flag:
        :param doc_type_plus_list:
        :param doc_type_minus_list:
        :param limit_records:
        :param total_columns: names of the columns to total over all rows
        """
        from .app_settings import (
            SLICK_REPORTING_DEFAULT_END_DATE,
            SLICK_REPORTING_DEFAULT_START_DATE,
        )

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

        self.start_date = start_date or datetime.datetime.combine(
            SLICK_REPORTING_DEFAULT_START_DATE.date(),
            SLICK_REPORTING_DEFAULT_START_DATE.time(),
        )

        self.end_date = end_date or datetime.datetime.combine(
            SLICK_REPORTING_DEFAULT_END_DATE.date(),
            SLICK_REPORTING_DEFAULT_END_DATE.time(),
        )
        self.date_field = self.date_field or date_field

        self.start_date_field_name = self.start_date_field_name or start_date_field_name or self.date_field
        self.end_date_field_name = self.end_date_field_name or end_date_field_name or self.date_field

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

        self._prepared_results = {}
        self.report_fields_classes = {}

        self._report_fields_dependencies = {
            "time_series": {},
            "crosstab": {},
            "normal": {},
        }
        self.existing_dependencies = {"series": [], "matrix": [], "normal": []}

        self.print_flag = print_flag or self.print_flag

        # todo validate columns is not empty (if no time series / cross tab)

        if self.group_by:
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

        else:
            self.group_by_field_attname = None

        # doc_types = form.get_doc_type_plus_minus_lists()
        doc_types = [], []
        self.doc_type_plus_list = list(doc_type_plus_list) if doc_type_plus_list else doc_types[0]
        self.doc_type_minus_list = list(doc_type_minus_list) if doc_type_minus_list else doc_types[1]

        self.swap_sign = self.swap_sign or swap_sign
        self.limit_records = self.limit_records or limit_records

        # todo delete this
        self.show_empty_records = False  # show_empty_records if show_empty_records else self.show_empty_records

        self.total_columns = list(total_columns or self.total_columns or [])

        # Preparing actions
        self._parse()
        self._check_total_columns()

        self.main_queryset = self.prepare_queryset(main_queryset)
        self._prepare_report_dependencies()

    def _get_fk_group_by_queryset(self, filtered_qs):
        """Return the related-model queryset for a ForeignKey group_by field."""
        ids = filtered_qs.values_list(self.group_by_field_attname).distinct()
        # uses the same logic that is in Django's query.py when fields is empty in values() call
        concrete_fields = [f.name for f in self.group_by_field.related_model._meta.concrete_fields]
        # add database columns that are not already in concrete_fields
        final_fields = concrete_fields + list(set(self.get_database_columns()) - set(concrete_fields))
        return self.group_by_field.related_model.objects.filter(
            **{f"{self.group_by_field.target_field.name}__in": ids}
        ).values(*final_fields)

    def prepare_queryset(self, queryset):
        if self.crosstab_precomputed:
            self._build_precomputed_crosstab_data(queryset)
            self._crosstab_parsed_columns = self.get_crosstab_parsed_columns()

            if not self.group_by:
                return [{}]
            filtered_qs = self._apply_queryset_options(queryset)
            if type(self.group_by_field) is ForeignKey:
                return self._get_fk_group_by_queryset(filtered_qs)
            return filtered_qs.values(self.group_by_field_attname).distinct()

        if self.group_by_custom_querysets:
            return [{"__index__": i} for i, v in enumerate(self.group_by_custom_querysets)]
        elif self.group_by:
            main_queryset = self._apply_queryset_options(queryset)
            if type(self.group_by_field) is ForeignKey:
                return self._get_fk_group_by_queryset(main_queryset)
            else:
                return main_queryset.distinct().values(self.group_by_field_attname)

        return [{}]

    def _remove_order(self, main_queryset):
        """
        Remove order_by from the main queryset
        :param main_queryset:
        :return:
        """
        # if main_queryset.query.order_by:
        main_queryset = main_queryset.order_by()
        return main_queryset

    def _apply_queryset_options(self, query, fields=None):
        """
        Apply the filters to the main queryset which will computed results be mapped to
        :param query:
        :param fields:
        :return:
        """
        filters = {}
        if self.date_field:
            filters = {
                f"{self.start_date_field_name}__gte": self.start_date,
                f"{self.end_date_field_name}__lte": self.end_date,
            }
        filters.update(self.kwargs_filters)

        if filters:
            query = query.filter(**filters)
        if self.q_filters:
            query = query.filter(*self.q_filters)
        if fields:
            return query.values(*fields)
        return query.values()

    def _apply_precomputed_queryset_options(self, query):
        """Apply filters for precomputed crosstab data fetch, using __gte/__lte boundaries."""
        filters = {}
        if self.date_field:
            filters = {
                f"{self.start_date_field_name}__gte": self.start_date,
                f"{self.end_date_field_name}__lte": self.end_date,
            }
        filters.update(self.kwargs_filters)
        if filters:
            query = query.filter(**filters)
        if self.q_filters:
            query = query.filter(*self.q_filters)
        return query.values()

    def _build_precomputed_crosstab_data(self, queryset):
        """Pre-fetch all rows and build the precomputed crosstab lookup dict."""
        filtered_qs = self._apply_precomputed_queryset_options(queryset)
        rows = filtered_qs.values(self.group_by_field_attname, self.crosstab_field, *self.crosstab_columns)

        crosstab_values_set = set()
        for row in rows:
            group_key = str(row[self.group_by_field_attname])
            crosstab_val = str(row[self.crosstab_field])
            crosstab_values_set.add(row[self.crosstab_field])

            if group_key not in self._precomputed_crosstab_data:
                self._precomputed_crosstab_data[group_key] = {}
            self._precomputed_crosstab_data[group_key][crosstab_val] = {col: row[col] for col in self.crosstab_columns}

        if not self.crosstab_ids:
            self.crosstab_ids = sorted(crosstab_values_set)

    def _construct_crosstab_filter(self, col_data, queryset_filters=None):
        """
        In charge of adding the needed crosstab filter, specific to the case of is_remainder or not
        :param col_data:
        :return:
        """
        if queryset_filters:
            return queryset_filters[0], queryset_filters[1]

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
        gte, lt = f"{self.date_field}__gte", f"{self.date_field}__lt"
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
                    group_by=self.group_by,
                    report_model=self.report_model,
                    date_field=self.date_field,
                    queryset=self.queryset,
                    group_by_custom_querysets=self.group_by_custom_querysets,
                )

                q_filters = None
                date_filter = {}
                if self.start_date_field_name:
                    date_filter[f"{self.start_date_field_name}__gte"] = col_data.get("start_date", self.start_date)
                if self.end_date_field_name:
                    date_filter[f"{self.end_date_field_name}__lt"] = col_data.get("end_date", self.end_date)

                date_filter.update(self.kwargs_filters)
                if window == "crosstab" or col_data.get("computation_flag", "") == "crosstab":
                    q_filters, kw_filters = col_data["queryset_filters"]
                    date_filter.update(kw_filters)

                # A period whose opening balance covers what the one before closed on carries that balance forward.
                key = klass, str(col_data.get("id"))
                previous, closing = closings.pop(key, (None, None))
                start, end = date_filter.get(gte), date_filter.get(lt)
                until_end = {lookup: value for lookup, value in date_filter.items() if lookup != gte}
                opening = q_filters, {**until_end, lt: start}, getattr(start, "fold", 0)
                with contextlib.suppress(TypeError):  # a start and an end that do not compare close on nothing
                    if start <= end:
                        closings[key] = report_class, (q_filters, until_end, getattr(end, "fold", 0))
                carry = previous._carry_forward(report_class) if closing == opening else {}
                report_class.init_preparation(q_filters, date_filter, **carry)
                self.report_fields_classes[name] = report_class

    # @staticmethod
    def get_primary_key_name(self, model):
        if self.group_by_custom_querysets:
            return "__index__"
        for field in model._meta.fields:
            if field.primary_key:
                return field.attname
        return ""

    def _get_record_data(self, obj, columns):
        """
        the function is run for every obj in the main_queryset
        :param obj: current row
        :param: columns： The columns we iterate on
        :return: a dict object containing all needed data
        """

        data = {}
        group_by_val = None
        if self.group_by_custom_querysets:
            group_by_val = str(obj["__index__"])

        elif self.group_by:
            if self.group_by_field.related_model and "__" not in self.group_by:
                primary_key_name = self.get_primary_key_name(self.group_by_field.related_model)
            else:
                primary_key_name = self.group_by_field_attname

            column_data = obj.get(primary_key_name, obj.get("id"))
            group_by_val = str(column_data)

        for window, window_cols in columns:
            for col_data in window_cols:
                name = col_data["name"]

                if col_data.get("source", "") == "precomputed_crosstab":
                    crosstab_val = col_data["crosstab_value"]
                    crosstab_col = col_data["crosstab_column"]
                    group_data = self._precomputed_crosstab_data.get(group_by_val, {})
                    data[name] = group_data.get(crosstab_val, {}).get(crosstab_col, 0)

                elif col_data.get("source", "") in ("attribute_field", "container_class_attribute_field"):
                    data[name] = col_data["ref"](obj, data)

                elif (
                    col_data.get("source", "") == "magic_field" and (self.group_by or self.group_by_custom_querysets)
                ) or (not (self.group_by or self.group_by_custom_querysets)):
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
        data = [format_row(get_record_data(obj, all_columns)) for obj in main_queryset]
        return data

    def _default_format_row(self, row_obj):
        """
        Hook where you can format row values like properly format a date
        :param row_obj:
        :return:
        """
        return row_obj

    @staticmethod
    def check_columns(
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

        group_by_model = None
        if group_by_custom_querysets and "__index__" not in columns:
            columns.insert(0, "__index__")

        if group_by:
            try:
                group_by_field = next(x for x in report_model._meta.get_fields() if x.name == group_by.split("__")[0])
            except StopIteration:
                raise ImproperlyConfigured(
                    f"ReportView {caller}: Could not find the group_by field: `{group_by}` in "
                    f"report_model: `{report_model}`"
                )
            if group_by_field.is_relation:
                group_by_model = group_by_field.related_model
            else:
                group_by_model = report_model

        parsed_columns = []
        for col in columns:
            options = {}
            if type(col) is tuple:
                col, options = col

            if col in ["__time_series__", "__crosstab__"]:
                #     These are placeholder not real computation field
                continue

            magic_field_class = None
            attribute_field = None
            is_container_class_attribute = False

            if isinstance(col, str):
                attribute_field = getattr(caller, col, None)
                if attribute_field is None:
                    is_container_class_attribute = True
                    attribute_field = getattr(container_class, col, None)

            elif issubclass(col, ComputationField):
                magic_field_class = col

            try:
                magic_field_class = magic_field_class or field_registry.get_field_by_name(col)
            except KeyError:
                magic_field_class = None

            if attribute_field:
                col_data = {
                    "name": col,
                    "verbose_name": getattr(attribute_field, "verbose_name", col),
                    "source": "container_class_attribute_field" if is_container_class_attribute else "attribute_field",
                    "ref": attribute_field,
                    "type": "text",
                }
            elif magic_field_class:
                # a magic field
                col_data = {
                    "name": magic_field_class.name,
                    "verbose_name": magic_field_class.verbose_name,
                    "source": "magic_field",
                    "ref": magic_field_class,
                    "type": magic_field_class.type,
                    "is_summable": magic_field_class.is_summable,
                }
            else:
                # A database field
                if group_by_custom_querysets and col == "__index__":
                    # group by custom queryset special case: which is the index
                    col_data = {
                        "name": col,
                        "verbose_name": caller.group_by_custom_querysets_column_verbose_name,
                        "source": "database",
                        "ref": "",
                        "type": "text",
                    }
                    col_data.update(options)
                    parsed_columns.append(col_data)
                    continue

                model_to_use = group_by_model if group_by and "__" not in group_by else report_model
                group_by_str = str(group_by)
                if "__" in group_by_str:
                    related_model = get_field_from_query_text(group_by, model_to_use).related_model
                    model_to_use = related_model if related_model else model_to_use

                try:
                    if "__" in col:
                        # A traversing link order__client__email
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

                col_data = {
                    "name": col,
                    "verbose_name": getattr(field, "verbose_name", col),
                    "source": "database",
                    "ref": field,
                    "type": "choice" if field.choices else field.get_internal_type(),
                }
            col_data.update(options)
            parsed_columns.append(col_data)
        return parsed_columns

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
        parsed = self._parsed_columns + self._time_series_parsed_columns + self._crosstab_parsed_columns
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

        for index, dt in enumerate(series):
            for col in cols:
                magic_field_class = None

                if isinstance(col, str):
                    magic_field_class = field_registry.get_field_by_name(col)
                elif issubclass(col, ComputationField):
                    magic_field_class = col

                _values.append(
                    {
                        "name": magic_field_class.name + "TS" + dt[1].strftime("%Y%m%d"),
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
            if self._crosstab_parsed_columns:
                for parsed_col in self._crosstab_parsed_columns:
                    parsed_col = parsed_col.copy()
                    parsed_col["name"] = parsed_col["name"] + "TS" + dt[1].strftime("%Y%m%d")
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
        series = series or self.time_series_pattern
        start_date = start_date or self.start_date
        end_date = end_date or self.end_date
        _values = []

        if series:
            if series == "custom":
                return self.get_custom_time_series_dates()
            try:
                time_delta = TIME_SERIES_DELTAS[series]
            except KeyError:
                raise NotImplementedError(f'"{series}" is not implemented for time_series_pattern')

            done = False

            while not done:
                to_date = start_date + time_delta
                _values.append((start_date, to_date))
                start_date = to_date
                if to_date >= end_date:
                    done = True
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
                    magic_field_class = field_registry.get_field_by_name(col)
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
        """The last day a time series period covers: its ``end_date`` bound is exclusive."""
        if isinstance(end, datetime.datetime):
            return (end - datetime.timedelta(microseconds=1)).date()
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
        data = {
            "report_slug": report_slug or self.__class__.__name__,
            "data": self.rows_to_columns(data, columns_data),
            "columns": columns_data,
            "metadata": self.get_metadata(),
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
        return self._apply_queryset_options(queryset, self.get_database_columns())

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

    def _apply_queryset_options(self, query, fields=None):
        """
        Apply the filters to the main queryset which will computed results be mapped to
        :param query:
        :param fields:
        :return:
        """
        filters = {}
        if self.date_field:
            filters = {
                f"{self.start_date_field_name}__gte": self.start_date,
                f"{self.end_date_field_name}__lte": self.end_date,
            }
        filters.update(self.kwargs_filters)

        if filters:
            query = query.filter(**filters)
        if fields:
            return query.values(*fields)
        return query

    def _get_record_data(self, obj, columns):
        """
        the function is run for every obj in the main_queryset
        :param obj: current row
        :param: columns： The columns we iterate on
        :return: a dict object containing all needed data
        """

        data = {}
        group_by_val = None
        if self.group_by:
            if self.group_by_field.related_model and "__" not in self.group_by:
                primary_key_name = self.get_primary_key_name(self.group_by_field.related_model)
            else:
                primary_key_name = self.group_by_field_attname

            column_data = obj.get(primary_key_name, obj.get("id"))
            group_by_val = str(column_data)

        for window, window_cols in columns:
            for col_data in window_cols:
                name = col_data["name"]

                if col_data.get("source", "") == "attribute_field":
                    data[name] = col_data["ref"](self, obj, data)
                    # changed line
                elif col_data.get("source", "") == "container_class_attribute_field":
                    data[name] = col_data["ref"](obj)

                elif (col_data.get("source", "") == "magic_field" and self.group_by) or (
                    self.time_series_pattern and not self.group_by
                ):
                    source = self._report_fields_dependencies[window].get(name, False)
                    if source:
                        computation_class = self.report_fields_classes[source]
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
                    data[name] = obj[name]
        return data

    def _remove_order(self, main_queryset):
        return main_queryset


def _sanitize_crosstab_key(value):
    """Sanitize a crosstab value for use in column names. Replace non-alphanumeric chars with underscores."""
    import re

    return re.sub(r"[^a-zA-Z0-9_]", "_", str(value))

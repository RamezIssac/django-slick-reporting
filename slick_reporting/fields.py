from __future__ import annotations

import copy
import datetime
from typing import ClassVar
from warnings import warn

from django.core.exceptions import ImproperlyConfigured
from django.db.models import Q, Sum
from django.template.defaultfilters import date as date_filter
from django.utils.translation import gettext_lazy as _

from .registry import field_registry


class ComputationField:
    """
    Computation field responsible for making the calculation unit
    """

    _field_registry = field_registry
    name = ""
    """The name to be used in the ReportGenerator"""

    calculation_field = "value"
    """the Field to compute on"""

    calculation_method = Sum
    """The computation Method"""

    verbose_name = None
    """Verbose name to be used in front end when needed"""

    requires = None
    """This can be a list of sibling classes,
    they will be asked to compute and their value would be available to you in the `resolve` method
    requires = [BasicCalculationA, BasicCalculationB]
    """

    type = "number"
    """Just a string describing what this computation field return, usually passed to frontend"""

    number_format = None
    """Per-field number format override. Dict with keys: decimal_places, use_locale, thousands_separator.
    None means use the global NUMBER_FORMAT setting."""

    is_summable = True
    """Indicate if this computation can be summed over. Useful to be passed to frontend or whenever needed"""

    report_model = None
    """The model on which the computation would occur"""

    queryset = None
    """The queryset on which the computation would occur"""

    group_by = None
    group_by_custom_querysets = None
    plus_side_q = None
    minus_side_q = None

    base_kwargs_filters = None
    base_q_filters = None

    _require_classes = None
    _debit_and_credit = True

    prevent_group_by = False
    """Will prevent group by calculation for this specific field, serves when you want to compute overall results"""

    def __new__(cls, *args, **kwargs):
        """
        This is where we register the class in the registry
        :param args:
        :param kwargs:
        :return:
        """
        if not cls.name:
            raise ValueError(f"ReportField {cls} must have a name")
        return super().__new__(cls)

    @classmethod
    def create(cls, method, field, name=None, verbose_name=None, is_summable=True, number_format=None):
        """
        Creates a ReportField class on the fly
        :param method: The computation Method to be used
        :param field: The field on which the computation would occur
        :param name: a name to refer to this field else where
        :param verbose_name: Verbose name
        :param is_summable:
        :param number_format: Optional dict to override global NUMBER_FORMAT for this field.
            Keys: decimal_places, use_locale, thousands_separator.
        :return:
        """
        if not name:
            name = name or f"{method.name.lower()}__{field}"
            assert name not in cls._field_registry.get_all_report_fields_names()

        verbose_name = verbose_name or f"{method.name} {field}"
        report_klass = type(
            f"ReportField_{name}",
            (cls,),
            {
                "name": name,
                "verbose_name": verbose_name,
                "calculation_field": field,
                "calculation_method": method,
                "is_summable": is_summable,
                "number_format": number_format,
            },
        )
        return report_klass

    def __init__(
        self,
        plus_side_q=None,
        minus_side_q=None,
        report_model=None,
        queryset=None,
        calculation_field=None,
        calculation_method=None,
        date_field="",
        group_by=None,
        group_by_custom_querysets=None,
    ):
        super().__init__()
        self.date_field = date_field
        self.report_model = self.report_model or report_model
        self.queryset = self.queryset or queryset
        self.queryset = self.report_model._default_manager.all() if self.queryset is None else self.queryset

        self.group_by_custom_querysets = self.group_by_custom_querysets or group_by_custom_querysets

        self.calculation_field = calculation_field if calculation_field else self.calculation_field
        self.calculation_method = calculation_method if calculation_method else self.calculation_method
        self.plus_side_q = self.plus_side_q or plus_side_q
        self.minus_side_q = self.minus_side_q or minus_side_q
        self.requires = self.requires or []
        self.group_by = self.group_by or group_by
        self._cache = None, None, None
        self._require_classes = self._get_required_classes()
        self._required_prepared_results = None

        self._debit_and_credit = bool(self.plus_side_q or self.minus_side_q)

    @classmethod
    def _get_required_classes(cls):
        requires = cls.requires or []
        return [field_registry.get_field_by_name(x) if isinstance(x, str) else x for x in requires]

    @staticmethod
    def get_group_key(row, group_by):
        """Return the key a grouped result is stored and looked up under.
        One field name gives the value as a str; a tuple or list of names gives a tuple of str."""
        if isinstance(group_by, str):
            return str(row[group_by])
        return tuple(str(row[name]) for name in group_by)

    def apply_aggregation(self, queryset, group_by=""):
        annotation = self.calculation_method(self.calculation_field)
        if self.group_by_custom_querysets:
            return queryset.aggregate(annotation)
        elif group_by:
            fields = [group_by] if isinstance(group_by, str) else group_by
            queryset = queryset.values(*fields).annotate(annotation)
            queryset = {self.get_group_key(x, group_by): x for x in queryset}
        else:
            queryset = queryset.aggregate(annotation)
        return queryset

    def init_preparation(self, q_filters=None, kwargs_filters=None, _carried_requirements=None, **kwargs):
        """
        Called by the generator to prepare the calculation of this field + it's requirements
        :param q_filters:
        :param kwargs_filters:
        :param _carried_requirements: the requirements `_carry_forward` prepared from the period before
        :param kwargs:
        :return:
        """
        kwargs_filters = kwargs_filters or {}

        required_prepared_results = _carried_requirements or self._prepare_required_computations(
            q_filters, kwargs_filters.copy()
        )
        queryset = self.get_queryset()
        if self.group_by_custom_querysets:
            debit_results, credit_results = self.prepare_custom_group_by_queryset(q_filters, kwargs_filters, **kwargs)
        else:
            debit_results, credit_results = self.prepare(
                q_filters,
                kwargs_filters,
                queryset,
                self.group_by,
                self.prevent_group_by,
                **kwargs,
            )
        self._cache = debit_results, credit_results
        self._required_prepared_results = required_prepared_results

    def prepare_custom_group_by_queryset(self, q_filters=None, kwargs_filters=None, **kwargs):
        debit_output, credit_output = [], []
        for index, queryset in enumerate(self.group_by_custom_querysets):
            debit, credit = self.prepare(q_filters, kwargs_filters, queryset, **kwargs)
            if debit:
                debit_output.append(debit)
            if credit:
                credit_output.append(credit)
        return debit_output, credit_output

    def prepare(
        self,
        q_filters: list | object = None,
        kwargs_filters: dict | None = None,
        main_queryset=None,
        group_by: str | None = None,
        prevent_group_by=None,
        **kwargs,
    ):
        """
        This is the first hook where you can customize the calculation away from the Django Query aggregation method
        This method is called with all available arguments, so you can prepare the results for the whole set and save
        it in a local cache (like self._cache) .
        The flow will later call the method `resolve`,  giving you the id, for you to return it respective calculation

        :param q_filters:
        :param kwargs_filters:
        :param main_queryset:
        :param group_by:
        :param prevent_group_by:
        :param kwargs:
        :return:
        """

        queryset = main_queryset.all()
        group_by = "" if prevent_group_by else group_by
        credit_results = None

        if q_filters:
            if type(q_filters) is Q:
                q_filters = [q_filters]
            queryset = queryset.filter(*q_filters)
        if kwargs_filters:
            queryset = queryset.filter(**kwargs_filters)

        debit_results = None
        if self.plus_side_q or not self._debit_and_credit:
            if self.plus_side_q:
                queryset = queryset.filter(*self.plus_side_q)
            debit_results = self.apply_aggregation(queryset, group_by)

        if self.minus_side_q:
            queryset = main_queryset.all()
            if kwargs_filters:
                queryset = queryset.filter(**kwargs_filters)
            if q_filters:
                queryset = queryset.filter(*q_filters)
            queryset = queryset.filter(*self.minus_side_q)
            credit_results = self.apply_aggregation(queryset, group_by)

        return debit_results, credit_results

    def _carry_forward(self, into):
        """Return the `init_preparation` arguments of `into`, this field over the period that starts where this one
        ends: each opening balance plus this period's movements. Empty when a hook or an attribute can change that sum.
        """
        hooks = ("init_preparation", "prepare", "apply_aggregation", "get_queryset")
        same = ("calculation_field", "calculation_method", "plus_side_q", "minus_side_q", "group_by")
        same += ("prevent_group_by", "base_q_filters", "base_kwargs_filters", "date_field", "queryset")
        carried = {}
        for name, required in (self._required_prepared_results or {}).items():
            opening = required["instance"]
            if (
                self.calculation_method is not Sum
                or self.group_by_custom_querysets
                or opening._require_classes
                or any(getattr(opening, attr) != getattr(self, attr) for attr in same)
                or any(getattr(type(self), hook) is not getattr(ComputationField, hook) for hook in hooks)
                or any(getattr(type(opening), hook) is not getattr(FirstBalanceField, hook) for hook in hooks)
                or (query := self.get_queryset().query).distinct
                or query.group_by
            ):
                return {}
            following = copy.copy(opening)
            following.queryset = into.queryset
            following._cache = tuple(map(self._add_sums, opening._cache, self._cache))
            carried[name] = {**required, "instance": following}
        return {"_carried_requirements": carried} if carried else {}

    def _add_sums(self, opening, movements):
        """Add two prepared results of this field's Sum as the database would: None is a sum over no value."""
        alias = Sum(self.calculation_field).default_alias

        def add(row, other):
            """Merge two rows of one group, adding their sums."""
            a, b = row.get(alias), other.get(alias)
            return {**other, **row, alias: b if a is None else a if b is None else a + b}

        if opening is None:  # a side this field does not compute
            return None
        if self.prevent_group_by or not self.group_by:
            return add(opening, movements)
        return {key: add(opening.get(key, {}), movements.get(key, {})) for key in opening.keys() | movements.keys()}

    def get_queryset(self):
        queryset = self.queryset
        if self.base_q_filters:
            queryset = queryset.filter(*self.base_q_filters)
        if self.base_kwargs_filters:
            queryset = queryset.filter(**self.base_kwargs_filters)
        return queryset.order_by()

    def _prepare_required_computations(
        self,
        q_filters=None,
        extra_filters=None,
    ):
        values = {}
        for required_klass in self._require_classes:
            dep = required_klass(
                self.plus_side_q,
                self.minus_side_q,
                self.report_model,
                date_field=self.date_field,
                group_by=self.group_by,
                queryset=self.queryset,
                group_by_custom_querysets=self.group_by_custom_querysets,
            )
            results = dep.init_preparation(q_filters, extra_filters)
            values[dep.name] = {"results": results, "instance": dep}
        return values

    def resolve(self, prepared_results, required_computation_results: dict, current_pk, current_row=None) -> float:
        """
        Reponsible for getting the exact data from the prepared value
        :param prepared_results: the returned data from prepare
        :param required_computation_results: the returned data from prepare
        :param current_pk: he value of group by id
        :param current_row: the row in iteration
        :return: a solid number or value
        """
        debit_value, credit_value = self.extract_data(prepared_results, current_pk)
        value = (debit_value or 0) - (credit_value or 0)
        return value

    def do_resolve(self, current_obj, current_row=None):
        prepared_result = self._cache
        dependencies_value = self._resolve_dependencies(current_obj)
        return self.resolve(prepared_result, dependencies_value, current_obj, current_row)

    def get_dependency_value(self, current_obj, name):
        """
        Get the values of the ReportFields specified in `requires`

        :param current_obj: the current object which we want the calculation for
        :param name: the name of the specific dependency you want.

        :return: a dict containing dependencies names as keys and their calculation as values
                 or a specific value if name is specified.
        """
        values = self._resolve_dependencies(current_obj, name=name)
        return values.get(name)

    def _resolve_dependencies(self, current_obj, name=None):
        dep_results = {}
        dependencies_value = self._required_prepared_results
        dependencies_value = dependencies_value or {}
        needed_values = [name] if name else dependencies_value.keys()
        for d in needed_values:
            d_instance = dependencies_value[d]["instance"]
            dep_results[d] = d_instance.do_resolve(current_obj)
        return dep_results

    def extract_data(self, prepared_results, current_obj):
        group_by = "" if self.prevent_group_by else (self.group_by or self.group_by_custom_querysets)
        annotation = f"{self.calculation_field.lower()}__{self.calculation_method.name.lower()}"

        cached_debit, cached_credit = prepared_results

        cached = [cached_debit, cached_credit]
        output = []
        for results in cached:
            value = 0
            if results:
                if not group_by:
                    x = next(iter(results.keys()))
                    value = results[x]
                elif self.group_by_custom_querysets:
                    value = results[int(current_obj)][annotation]
                else:
                    key = current_obj if isinstance(current_obj, tuple) else str(current_obj)
                    value = results.get(key, {}).get(annotation, 0)
            output.append(value)
        return output

    @classmethod
    def get_full_dependency_list(cls):
        """
        Get the full Hirearchy of dependencies and dependencies dependency.
        :return: List of dependecies classes
        """

        def get_dependency(field_class):
            dependencies = field_class._get_required_classes()
            klasses = []
            for klass in dependencies:
                klasses.append(klass)
                other = get_dependency(klass)
                if other:
                    klasses += other
            return klasses

        return get_dependency(cls)

    @classmethod
    def get_crosstab_field_verbose_name(cls, model, id):
        """
        Construct a verbose name for the crosstab field
        :param model: the model name
        :param id: the id of the current crosstab object
        :return: a verbose string
        """
        if id == "----":
            return _("The remainder")
        return f"{cls.verbose_name} {model} {id}"

    @classmethod
    def get_time_series_field_verbose_name(cls, date_period, index, dates, pattern):
        """
        Get the name of the verbose name of a computation field that's in a time_series.
        should be a mix of the date period of the column and it's verbose name.
        A monthly (annually) period from the 1st (1 January) is named by its month (year), another by its dates.
        :param date_period: a tuple of (start_date, end_date)
        :param index: the index of the current field in the whole dates to be calculated
        :param dates a list of tuples representing the start and the end date
        :param pattern it's the pattern name. monthly, daily, custom, ...
        :return: a verbose string
        """
        dt_format = "%Y/%m/%d"
        start, end = date_period[0], date_period[1]

        if pattern == "monthly" and start.day == 1:
            return f"{cls.verbose_name} {date_filter(start, 'F Y')}"
        elif pattern == "annually" and (start.month, start.day) == (1, 1):
            return f"{cls.verbose_name} {date_filter(start, 'Y')}"
        elif pattern in ("monthly", "annually"):
            # The end is exclusive: the last day is the one before it, or the second before for a datetime.
            one = datetime.timedelta(seconds=1) if isinstance(end, datetime.datetime) else datetime.timedelta(days=1)
            last = end - one
            period = _("%(start)s to %(end)s") % {
                "start": date_filter(start, "j M Y"),
                "end": date_filter(last, "j M Y"),
            }
            return f"{cls.verbose_name} {period}"
        elif pattern == "daily":
            return f"{cls.verbose_name} {start.strftime(dt_format)}"
        elif pattern == "weekly":
            return f' {cls.verbose_name} {_("Week")} {index + 1} {start.strftime(dt_format)}'

        return f"{cls.verbose_name} {start.strftime(dt_format)} - {end.strftime(dt_format)}"


class FirstBalanceField(ComputationField):
    name = "__fb__"
    verbose_name = _("opening balance")

    def prepare(
        self,
        q_filters: list | object = None,
        kwargs_filters: dict | None = None,
        main_queryset=None,
        group_by: str | None = None,
        prevent_group_by=None,
        **kwargs,
    ):
        extra_filters = kwargs_filters or {}
        if self.date_field:
            from_date_value = extra_filters.pop(f"{self.date_field}__gte", None)
            if from_date_value is None:
                raise ImproperlyConfigured(
                    f"{self.name} computes the balance before the report start from a `{self.date_field}__gte` "
                    f"date lookup, which the containment date_filter provides."
                )
            extra_filters[f"{self.date_field}__lt"] = from_date_value
        return super().prepare(q_filters, kwargs_filters, main_queryset, group_by, prevent_group_by, **kwargs)

    def resolve(self, prepared_results, required_computation_results: dict, current_pk, current_row=None) -> float:
        if not self.date_field:
            return 0
        return super().resolve(prepared_results, required_computation_results, current_pk, current_row)


field_registry.register(FirstBalanceField)


class TotalReportField(ComputationField):
    name = "__total__"
    verbose_name = _("Sum of value")


field_registry.register(TotalReportField)


class BalanceReportField(ComputationField):
    name = "__balance__"
    verbose_name = _("Closing Total")
    requires: ClassVar[list] = ["__fb__"]

    def resolve(self, prepared_results, required_computation_results: dict, current_pk, current_row=None) -> float:
        result = super().resolve(prepared_results, required_computation_results, current_pk, current_row)
        fb = required_computation_results.get("__fb__") or 0

        return result + fb


field_registry.register(BalanceReportField)


class PercentageToTotalBalance(ComputationField):
    requires: ClassVar[list] = [BalanceReportField]
    name = "__percent_to_total_balance__"
    verbose_name = _("%")

    prevent_group_by = True

    def resolve(self, prepared_results, required_computation_results: dict, current_pk, current_row=None) -> float:
        result = super().resolve(prepared_results, required_computation_results, current_pk, current_row)
        return required_computation_results.get("__balance__") / result * 100


class CreditReportField(ComputationField):
    name = "__credit__"
    verbose_name = _("Credit")

    def resolve(self, prepared_results, required_computation_results: dict, current_pk, current_row=None) -> float:
        _debit_value, credit_value = self.extract_data(prepared_results, current_pk)
        return credit_value


field_registry.register(CreditReportField)


@field_registry.register
class DebitReportField(ComputationField):
    name = "__debit__"
    verbose_name = _("Debit")

    def resolve(self, prepared_results, required_computation_results: dict, current_pk, current_row=None) -> float:
        debit_value, _credit_value = self.extract_data(prepared_results, current_pk)
        return debit_value


@field_registry.register
class CreditQuantityReportField(ComputationField):
    name = "__credit_quantity__"
    verbose_name = _("Credit QTY")
    calculation_field = "quantity"
    is_summable = False

    def resolve(self, prepared_results, required_computation_results: dict, current_pk, current_row=None) -> float:
        _debit_value, credit_value = self.extract_data(prepared_results, current_pk)
        return credit_value


@field_registry.register
class DebitQuantityReportField(ComputationField):
    name = "__debit_quantity__"
    calculation_field = "quantity"
    verbose_name = _("Debit QTY")
    is_summable = False

    def resolve(self, prepared_results, required_computation_results: dict, current_pk, current_row=None) -> float:
        debit_value, _credit_value = self.extract_data(prepared_results, current_pk)
        return debit_value


class TotalQTYReportField(ComputationField):
    name = "__total_quantity__"
    verbose_name = _("Total QTY")
    calculation_field = "quantity"
    is_summable = False


field_registry.register(TotalQTYReportField)


class FirstBalanceQTYReportField(FirstBalanceField):
    name = "__fb_quantity__"
    verbose_name = _("Opening QTY")
    calculation_field = "quantity"
    is_summable = False


field_registry.register(FirstBalanceQTYReportField)


class BalanceQTYReportField(ComputationField):
    name = "__balance_quantity__"
    verbose_name = _("Closing QTY")
    calculation_field = "quantity"
    requires: ClassVar[list] = ["__fb_quantity__"]
    is_summable = False

    def resolve(self, prepared_results, required_computation_results: dict, current_pk, current_row=None) -> float:
        result = super().resolve(prepared_results, required_computation_results, current_pk, current_row)
        fb = required_computation_results.get("__fb_quantity__") or 0
        return result + fb


field_registry.register(BalanceQTYReportField)


class SlickReportField(ComputationField):
    @staticmethod
    def warn():
        warn(
            "SlickReportField name is deprecated, please use ComputationField instead.",
            DeprecationWarning,
            stacklevel=2,
        )

    @classmethod
    def create(cls, method, field, name=None, verbose_name=None, is_summable=True, number_format=None):
        cls.warn()
        return super().create(method, field, name, verbose_name, is_summable, number_format=number_format)

    def __new__(cls, *args, **kwargs):
        cls.warn()
        return super().__new__(cls, *args, **kwargs)

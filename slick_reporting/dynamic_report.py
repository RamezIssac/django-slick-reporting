"""
Run an ad-hoc report from a JSON spec.

The spec uses the keys of ``slick_reporting.llm.executor.run_llm_report_config``. Every model and field path in it
is checked against an allowlist of models and the user's view permission before any query runs.
"""

import difflib
import re

from django import forms
from django.apps import apps
from django.core.exceptions import (
    FieldDoesNotExist,
    FieldError,
    ImproperlyConfigured,
    PermissionDenied,
    ValidationError,
)
from django.db.models import (
    BooleanField,
    CharField,
    DateField,
    ForeignKey,
    ForeignObjectRel,
    IntegerField,
    Model,
    Q,
    QuerySet,
    TextField,
)
from django.utils.hashable import make_hashable
from django.utils.text import format_lazy
from django.utils.translation import gettext_lazy as _

from .app_settings import SLICK_REPORTING_SETTINGS, SLICK_REPORTING_SETTINGS_DEFAULT, get_end_date, get_start_date
from .fields import ComputationField
from .generator import TIME_SERIES_DELTAS, ListViewReportGenerator, ReportGenerator
from .helpers import NUMBER_COLUMN_TYPES, end_of_day_if_date_only, get_field_from_query_text
from .llm.executor import _build_computation_field, prepare_filters
from .llm.introspection import REPORTABLE_METHODS, _model_to_catalog
from .registry import field_registry

__all__ = [
    "DEFAULT_EXCLUDED_MODELS",
    "DYNAMIC_REPORT_SPEC_SCHEMA",
    "describe_dynamic_report_models",
    "run_dynamic_report",
]

DEFAULT_EXCLUDED_MODELS = ("auth", "sessions")
MAX_TIME_SERIES_PERIODS = SLICK_REPORTING_SETTINGS_DEFAULT["MAX_TIME_SERIES_PERIODS"]
MAX_CROSSTAB_IDS = 50
MAX_COMPUTED_COLUMNS = 500
FILTER_LOOKUPS = {
    "exact",
    "iexact",
    "in",
    "gt",
    "gte",
    "lt",
    "lte",
    "range",
    "isnull",
    "contains",
    "icontains",
    "startswith",
    "istartswith",
    "endswith",
    "iendswith",
    "year",
    "month",
    "day",
}
COERCED_LOOKUPS = {"exact", "in", "gt", "gte", "lt", "lte", "range"}
RELATION_LOOKUPS = {"exact", "in", "gt", "gte", "lt", "lte", "isnull"}
# A time zone shifts the first and the last calendar year past the dates the database can hold.
DATE_PART_RANGES = {"year": (2, 9998), "month": (1, 12), "day": (1, 31)}
NONE_LOOKUPS = {"exact", "iexact", "in"}
SUMMABLE_METHODS = {"Sum", "Count"}
NUMERIC_ONLY_METHODS = {"Sum", "Avg"}
VALUE_FIELDS = (DateField, CharField, TextField)
COLUMN_NAME_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
TITLES = {
    "Sum": _("Total {field}"),
    "Avg": _("Average {field}"),
    "Min": _("Lowest {field}"),
    "Max": _("Highest {field}"),
}
DATE_TITLES = {**TITLES, "Min": _("Earliest {field}"), "Max": _("Latest {field}")}

_computation_schema = {
    "type": "object",
    "properties": {
        "method": {
            "enum": sorted(REPORTABLE_METHODS),
            "description": "Sum and Avg take a numeric field; Min and Max a numeric, date or text field.",
        },
        "field": {"type": "string", "description": "Field path on report_model, e.g. 'value' or 'order__total'."},
        "name": {"type": "string", "pattern": COLUMN_NAME_PATTERN.pattern},
        "verbose_name": {"type": "string"},
    },
    "required": ["method", "field"],
    "additionalProperties": False,
}
_computation_column_schema = {
    "oneOf": [
        _computation_schema,
        {"type": "string", "description": "A computation name from columns, or a registered one, e.g. '__total__'."},
    ]
}
_list_column_schema = {
    "type": "object",
    "description": "A titled column of a 'list' report.",
    "properties": {
        "field": {"type": "string", "description": "Field path on report_model, e.g. 'client__name'."},
        "verbose_name": {"type": "string", "description": "The column's title; default: the field's own name."},
    },
    "required": ["field"],
    "additionalProperties": False,
}
_scalar_schema = {"type": ["string", "number", "integer", "boolean", "null"]}

DYNAMIC_REPORT_SPEC_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "Dynamic report spec",
    "type": "object",
    "properties": {
        "report_model": {"type": "string", "description": "The model holding the rows, as 'app_label.ModelName'."},
        "kind": {
            "enum": ["aggregate", "list"],
            "default": "aggregate",
            "description": "'aggregate' computes columns per group_by value (one total row without group_by); "
            "'list' returns the matching report_model rows.",
        },
        "title": {"type": "string"},
        "group_by": {
            "type": "string",
            "description": "Field path on report_model to group rows by. Rows start with the group's label "
            "column: the group_by value, else the related model's 'name' or its text ('group_label').",
        },
        "empty_group_row": {
            "type": "string",
            "description": "The text of the last row, which holds the rows without a group_by value (null or an "
            "empty text) when there are any; default: 'Empty values'.",
        },
        "choice_labels": {
            "type": "boolean",
            "default": False,
            "description": "Show the values of choice and yes/no fields by their label, in the reader's language "
            "('Done', 'Yes'), not as stored ('done', true). Filters and crosstab_ids take the stored value.",
        },
        "columns": {
            "type": "array",
            "description": "Field paths (on the group_by related model when group_by is a foreign key, else on "
            "report_model) and computation columns. A 'list' report takes field paths, plain or titled.",
            # Readers take the methods from the first object here: _computation_schema stays before the others.
            "items": {"oneOf": [{"type": "string"}, _computation_schema, _list_column_schema]},
        },
        "total_columns": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Names of the numeric columns of a 'list' report to total over all its rows, also when "
            "fewer rows are shown. An 'aggregate' report totals its Sum and Count columns by itself.",
        },
        "date_field": {"type": "string", "description": "Date or datetime field path used by the date range."},
        "start_date": {"type": "string", "format": "date-time"},
        "end_date": {
            "type": "string",
            "format": "date-time",
            "description": "ISO date or datetime; a date-only value covers its whole day.",
        },
        "time_series_pattern": {"enum": sorted(TIME_SERIES_DELTAS)},
        "time_series_columns": {"type": "array", "items": _computation_column_schema},
        "crosstab_field": {"type": "string", "description": "Field path on report_model to pivot on."},
        "crosstab_ids": {
            "type": "array",
            "items": _scalar_schema,
            "maxItems": MAX_CROSSTAB_IDS,
            "description": "Values of crosstab_field to pivot on; default: every value in the filtered data.",
        },
        "crosstab_columns": {"type": "array", "items": _computation_column_schema},
        "crosstab_compute_remainder": {"type": "boolean", "default": False},
        "filters": {
            "type": "object",
            "description": "ORM filters: '<field path>[__<lookup>]' to a value; '__in' and '__range' take a list. "
            f"Lookups: {', '.join(sorted(FILTER_LOOKUPS))}.",
            "additionalProperties": {"oneOf": [_scalar_schema, {"type": "array", "items": _scalar_schema}]},
        },
    },
    "required": ["report_model"],
    "additionalProperties": False,
}


def _resolve_model(identifier):
    if isinstance(identifier, type) and issubclass(identifier, Model):
        return identifier
    try:
        return apps.get_model(identifier)
    except (LookupError, ValueError, TypeError, AttributeError):
        return None


def _label(model):
    return f"{model._meta.app_label}.{model._meta.object_name}"


def _column_name(column):
    return column["name"] if isinstance(column, dict) else column


def _is_value_of(field, item):
    """Whether the column of ``field``, or the key a relation points to, can be compared with ``item``."""
    field = getattr(field, "target_field", field)
    try:
        value = field.to_python(item)
        if isinstance(field, IntegerField):
            # The validators hold the column's range; Django 4.2 gives SQLite none, 64 bits bound every backend.
            field.run_validators(value)
            if not -(2**63) <= value < 2**63:
                return False
    except (ValidationError, TypeError, ValueError, AttributeError):
        return False
    return True


def _filter_shape_error(name, path, lookup, value):
    """The error of a filter value whose shape ``lookup`` does not take, else None."""
    values = value if isinstance(value, list) else [value]
    if lookup == "isnull":
        return None if isinstance(value, bool) else f"'{name}' takes true or false."
    if value is None and lookup not in NONE_LOOKUPS:
        return f"'{name}' takes a value; use '{path}__isnull' for empty values."
    if lookup == "range" and not (isinstance(value, list) and len(value) == 2):
        return f"'{name}' takes a list of two values."
    if lookup not in ("in", "range") and isinstance(value, (list, dict)):
        return f"'{name}' takes a single value."
    if lookup in DATE_PART_RANGES:
        low, high = DATE_PART_RANGES[lookup]
        if not all(isinstance(item, int) and low <= item <= high for item in values):
            return f"'{name}' takes an integer from {low} to {high}."
    return None


def _value_type(method, field, path):
    """Return ``(type, error)`` of ``method`` on ``field``: the field's type for a Min or Max of a date or text
    field, None for a number or a Count, and the error of a field the method does not take."""
    field_type = field.get_internal_type()
    if method == "Count" or field_type in NUMBER_COLUMN_TYPES:
        return None, None
    if method in NUMERIC_ONLY_METHODS:
        return None, f"{method} needs a numeric field; '{path}' is not numeric."
    if not isinstance(field, VALUE_FIELDS):
        return None, f"{method} needs a number, date or text field; '{path}' is a {field_type}."
    return field_type, None


def _relation_label(relation):
    """Name a relation in a title: a field by its verbose name, a reverse relation by its model, with the field it
    comes back through when that model relates back more than once: 'Transfer from warehouse'."""
    if not isinstance(relation, ForeignObjectRel):
        return relation.verbose_name
    related = relation.related_model
    back = [f for f in related._meta.get_fields() if not f.auto_created and f.related_model is relation.model]
    if len(back) > 1:
        return format_lazy("{} {}", related._meta.verbose_name, relation.field.verbose_name)
    return related._meta.verbose_name


def _title_relations(report_model, method, relation_names):
    """Follow ``relation_names`` from ``report_model``; return the model reached, the model whose rows a Count
    counts, and the labels of the relations a title shows."""
    model = rows_model = report_model
    relations = []
    for name in relation_names:
        relation = model._meta.get_field(name)
        model, label = relation.related_model, _relation_label(relation)
        if method == "Count" and (relation.one_to_many or relation.many_to_many):
            # Past a to-many relation, Count counts that model's rows; a first hop the rows already name is left out.
            rows_model = model
            if not relations and label == model._meta.verbose_name:
                continue
        relations.append(label)
    return model, rows_model, relations


def _computation_title(report_model, method, path):
    """Return the lazy title of ``method`` over ``path`` on a validated path: 'Total value', 'Number of sales'.
    The relations on the path, or the counted field, follow in brackets: 'Total value (order)'."""
    *relation_names, field_name = path.split("__")
    model, rows_model, relations = _title_relations(report_model, method, relation_names)
    field = model._meta.get_field(field_name)
    if method == "Count":
        title = format_lazy(_("Number of {rows}"), rows=rows_model._meta.verbose_name_plural)
        if not (field.primary_key and model is rows_model):
            relations.append(field.verbose_name)
    else:
        templates = DATE_TITLES if isinstance(field, DateField) else TITLES
        title = format_lazy(templates[method], field=field.verbose_name)
    if relations:
        title = format_lazy("{} (" + " / ".join(["{}"] * len(relations)) + ")", title, *relations)
    return title


def _series_periods(start_date, end_date, pattern, cap):
    """Count the ``pattern`` periods from start_date to end_date, up to ``cap`` + 1; None past the year 9999."""
    period_start, periods = start_date, 0
    try:
        while period_start < end_date and periods <= cap:
            period_start, periods = period_start + TIME_SERIES_DELTAS[pattern], periods + 1
    except (OverflowError, ValueError):
        return None
    return periods


class _ValueField(ComputationField):
    """A Min or Max of a date or text field: the value itself, None for a cell without rows."""

    def resolve(self, prepared_results, required_computation_results, current_pk, current_row=None):
        """Return the aggregate as the database gave it; the base class subtracts a credit side from it."""
        return self.extract_data(prepared_results, current_pk)[0] or None


def _build_field(column):
    """Build the computation field of a cleaned column; one carrying a ``type`` is a ``_ValueField``.
    A field path or a list column stays as it is."""
    if not isinstance(column, dict):
        return column
    klass = _build_computation_field(column)
    if column["type"]:
        klass = type(klass.__name__, (_ValueField, klass), {"type": column["type"]})
    return klass


class _SpecValidator:
    """Collects the errors of one spec, keyed by spec key."""

    def __init__(self, spec, request, allowed_models, excluded_models, scoped_models=()):
        self.spec = spec
        self.user = getattr(request, "user", None)
        if self.user is None:
            raise PermissionDenied("A request with a user is required.")
        self.allowed_models = None if allowed_models is None else self.resolve_models(allowed_models, "allowed_models")
        if excluded_models is None:
            raise ImproperlyConfigured("excluded_models: expected a list, got None.")
        self.excluded_apps = {entry for entry in excluded_models if isinstance(entry, str) and "." not in entry}
        for app_label in self.excluded_apps:
            try:
                apps.get_app_config(app_label)
            except LookupError:
                if app_label in DEFAULT_EXCLUDED_MODELS:
                    continue
                raise ImproperlyConfigured(f"excluded_models: unknown app label {app_label!r}") from None
        self.excluded_models = self.resolve_models(set(excluded_models) - self.excluded_apps, "excluded_models")
        self.scoped_models = set(scoped_models)
        self.relations = {}
        self.multi_valued_paths = set()
        self.errors = {}
        self.declared = {}

    @staticmethod
    def resolve_models(identifiers, argument):
        models = set()
        for identifier in identifiers:
            model = _resolve_model(identifier)
            if model is None:
                raise ImproperlyConfigured(f"{argument}: could not resolve {identifier!r}")
            models.add(model)
        return models

    def is_allowed(self, model):
        if model._meta.app_label in self.excluded_apps or model in self.excluded_models:
            return False
        return self.allowed_models is None or model in self.allowed_models

    def add_error(self, key, message, code="invalid"):
        self.errors.setdefault(key, []).append(ValidationError(message, code=code))

    def may_view(self, model):
        opts = model._meta
        return self.user.has_perm(f"{opts.app_label}.view_{opts.model_name}") or self.user.has_perm(
            f"{opts.app_label}.change_{opts.model_name}"
        )

    def check_model(self, model, key):
        if not self.is_allowed(model):
            self.add_error(key, f"Model {_label(model)} is not available for reports.", code="model_not_allowed")
            return False
        if not self.may_view(model):
            raise PermissionDenied(f"No view permission on {_label(model)}.")
        return True

    def usable_labels(self):
        """The labels of the models a spec may use."""
        candidates = self.allowed_models if self.allowed_models is not None else apps.get_models()
        return {_label(model) for model in candidates if self.is_allowed(model) and self.may_view(model)}

    def resolve_path(self, model, path, key, prefix=""):
        """
        Return the concrete field at the end of ``path``, or None after recording an error.

        With a ``prefix`` (the path from the report model to ``model``), traversed relations land in ``relations``.
        """
        if not isinstance(path, str) or not all(path.split("__")):
            self.add_error(key, f"Expected a field path, got {path!r}.")
            return None
        parts = path.split("__")
        for index, part in enumerate(parts):
            try:
                field = model._meta.get_field(part)
            except FieldDoesNotExist:
                self.add_error(key, f"Unknown field '{part}' on {_label(model)} (in '{path}').", code="unknown_field")
                return None
            related_model = getattr(field, "related_model", None)
            if related_model is not None and not self.check_model(related_model, key):
                return None
            if related_model is not None and not self.record_relation(field, path, key, prefix, parts[: index + 1]):
                return None
            if index < len(parts) - 1:
                if related_model is None:
                    self.add_error(key, f"'{part}' in '{path}' is not a relation.", code="unknown_field")
                    return None
                model = related_model
            elif not getattr(field, "concrete", False):
                self.add_error(key, f"'{path}' is not a database column.", code="unknown_field")
                return None
        return field

    def record_relation(self, field, path, key, prefix, parts):
        """Record a traversed relation; reject one into a scoped model that the pk subquery cannot scope."""
        relation_path = None if prefix is None else prefix + "__".join(parts)
        if relation_path is not None and (field.one_to_many or field.many_to_many):
            self.multi_valued_paths.add(relation_path)
        crosses_multi_valued = relation_path is None or any(
            relation_path == multi or relation_path.startswith(f"{multi}__") for multi in self.multi_valued_paths
        )
        if field.related_model in self.scoped_models and crosses_multi_valued:
            self.add_error(
                key,
                f"'{path}' reaches {_label(field.related_model)}, which has a base queryset, through a reverse, "
                "many-to-many or registered field relation.",
                code="model_not_allowed",
            )
            return False
        if relation_path is not None:
            self.relations[relation_path] = field.related_model
        return True

    def named_computation(self, report_model, column, key):
        """Validate a computation named by string: one declared in columns, or a registered field and the
        fields it requires; return it, or None after recording an error."""
        if column in self.declared:
            return self.declared[column]
        if column not in field_registry.get_all_report_fields_names():
            self.add_error(key, f"'{column}' is not named in columns or registered.", code="unknown_field")
            return None
        pending, seen = [field_registry.get_field_by_name(column)], set()
        while pending:
            klass = pending.pop()
            seen.add(klass)  # pragma: no mutate
            # A registered field may read its own model, which must pass the same checks.
            own_queryset = getattr(klass, "queryset", None)  # pragma: no mutate
            field_model = klass.report_model or (own_queryset.model if own_queryset is not None else report_model)
            if field_model is not report_model and not self.check_model(field_model, key):
                return None
            if field_model is not report_model and field_model in self.scoped_models:
                self.add_error(
                    key,
                    f"'{column}' reads {_label(field_model)}, which has a base queryset.",
                    code="model_not_allowed",
                )
                return None
            prefix = "" if field_model is report_model else None
            self.resolve_path(field_model, klass.calculation_field, key, prefix)
            pending.extend(required for required in klass._get_required_classes() if required not in seen)
        return column

    def computation(self, report_model, column, key):
        """Validate a computation column; return a ComputationField class name or config dict."""
        if isinstance(column, str):
            return self.named_computation(report_model, column, key)
        if not isinstance(column, dict):
            self.add_error(key, f"Expected a computation object, got {column!r}.")
            return None
        unknown = set(column) - set(_computation_schema["properties"])
        if unknown:
            self.add_error(key, f"Unknown computation keys: {', '.join(sorted(unknown))}.")
            return None
        method = column.get("method")
        if not isinstance(method, str) or method not in REPORTABLE_METHODS:
            self.add_error(key, f"Unknown method {method!r}; use one of {', '.join(sorted(REPORTABLE_METHODS))}.")
            return None
        field = self.resolve_path(report_model, column.get("field"), key)
        if field is None:
            return None
        value_type, error = _value_type(method, field, column["field"])
        if error:
            self.add_error(key, error)
            return None
        name = column.get("name") or f"{method.lower()}__{column['field']}"
        if not isinstance(name, str) or not COLUMN_NAME_PATTERN.match(name):
            self.add_error(key, f"Column name {name!r} must be a Python identifier.")
            return None
        return {
            **column,
            "name": name,
            "verbose_name": column.get("verbose_name") or _computation_title(report_model, method, column["field"]),
            "is_summable": method in SUMMABLE_METHODS,
            "type": value_type,
        }

    def computations(self, report_model, key, required=False):
        columns = self.spec.get(key) or []
        if not isinstance(columns, list):
            self.add_error(key, "Expected a list.")
            return []
        if required and not columns:
            self.add_error(key, "At least one computation column is required.", code="required")
        cleaned = [self.computation(report_model, column, key) for column in columns]
        self.check_unique_names(cleaned, key)
        return cleaned

    def list_column(self, report_model, column):
        """Validate a list report's column, a field path or ``{"field", "verbose_name"}``; return it as the
        generator takes it: the path, or the path and its options when it has a title of its own."""
        if isinstance(column, str):
            path, title = column, None
        elif isinstance(column, dict) and "field" in column and set(column) <= set(_list_column_schema["properties"]):
            path, title = column["field"], column.get("verbose_name")
        else:
            message = "A 'list' report takes field paths, or {'field': <path>, 'verbose_name': <title>}"
            self.add_error("columns", f"{message}, got {column!r}.")
            return None
        if title is not None and not isinstance(title, str):
            self.add_error("columns", f"The verbose_name of '{path}' must be a text, got {title!r}.")
        if self.resolve_path(report_model, path, "columns") is None:
            return None
        return (path, {"verbose_name": title}) if title else path

    def list_columns(self, report_model, columns):
        """Validate the keys and the columns of a list report; return its columns and the ones to total."""
        for key in ("group_by", "time_series_pattern", "crosstab_field", *TIME_SERIES_KEYS, *CROSSTAB_KEYS):
            if self.spec.get(key):
                self.add_error(key, "A 'list' report takes columns, total_columns, dates and filters only.")
        if not columns:
            self.add_error("columns", "At least one column is required.", code="required")
        cleaned = [self.list_column(report_model, column) for column in columns]
        paths = [column[0] if isinstance(column, tuple) else column for column in cleaned]
        self.check_unique_names(paths, "columns")
        return {"columns": cleaned, "total_columns": self.total_columns(report_model, paths)}

    def total_columns(self, report_model, paths):
        """Validate the names of the list columns to total, numeric ones among ``paths``; return them."""
        names = self.spec.get("total_columns") or []
        if not isinstance(names, list):
            self.add_error("total_columns", "Expected a list of column names.")
            return []
        for name in names:
            if name is None or name not in paths:
                self.add_error("total_columns", f"{name!r} is not one of the columns.")
                continue
            field = get_field_from_query_text(name, report_model)
            error = _value_type("Sum", field, name)[1]
            if error or field.choices:
                self.add_error("total_columns", error or f"'{name}' holds choices, which do not add up.")
        return names

    def check_unique_names(self, columns, key):
        seen = set()
        for column in columns:
            name = _column_name(column)
            if name in (None, "__time_series__", "__crosstab__"):
                continue
            if name in seen:
                self.add_error(key, f"Column name {name!r} is used more than once.")
            seen.add(name)

    def boolean(self, key):
        """Return the spec's true or false under ``key``, false by default; any other value is an error."""
        value = self.spec.get(key, False)
        if not isinstance(value, bool):
            self.add_error(key, "Expected true or false.")
        return value

    def date(self, key):
        value = self.spec.get(key)
        if value in (None, ""):
            return None
        try:
            return forms.DateTimeField().clean(end_of_day_if_date_only(value) if key == "end_date" else value)
        except ValidationError as error:
            self.errors.setdefault(key, []).extend(error.error_list)
        except (TypeError, ValueError, AttributeError):
            self.add_error(key, f"Expected an ISO date or datetime, got {value!r}.")
        return None

    def filters(self, report_model):
        """Validate the spec's filters; return them with the labels of relation values resolved to ids."""
        filters = self.spec.get("filters") or {}
        if not isinstance(filters, dict):
            self.add_error("filters", "Expected an object of field lookups.")
            return {}
        cleaned = {}
        for name, value in filters.items():
            path, lookup = self.split_filter(report_model, name)
            if lookup not in FILTER_LOOKUPS:
                message = f"Unknown lookup '{lookup}' in '{name}'; use one of {', '.join(sorted(FILTER_LOOKUPS))}."
                self.add_error("filters", message, code="unknown_lookup")
                continue
            field = self.resolve_path(report_model, path, "filters")
            if field is not None:
                cleaned[name] = self.filter_value(report_model, field, value, name=name, path=path, lookup=lookup)
        return cleaned

    @staticmethod
    def split_filter(model, name):
        """Split a filter name where its field path ends, fields first as the ORM does: ('client__name', 'like')."""
        parts = name.split("__")
        for index, part in enumerate(parts):
            try:
                field = model._meta.get_field(part)
            except FieldDoesNotExist:
                # A known lookup closing a relation path applies to it; resolve_path() reports any other name.
                closes_relation = index and index == len(parts) - 1 and part in FILTER_LOOKUPS
                return ("__".join(parts[:index]), part) if closes_relation else (name, "exact")
            if field.related_model is None:
                return "__".join(parts[: index + 1]), "__".join(parts[index + 1 :]) or "exact"
            model = field.related_model
        return name, "exact"

    def filter_value(self, report_model, field, value, *, name, path, lookup):
        """Check a filter's lookup and value against ``field``; return the value, a relation's labels as ids."""
        related = field.related_model
        if related is not None and lookup not in RELATION_LOOKUPS:
            message = (
                f"Lookup '{lookup}' does not apply to the relation '{path}'; use one of "
                f"{', '.join(sorted(RELATION_LOOKUPS))}, or filter a field of {_label(related)}."
            )
            self.add_error("filters", message, code="invalid_lookup")
            return value
        if lookup in DATE_PART_RANGES and not isinstance(field, DateField):
            message = f"Lookup '{lookup}' needs a date field; '{path}' is a {field.get_internal_type()}."
            self.add_error("filters", message, code="invalid_lookup")
            return value
        shape_error = _filter_shape_error(name, path, lookup, value)
        if shape_error:
            self.add_error("filters", shape_error)
        if shape_error or lookup not in COERCED_LOOKUPS:
            return value
        if related is not None:
            # A label naming no row stays a label, which the ORM rejects with a raw error.
            value = prepare_filters(report_model, {name: value})[1].get(name, value)
        for item in value if isinstance(value, list) else [value]:
            if _is_value_of(field, item):
                continue
            if related is None:
                self.add_error("filters", f"{item!r} is not a valid value for '{path}'.")
            else:
                hint = "pass an id or its exact name."
                self.add_error("filters", f"{item!r} matches no {_label(related)} (in '{name}'); {hint}")
        return value

    def crosstab_ids(self, field, crosstab_field):
        """Check crosstab_ids against the crosstab field; return the list."""
        crosstab_ids = self.spec.get("crosstab_ids") or []
        if not isinstance(crosstab_ids, list) or len(crosstab_ids) > MAX_CROSSTAB_IDS:
            self.add_error("crosstab_ids", f"Expected a list of at most {MAX_CROSSTAB_IDS} values.")
        elif field is not None:
            for item in crosstab_ids:
                if not _is_value_of(field, item):
                    self.add_error("crosstab_ids", f"{item!r} is not a valid value for '{crosstab_field}'.")
        return crosstab_ids


def _group_label_column(group_by, group_by_field):
    """The column naming each group: the group_by value, else the related model's 'name' or its str()."""
    related_model = getattr(group_by_field, "related_model", None)
    if related_model is None:
        return group_by
    # The generator reads related-model rows for a direct ForeignKey only.
    if "__" in group_by or type(group_by_field) is not ForeignKey:
        return None
    if any(field.name == "name" for field in related_model._meta.concrete_fields):
        return "name"
    return "group_label"


TIME_SERIES_KEYS = ("time_series_columns",)
CROSSTAB_KEYS = ("crosstab_ids", "crosstab_columns", "crosstab_compute_remainder")


def _clean_spec(spec, request, allowed_models, excluded_models, max_time_series_periods, scoped_models):
    """Validate ``spec``; return the report kind, the generator keyword arguments, relations and series periods."""
    if not isinstance(spec, dict):
        raise ValidationError({"spec": ValidationError("Expected a JSON object.", code="invalid")})
    validator = _SpecValidator(spec, request, allowed_models, excluded_models, scoped_models)
    unknown = set(spec) - set(DYNAMIC_REPORT_SPEC_SCHEMA["properties"])
    for key in sorted(unknown):
        validator.add_error(key, "Unknown spec key.", code="unknown_key")

    report_model = _resolve_model(spec.get("report_model") or "")
    if report_model is None:
        # Match on the model name: a wrong app label ('cash.Expense' for 'expense.Expense') is the usual slip.
        labels = {label.rpartition(".")[2].lower(): label for label in sorted(validator.usable_labels())}
        closest = difflib.get_close_matches(str(spec.get("report_model")).rpartition(".")[2].lower(), labels)
        hint = f"did you mean {labels[closest[0]]!r}?" if closest else "use 'app_label.ModelName'."
        validator.add_error("report_model", f"Unknown model {spec.get('report_model')!r}; {hint}")
        raise ValidationError(validator.errors)
    if not validator.check_model(report_model, "report_model"):
        raise ValidationError(validator.errors)

    kind = spec.get("kind") or "aggregate"
    if kind not in ("aggregate", "list"):
        validator.add_error("kind", "Use 'aggregate' or 'list'.")

    date_field = spec.get("date_field") or None
    if date_field:
        field = validator.resolve_path(report_model, date_field, "date_field")
        if field is not None and field.get_internal_type() not in ("DateField", "DateTimeField"):
            validator.add_error("date_field", f"'{date_field}' is not a date or datetime field.")
    start_date, end_date = validator.date("start_date"), validator.date("end_date")
    if (start_date or end_date) and not date_field:
        validator.add_error("date_field", "start_date and end_date need a date_field.", code="required")
    if date_field and not validator.errors:
        # Defaults go through the same field so both dates share the USE_TZ awareness.
        start_date = start_date or forms.DateTimeField().clean(get_start_date())
        end_date = end_date or forms.DateTimeField().clean(get_end_date())
        if start_date > end_date:
            validator.add_error("end_date", "end_date is before start_date.")
    filters = validator.filters(report_model)

    config = {
        "report_model": report_model,
        "date_field": date_field,
        "start_date": start_date,
        "end_date": end_date,
        "kwargs_filters": filters,
        "choice_labels": validator.boolean("choice_labels"),
    }
    series_periods = 1
    columns = spec.get("columns") or []
    if not isinstance(columns, list):
        validator.add_error("columns", "Expected a list.")
        columns = []

    if kind == "list":
        config.update(validator.list_columns(report_model, columns))
    else:
        if spec.get("total_columns"):
            message = "An 'aggregate' report totals its Sum and Count columns; total_columns is for a 'list' report."
            validator.add_error("total_columns", message)
        group_by = spec.get("group_by") or None
        group_by_field = validator.resolve_path(report_model, group_by, "group_by") if group_by else None
        if group_by_field is not None and "__" not in group_by:
            # A foreign key's column name ('client_id') groups by the relation, as 'client' does.
            group_by = group_by_field.name
        # As in ReportGenerator.check_columns: plain columns live on the group_by related model, if any.
        column_model = getattr(group_by_field, "related_model", None) or report_model
        cleaned_columns = []
        for column in columns:
            is_plain = isinstance(column, str) and column not in field_registry.get_all_report_fields_names()
            if column in ("__time_series__", "__crosstab__"):
                cleaned_columns.append(column)
            elif is_plain and not group_by:
                validator.add_error("columns", f"Field column '{column}' needs a group_by.")
            elif is_plain:
                # A rejected group_by already carries the error; its columns cannot be resolved.
                if group_by_field is not None:
                    prefix = f"{group_by}__" if column_model is not report_model else ""
                    validator.resolve_path(column_model, column, "columns", prefix)
                cleaned_columns.append(column)
            else:
                cleaned_columns.append(validator.computation(report_model, column, "columns"))
        label = group_by_field is not None and _group_label_column(group_by, group_by_field)
        if label and label not in {_column_name(column) for column in cleaned_columns}:
            cleaned_columns.insert(0, label)
        validator.check_unique_names(cleaned_columns, "columns")
        validator.declared = {column["name"]: column for column in cleaned_columns if isinstance(column, dict)}
        config.update(group_by=group_by, columns=cleaned_columns)

        pattern = spec.get("time_series_pattern") or None
        crosstab_field = spec.get("crosstab_field") or None
        for key, keys, placeholder in (
            ("time_series_pattern", TIME_SERIES_KEYS, "__time_series__"),
            ("crosstab_field", CROSSTAB_KEYS, "__crosstab__"),
        ):
            if not spec.get(key) and (placeholder in columns or any(spec.get(dependent) for dependent in keys)):
                validator.add_error(key, f"{placeholder}, {', '.join(keys)} need a {key}.", code="required")
        if pattern:
            if not isinstance(pattern, str) or pattern not in TIME_SERIES_DELTAS:
                validator.add_error("time_series_pattern", f"Use one of {', '.join(sorted(TIME_SERIES_DELTAS))}.")
            elif not date_field:
                validator.add_error("date_field", "A time series needs a date_field.", code="required")
            elif start_date and end_date:
                series_periods = _series_periods(start_date, end_date, pattern, max_time_series_periods)
                if series_periods is None:
                    message = "The time series runs past the year 9999; use an earlier end_date."
                    validator.add_error("end_date", message)
                elif series_periods > max_time_series_periods:
                    validator.add_error(
                        "time_series_pattern",
                        f"More than {max_time_series_periods} periods; use a longer pattern or a shorter date range.",
                        code="too_many_periods",
                    )
            config.update(
                time_series_pattern=pattern,
                time_series_columns=validator.computations(report_model, "time_series_columns", required=True),
            )

        if crosstab_field:
            field = validator.resolve_path(report_model, crosstab_field, "crosstab_field")
            config.update(
                crosstab_field=crosstab_field,
                crosstab_ids=validator.crosstab_ids(field, crosstab_field),
                crosstab_compute_remainder=validator.boolean("crosstab_compute_remainder"),
                crosstab_columns=validator.computations(report_model, "crosstab_columns", required=True),
            )

    if validator.errors:
        raise ValidationError(validator.errors)
    return kind, config, validator.relations, series_periods


def _empty_group_row(spec, kind):
    """Return the generator's ``empty_group_row`` for the spec: its text, or True for the default one.
    Raise for a value that is not a text, and for a text on a list report."""
    text = spec.get("empty_group_row")
    if text is not None and (kind == "list" or not isinstance(text, str)):
        message = "Expected a text, on an 'aggregate' report."
        raise ValidationError({"empty_group_row": ValidationError(message, code="invalid")})
    return text or True


def _choice_labels(field):
    """Return the label of each value of a choice or yes/no field, empty for any other field."""
    if field.choices:
        return dict(make_hashable(field.flatchoices))
    if isinstance(field, BooleanField):
        messages = SLICK_REPORTING_SETTINGS["MESSAGES"]
        return {True: messages["yes"], False: messages["no"]}
    return {}


def _show_choice_labels(generator, response):
    """Replace the choice and yes/no values in ``response`` by their labels, in the reader's language. The stored
    values stay in its ``data`` under ``<column>__raw``, which is not a column."""
    fields = {column["name"]: column["ref"] for column in generator.parsed_columns if column["source"] == "database"}
    data, empty_row = response["data"], response["metadata"]["empty_group_row"]
    for column in response["columns"]:
        name, raw_name = column["name"], f"{column['name']}__raw"
        labels = _choice_labels(fields[name]) if name in fields else {}
        if not labels:
            continue
        if raw_name in data:
            message = f"choice_labels keeps the stored values of '{name}' under '{raw_name}'; rename that column."
            raise ValidationError({"columns": ValidationError(message, code="invalid")})
        column["type"] = "choice"
        shown, data[raw_name] = data[name], list(data[name])
        for index, value in enumerate(data[raw_name]):
            if index == empty_row:
                # The row of the records without a group value holds a text, not a stored value.
                data[raw_name][index] = None
            elif make_hashable(value) in labels:
                shown[index] = str(labels[make_hashable(value)])


class _DynamicReportGenerator(ReportGenerator):
    """Without crosstab_ids, pivots on the crosstab values in the report rows; labels relations with str(), and
    choices with their label when ``choice_labels`` is set."""

    def __init__(self, scopes, choice_labels=False, **kwargs):
        self.scopes = scopes
        self.choice_labels = choice_labels
        super().__init__(**kwargs)

    def _parse(self):
        field_name = self.crosstab_field
        if field_name and not self.crosstab_ids:
            rows = self.queryset.exclude(**{f"{field_name}__isnull": True}).order_by()
            rows = self._apply_queryset_options(rows, [field_name]).distinct()[: MAX_CROSSTAB_IDS + 1]
            if len(rows) > MAX_CROSSTAB_IDS:
                message = f"More than {MAX_CROSSTAB_IDS} values in the data; pass crosstab_ids or narrow the filters."
                raise ValidationError({"crosstab_ids": ValidationError(message, code="too_many_ids")})
            self.crosstab_ids = sorted(row[field_name] for row in rows)
        self.crosstab_labels = {}
        field = get_field_from_query_text(field_name, self.report_model) if field_name else None
        if field is not None and field.is_relation:
            related = self.scopes.get(field.related_model, field.related_model._default_manager.all())
            objects = related.in_bulk(self.crosstab_ids, field_name=field.target_field.name)
            self.crosstab_labels = {str(key): str(obj) for key, obj in objects.items()}
        elif field is not None and self.choice_labels:
            self.crosstab_labels = {str(key): str(label) for key, label in _choice_labels(field).items()}
        super()._parse()

    def group_label(self, row, data):
        model = self.group_by_field.related_model
        return str(model(**{field.attname: row[field.name] for field in model._meta.concrete_fields}))

    def get_crosstab_field_verbose_name(self, computation_class, model, id):
        label = self.crosstab_labels.get(str(id))
        if label is None:
            return super().get_crosstab_field_verbose_name(computation_class, model, id)
        return f"{computation_class.verbose_name} {label}"


def _resolve_base_querysets(base_querysets):
    scopes = {}
    for identifier, queryset in (base_querysets or {}).items():
        model = _resolve_model(identifier)
        if model is None or not isinstance(queryset, QuerySet) or queryset.model is not model:
            raise ImproperlyConfigured(f"base_querysets: {identifier!r} needs a QuerySet of that model.")
        scopes[model] = queryset
    return scopes


def _build_generator(kind, config, scopes, choice_labels):
    """Return the generator of a validated spec, with the filter labels of ``config`` as ids and its computation
    columns as fields."""
    q_filters, config["kwargs_filters"] = prepare_filters(config["report_model"], config["kwargs_filters"])
    for key in ("columns", "time_series_columns", "crosstab_columns"):
        if key in config:
            config[key] = [_build_field(column) for column in config[key]]
    if kind == "list":
        return ListViewReportGenerator(q_filters=q_filters, **config)
    return _DynamicReportGenerator(scopes, choice_labels, q_filters=q_filters, **config)


def run_dynamic_report(
    spec,
    request,
    allowed_models=None,
    excluded_models=DEFAULT_EXCLUDED_MODELS,
    base_querysets=None,
    max_time_series_periods=None,
):
    """
    Validate ``spec`` (see ``DYNAMIC_REPORT_SPEC_SCHEMA``) against the models the user may view, narrowed by
    ``allowed_models`` and ``excluded_models``, and run it; return the full response. ``base_querysets`` maps a
    model to the queryset its rows come from, also when the spec reaches it through a relation.
    ``max_time_series_periods`` replaces the ``MAX_TIME_SERIES_PERIODS`` setting for this run.
    """
    if max_time_series_periods is None:
        max_time_series_periods = SLICK_REPORTING_SETTINGS["MAX_TIME_SERIES_PERIODS"]
    scopes = _resolve_base_querysets(base_querysets)
    kind, config, relations, series_periods = _clean_spec(
        spec, request, allowed_models, excluded_models, max_time_series_periods, scopes
    )
    report_model, choice_labels = config["report_model"], config.pop("choice_labels")
    config["empty_group_row"] = _empty_group_row(spec, kind)
    try:
        main_queryset = scopes.get(report_model, report_model._default_manager.all())
        scope = Q()
        for path, model in relations.items():
            if model in scopes:
                scope &= Q(**{f"{path}__in": scopes[model]}) | Q(**{f"{path}__isnull": True})
        if scope:
            scoped_pks = report_model._default_manager.filter(scope).values("pk")
            main_queryset = main_queryset.filter(pk__in=scoped_pks)
        config["main_queryset"] = main_queryset
        generator = _build_generator(kind, config, scopes, choice_labels)
        crosstab_width = len(generator.crosstab_ids) + int(bool(config.get("crosstab_compute_remainder")))
        computed = (
            len(config.get("columns", []))
            + series_periods * len(config.get("time_series_columns", []))
            + series_periods * crosstab_width * len(config.get("crosstab_columns", []))
        )
        if computed > MAX_COMPUTED_COLUMNS:
            message = f"The report would compute {computed} columns, above {MAX_COMPUTED_COLUMNS}."
            raise ValidationError({"spec": ValidationError(message, code="too_large")})
        data = generator.get_report_data()
        response = generator.get_full_response(
            data=data,
            report_slug="dynamic_report",
            chart_settings=[],
            default_chart_title=spec.get("title") or report_model._meta.verbose_name_plural,
        )
        if choice_labels:
            _show_choice_labels(generator, response)
        return response
    except (FieldDoesNotExist, FieldError, ImproperlyConfigured, KeyError, ValueError, TypeError) as error:
        raise ValidationError({"spec": ValidationError(str(error), code="invalid_spec")}) from error
    except ValidationError as error:
        # A value the ORM rejects while querying arrives without an error_dict.
        if hasattr(error, "error_dict"):
            raise
        raise ValidationError({"filters": error.error_list}) from error


def describe_dynamic_report_models(request, allowed_models=None, excluded_models=DEFAULT_EXCLUDED_MODELS):
    """
    Describe the models a spec may use: fields with their types and relations, in the shape of the llm catalog.

    Only models the user may view, narrowed by ``allowed_models`` and ``excluded_models``, are listed; relations
    to other models are left out.
    """
    validator = _SpecValidator({}, request, allowed_models, excluded_models)
    usable_labels = validator.usable_labels()
    catalog = []
    for label in sorted(usable_labels):
        entry = _model_to_catalog(apps.get_model(label))
        entry["fields"] = [
            field
            for field in entry["fields"]
            if not field["is_relation"] or field.get("related_model") in usable_labels
        ]
        catalog.append(entry)
    return catalog

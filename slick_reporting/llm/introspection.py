"""
Build a JSON-serializable catalog describing all of the reporting building
blocks available to the LLM assistant.

The catalog includes:
* the models listed in ``LLM_CATALOG_MODELS`` that the user may view (with fields, types, relations)
* available ComputationField classes
* time series patterns
* common aggregation methods exposed by django.db.models
"""

from django.apps import apps
from django.core.exceptions import ImproperlyConfigured
from django.db import models
from django.db.models import Avg, Count, Max, Min, Sum
from django.utils.module_loading import import_string

from ..app_settings import SLICK_REPORTING_SETTINGS, _get_naive_local_now
from ..registry import field_registry

NUMBER_FIELD_TYPES = {
    "AutoField",
    "BigAutoField",
    "IntegerField",
    "BigIntegerField",
    "SmallIntegerField",
    "PositiveIntegerField",
    "PositiveSmallIntegerField",
    "PositiveBigIntegerField",
    "FloatField",
    "DecimalField",
}

DATE_FIELD_TYPES = {
    "DateField",
    "DateTimeField",
}

RELATION_FIELD_TYPES = {
    "ForeignKey",
    "OneToOneField",
    "ManyToManyField",
}


def _is_numeric(field):
    return field.get_internal_type() in NUMBER_FIELD_TYPES


def _is_date(field):
    return field.get_internal_type() in DATE_FIELD_TYPES


def _is_relation(field):
    return field.get_internal_type() in RELATION_FIELD_TYPES


def _resolve_model(model_identifier):
    """
    Resolve a model from ``app_label.ModelName`` or a model class.
    Return ``None`` if the identifier cannot be resolved.
    """
    if isinstance(model_identifier, type) and issubclass(model_identifier, models.Model):
        return model_identifier
    if isinstance(model_identifier, str):
        try:
            return import_string(model_identifier)
        except ImportError:
            pass
        try:
            return apps.get_model(model_identifier)
        except (LookupError, ValueError, AttributeError):
            return None
    return None


def _field_is_reverse_relation(field):
    """Exclude auto-generated reverse relations like client->salestransaction."""
    return bool(getattr(field, "auto_created", False) and field.is_relation)


def _model_to_catalog(model):
    fields = []
    for field in model._meta.get_fields():
        if _field_is_reverse_relation(field):
            continue
        if not hasattr(field, "get_internal_type"):
            # Virtual private fields (e.g. GenericForeignKey) are not concrete
            # queryable fields and lack get_internal_type() on older Django.
            continue
        info = {
            "name": field.name,
            "type": field.get_internal_type(),
            "verbose_name": str(getattr(field, "verbose_name", field.name)),
            "is_numeric": _is_numeric(field),
            "is_date": _is_date(field),
            "is_relation": _is_relation(field),
        }
        if _is_relation(field):
            try:
                related = field.related_model
                info["related_model"] = f"{related._meta.app_label}.{related._meta.object_name}"
                info["related_verbose_name"] = str(related._meta.verbose_name)
            except AttributeError:
                pass
        fields.append(info)
    return {
        "identifier": f"{model._meta.app_label}.{model._meta.object_name}",
        "verbose_name": str(model._meta.verbose_name),
        "fields": fields,
    }


def _computation_fields_catalog():
    """List all registered ComputationField classes."""
    names = field_registry.get_all_report_fields_names()
    output = []
    for name in names:
        klass = field_registry.get_field_by_name(name)
        output.append(
            {
                "name": name,
                "verbose_name": getattr(klass, "verbose_name", name) or name,
                "calculation_field": getattr(klass, "calculation_field", ""),
                "calculation_method": getattr(klass, "calculation_method", "").__name__,
                "type": getattr(klass, "type", "number"),
                "is_summable": getattr(klass, "is_summable", True),
            }
        )
    return output


def _aggregation_methods_catalog():
    """Map aggregation method names to their import paths."""
    return [
        {"name": "Sum", "path": "django.db.models.Sum", "numeric_only": True},
        {"name": "Avg", "path": "django.db.models.Avg", "numeric_only": True},
        {"name": "Count", "path": "django.db.models.Count", "numeric_only": False},
        {"name": "Min", "path": "django.db.models.Min", "numeric_only": False},
        {"name": "Max", "path": "django.db.models.Max", "numeric_only": False},
    ]


REPORTABLE_METHODS = {"Sum": Sum, "Avg": Avg, "Count": Count, "Min": Min, "Max": Max}

TIME_SERIES_PATTERNS = [
    "daily",
    "weekly",
    "bi-weekly",
    "monthly",
    "quarterly",
    "semiannually",
    "annually",
    "custom",
]


def get_catalog_models():
    """
    Return the model classes of ``SLICK_REPORTING_SETTINGS["LLM_CATALOG_MODELS"]``, the only models the assistant reads.

    Raises ``ImproperlyConfigured`` when the setting is unset or names a model that does not resolve.
    """
    configured_models = SLICK_REPORTING_SETTINGS.get("LLM_CATALOG_MODELS")
    if not configured_models:
        raise ImproperlyConfigured(
            "The assistant has no models: list them in SLICK_REPORTING_SETTINGS['LLM_CATALOG_MODELS']."
        )
    resolved = []
    for identifier in configured_models:
        model = _resolve_model(identifier)
        if model is None:
            raise ImproperlyConfigured(f"LLM_CATALOG_MODELS: could not resolve {identifier!r}")
        resolved.append(model)
    return resolved


def build_reporting_catalog(request, models=None):
    """
    Build and return the catalog dictionary sent to the LLM.

    It lists the ``models`` (default: ``get_catalog_models()``) that ``request.user`` may view, with their relations
    to each other; ``auth`` and ``sessions`` models are left out.
    """
    from ..dynamic_report import describe_dynamic_report_models

    allowed_models = get_catalog_models() if models is None else models
    described = describe_dynamic_report_models(request, allowed_models=allowed_models)
    return {
        "models": described,
        "model_id_map": {
            entry["identifier"]: apps.get_model(entry["identifier"])._meta.pk.get_internal_type() for entry in described
        },
        "computation_fields": _computation_fields_catalog(),
        "aggregation_methods": _aggregation_methods_catalog(),
        "time_series_patterns": TIME_SERIES_PATTERNS,
        "today_iso": _get_naive_local_now().isoformat(),
    }


def resolve_aggregation_method(name):
    """Resolve a string like 'Sum' to the django aggregation class."""
    if isinstance(name, type):
        return name
    method = REPORTABLE_METHODS.get(name)
    if method is None:
        method = REPORTABLE_METHODS.get(getattr(name, "name", ""))
    return method

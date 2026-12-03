from django.apps import AppConfig


class DashboardConfig(AppConfig):
    """The dashboard of report widgets."""

    name = "slick_reporting.dashboard"
    label = "slick_reporting_dashboard"
    verbose_name = "Slick Reporting Dashboard"
    default_auto_field = "django.db.models.BigAutoField"

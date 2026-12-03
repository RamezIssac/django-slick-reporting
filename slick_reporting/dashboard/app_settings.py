from django.conf import settings


def dashboard_edit_allowed():
    """Whether users may edit dashboards (configurator, widget builder): ``SLICK_REPORTING_DASHBOARD_ALLOW_EDIT``.
    Defaults to True; False makes every user see the shared default dashboard, read-only."""
    return getattr(settings, "SLICK_REPORTING_DASHBOARD_ALLOW_EDIT", True)

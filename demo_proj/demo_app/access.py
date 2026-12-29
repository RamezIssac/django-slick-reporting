"""Who may read the demo's reports: ``SLICK_REPORTING_SETTINGS["REPORT_VIEW_ACCESS_FUNCTION"]``."""


def every_visitor(report_view, request=None):
    """Every visitor reads every demo report; the assistant asks with ``report_view`` None, its limits still hold."""
    return True

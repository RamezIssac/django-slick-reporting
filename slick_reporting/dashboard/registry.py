from inspect import isclass
from threading import Lock

from django.urls import get_resolver
from django.urls.resolvers import URLPattern, URLResolver


class DashboardReportRegistry:
    """
    Lazily walks the root URL resolver to discover all ReportView-backed URL patterns.
    Results are cached after first access.
    """

    def __init__(self):
        """Start with an empty cache."""
        self._cache = None
        self._lock = Lock()

    def _walk_patterns(self, patterns, namespace=None):
        """Collect the metadata of every named ReportView pattern under ``patterns``, recursing into includes."""
        results = []
        for pattern in patterns:
            if isinstance(pattern, URLResolver):
                full_namespace = ":".join(filter(None, [namespace, pattern.namespace])) or None
                results.extend(self._walk_patterns(pattern.url_patterns, full_namespace))
            elif isinstance(pattern, URLPattern) and pattern.name:
                results.extend(self._report_entry(pattern, namespace))
        return results

    def _report_entry(self, pattern, namespace):
        """The metadata of ``pattern`` in a one-item list when a ReportView serves it, else an empty list."""
        from slick_reporting.views import ReportViewBase

        view_class = getattr(pattern.callback, "view_class", None)
        if not (isclass(view_class) and issubclass(view_class, ReportViewBase)):
            return []
        return [
            {
                "url_name": f"{namespace}:{pattern.name}" if namespace else pattern.name,
                "title": view_class.get_report_title(),
                "report_slug": view_class.get_report_slug(),
                "description": getattr(view_class, "report_description", ""),
                "charts": self._get_report_charts(view_class),
            }
        ]

    @staticmethod
    def _get_report_charts(view_class):
        """Return the report's charts as [{id, title, type}], normalized by the generator as the front end sees them."""
        charts = view_class.report_generator_class.get_chart_settings(
            chart_settings=view_class.chart_settings or [],
            default_chart_title=view_class.get_report_title(),
        )
        return [{"id": c.get("id"), "title": c.get("title", ""), "type": c.get("type", "")} for c in charts]

    def get_report(self, url_name):
        """Return the cached metadata dict for a single report url_name, or None."""
        for report in self.get_available_reports():
            if report["url_name"] == url_name:
                return report
        return None

    def get_available_reports(self):
        """Metadata of every ReportView in the root URLconf, walked once and cached."""
        if self._cache is not None:
            return self._cache
        with self._lock:
            if self._cache is None:
                resolver = get_resolver()
                self._cache = self._walk_patterns(resolver.url_patterns)
        return self._cache

    def clear_cache(self):
        """Forget the walked reports, e.g. after the URLconf changed."""
        with self._lock:
            self._cache = None


report_registry = DashboardReportRegistry()

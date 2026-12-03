import json

from crispy_forms.utils import render_crispy_form
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponseForbidden, JsonResponse, QueryDict
from django.shortcuts import redirect
from django.urls import NoReverseMatch, resolve, reverse
from django.views.generic import TemplateView, View

from ..views import ReportViewBase
from .app_settings import dashboard_edit_allowed
from .models import Dashboard, DashboardWidget, SavedWidget
from .registry import report_registry

# Foreign keys that are noise in a user-facing filter builder.
INTERNAL_FKS = {"polymorphic_ctype_id", "owner_id", "lastmod_user_id", "created_by_id", "lastmod_by_id"}


def get_report_view(request, url_name):
    """Return the report view behind ``url_name``, set up for ``request``, or None when it names no report view."""
    try:
        view_class = resolve(reverse(url_name)).func.view_class
    except (NoReverseMatch, AttributeError):
        return None
    if not issubclass(view_class, ReportViewBase):
        return None
    view = view_class()
    view.setup(request)
    return view


def user_can_view_report(request, url_name):
    """True when ``url_name`` is a report view whose access test passes for ``request``."""
    view = get_report_view(request, url_name)
    return view is not None and view.test_func()


def user_widgets(request):
    """The SavedWidgets the user may place and edit: their own and the shared ones."""
    return SavedWidget.objects.filter(Q(owner=request.user) | Q(owner__isnull=True))


def user_widget(request, widget_id):
    """One of ``user_widgets()`` by primary key, or None."""
    return user_widgets(request).filter(pk=widget_id).first() if widget_id else None


def saved_widget_dict(widget):
    """Client-side representation of a SavedWidget, with its rendered widget HTML for the configurator preview."""
    return {
        "id": widget.pk,
        "name": widget.name,
        "report_url_name": widget.report_url_name,
        "chart_id": widget.chart_id,
        "display_chart": widget.display_chart,
        "display_table": widget.display_table,
        "column_span": widget.column_span,
        "extra_params": widget.extra_params,
        "shared": widget.owner_id is None,
        "html": widget.render(),
    }


def get_dashboard(user):
    """The user's personal dashboard, else the shared default.
    With editing disabled the shared default always wins: personal dashboards can then no longer be curated."""
    shared_default = Dashboard.objects.filter(user__isnull=True, is_default=True).first()
    if not dashboard_edit_allowed():
        return shared_default
    return Dashboard.objects.filter(user=user).first() or shared_default


def dashboard_context(request):
    """Context of the dashboard widgets template: the dashboard, its viewable placements and the edit URL."""
    dashboard = get_dashboard(request.user)
    placements = dashboard.widgets.select_related("saved_widget") if dashboard else []
    edit_url = None
    if dashboard_edit_allowed():
        try:
            edit_url = reverse("slick_reporting_dashboard:configurator")
        except NoReverseMatch:
            pass
    return {
        "dashboard": dashboard,
        "widgets": [p for p in placements if user_can_view_report(request, p.saved_widget.report_url_name)],
        "edit_url": edit_url,
    }


class RequireDashboardEditMixin:
    """Block the view when dashboard editing is disabled (read-only mode)."""

    def dispatch(self, request, *args, **kwargs):
        """Answer with ``edit_disabled_response()`` when editing is off."""
        if not dashboard_edit_allowed():
            return self.edit_disabled_response(request)
        return super().dispatch(request, *args, **kwargs)

    def edit_disabled_response(self, request):
        """The response sent when editing is off."""
        return HttpResponseForbidden("Dashboard editing is disabled.")


class DashboardView(LoginRequiredMixin, TemplateView):
    """The dashboard page: the user's dashboard, else the shared default."""

    template_name = "slick_reporting/dashboard/dashboard.html"

    def get_context_data(self, **kwargs):
        """Add the dashboard widgets context."""
        return {**super().get_context_data(**kwargs), **dashboard_context(self.request)}


class DashboardConfiguratorView(LoginRequiredMixin, RequireDashboardEditMixin, TemplateView):
    """Page to build widgets and arrange them on the user's dashboard."""

    template_name = "slick_reporting/dashboard/configurator.html"

    def edit_disabled_response(self, request):
        """Send the user to the read-only dashboard."""
        return redirect("slick_reporting_dashboard:dashboard")

    def get_context_data(self, **kwargs):
        """Add the current placements, the reports the user may view and the endpoint URLs."""
        ctx = super().get_context_data(**kwargs)
        widgets_ctx = dashboard_context(self.request)
        ctx["dashboard"] = widgets_ctx["dashboard"]
        ctx["current_widgets_json"] = [saved_widget_dict(p.saved_widget) for p in widgets_ctx["widgets"]]
        ctx["available_reports"] = [
            r for r in report_registry.get_available_reports() if user_can_view_report(self.request, r["url_name"])
        ]
        ctx["builder_form_url"] = reverse("slick_reporting_dashboard:builder_form")
        ctx["saved_widget_url"] = reverse("slick_reporting_dashboard:saved_widget")
        ctx["save_url"] = reverse("slick_reporting_dashboard:save")
        ctx["dashboard_url"] = reverse("slick_reporting_dashboard:dashboard")
        return ctx


class WidgetBuilderFormView(LoginRequiredMixin, RequireDashboardEditMixin, View):
    """The chosen report's filter form (crispy HTML, internal FKs dropped) and charts, for the widget builder.
    Pass ?report_url_name=... and optionally ?saved_widget_id=... to pre-fill from an existing widget."""

    def get(self, request, *args, **kwargs):
        """Answer with the filter form and the widget settings, from the saved widget when one is given."""
        report_url_name = request.GET.get("report_url_name", "").strip()
        view = get_report_view(request, report_url_name)
        if view is None:
            return JsonResponse({"status": "error", "message": "Unknown report"}, status=400)
        if not view.test_func():
            return JsonResponse({"status": "error", "message": "Forbidden"}, status=403)

        saved = user_widget(request, request.GET.get("saved_widget_id"))
        report = report_registry.get_report(report_url_name) or {}
        return JsonResponse(
            {
                "status": "ok",
                "form_html": self.render_filter_form(view, saved),
                "charts": report.get("charts", []),
                "report_title": report.get("title", ""),
                **self.widget_settings(saved, report),
            }
        )

    @staticmethod
    def render_filter_form(view, saved):
        """The report's filter form without internal FKs, pre-filled from the saved widget's query string."""
        report_hook = view.fkeys_filter_func_hook
        view.fkeys_filter_func_hook = lambda fkeys: {
            k: v for k, v in report_hook(fkeys).items() if k not in INTERNAL_FKS
        }
        # Empty dates mean the report's default (rolling) window unless the saved widget pinned them.
        initial = {"start_date": "", "end_date": ""}
        if saved:
            for key, values in QueryDict(saved.extra_params).lists():
                initial[key] = values if len(values) > 1 else values[0]
        form = view.get_form_class()(initial=initial)
        helper = form.get_crispy_helper()
        helper.form_tag = False
        return render_crispy_form(form, helper)

    @staticmethod
    def widget_settings(saved, report):
        """The builder settings of the saved widget, else the defaults for a new widget on ``report``."""
        if saved:
            return {
                "name": saved.name,
                "chart_id": saved.chart_id,
                "display_chart": saved.display_chart,
                "display_table": saved.display_table,
                "column_span": saved.column_span,
            }
        charts = report.get("charts") or [{}]
        return {
            "name": report.get("title", ""),
            "chart_id": charts[0].get("id", "0"),
            "display_chart": bool(report.get("charts")),
            "display_table": False,
            "column_span": 12,
        }


class SavedWidgetView(LoginRequiredMixin, RequireDashboardEditMixin, View):
    """JSON CRUD for reusable SavedWidgets (the widget library)."""

    def get(self, request, *args, **kwargs):
        """List the widgets the user may place whose report they may view."""
        widgets = [w for w in user_widgets(request) if user_can_view_report(request, w.report_url_name)]
        return JsonResponse({"status": "ok", "widgets": [saved_widget_dict(w) for w in widgets]})

    def post(self, request, *args, **kwargs):
        """Create, update (``id`` given) or delete (``action: "delete"``) a widget."""
        try:
            data = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({"status": "error", "message": "Invalid JSON"}, status=400)

        if data.get("action", "save") == "delete":
            return self.delete_widget(user_widget(request, data.get("id")))

        report_url_name = (data.get("report_url_name") or "").strip()
        name = (data.get("name") or "").strip()
        if not name or not user_can_view_report(request, report_url_name):
            return JsonResponse({"status": "error", "message": "Name and a valid report are required"}, status=400)

        try:
            column_span = int(data.get("column_span", 12))
        except (TypeError, ValueError):
            column_span = 12

        fields = {
            "name": name,
            "report_url_name": report_url_name,
            "chart_id": str(data.get("chart_id", "0")),
            "display_chart": bool(data.get("display_chart", True)),
            "display_table": bool(data.get("display_table", False)),
            "column_span": min(12, max(1, column_span)),
            "extra_params": (data.get("extra_params") or "").strip(),
        }

        widget = user_widget(request, data.get("id"))
        if widget is not None:
            for key, value in fields.items():
                setattr(widget, key, value)
            widget.save()
        else:
            widget = SavedWidget.objects.create(owner=request.user, **fields)

        return JsonResponse({"status": "ok", "widget": saved_widget_dict(widget)})

    @staticmethod
    def delete_widget(widget):
        """Delete ``widget`` unless it is missing or placed on a dashboard."""
        if widget is None:
            return JsonResponse({"status": "error", "message": "Not found"}, status=404)
        if widget.placements.exists():
            return JsonResponse(
                {"status": "error", "message": "Widget is in use on a dashboard; remove it there first."},
                status=409,
            )
        widget.delete()
        return JsonResponse({"status": "ok"})


class DashboardSaveView(LoginRequiredMixin, RequireDashboardEditMixin, View):
    """Persist the ordered list of SavedWidget placements on the user's dashboard."""

    def post(self, request, *args, **kwargs):
        """Replace the placements of the user's dashboard, creating the dashboard on first save."""
        try:
            data = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({"status": "error", "message": "Invalid JSON"}, status=400)

        with transaction.atomic():
            dashboard, _ = Dashboard.objects.get_or_create(
                user=request.user, defaults={"name": f"{request.user}'s Dashboard"}
            )
            dashboard.widgets.all().delete()
            for order, item in enumerate(data.get("widgets", [])):
                widget = user_widget(request, item.get("saved_widget_id"))
                if widget is not None:
                    DashboardWidget.objects.create(dashboard=dashboard, saved_widget=widget, order=order)
        return JsonResponse({"status": "ok"})


class AvailableReportsAPIView(LoginRequiredMixin, View):
    """JSON list of the report views the user may view."""

    def get(self, request, *args, **kwargs):
        """Return the reports with their charts."""
        reports = [r for r in report_registry.get_available_reports() if user_can_view_report(request, r["url_name"])]
        return JsonResponse({"reports": reports})

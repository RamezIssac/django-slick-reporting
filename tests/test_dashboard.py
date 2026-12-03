import json
import re
from unittest.mock import patch

from django.contrib.auth.models import User
from django.template import Context, Template
from django.test import RequestFactory, TestCase, override_settings
from django.urls import path, reverse

from slick_reporting.dashboard.models import Dashboard, DashboardWidget, SavedWidget
from slick_reporting.dashboard.registry import report_registry

from .models import Client
from .views import ProductClientSalesMatrix

MATRIX_URL = "/product_crosstab_client/"
MATRIX_CHARTS = [{"id": "0", "title": "awesome report title", "type": "pie"}]

# URLconf of a project that includes no dashboard URLs.
urlpatterns = [path("product_crosstab_client/", ProductClientSalesMatrix.as_view(), name="product_crosstab_client")]


class DashboardTestBase(TestCase):
    """A shared default dashboard holding one widget on a report with a pie chart."""

    @classmethod
    def setUpTestData(cls):
        """Create a superuser (may view reports), a plain user (may not) and the shared dashboard."""
        cls.admin = User.objects.create_superuser("admin", "admin@example.com", "pw")
        cls.plain = User.objects.create_user("plain", password="pw")
        cls.widget = SavedWidget.objects.create(
            name="Clients matrix",
            report_url_name="product_crosstab_client",
            display_table=True,
            column_span=6,
            extra_params="client_id=1",
        )
        cls.shared = Dashboard.objects.create(name="Main", is_default=True)
        DashboardWidget.objects.create(dashboard=cls.shared, saved_widget=cls.widget, order=0)

    def post_json(self, url_name, payload):
        """POST ``payload`` as JSON to a dashboard endpoint."""
        return self.client.post(
            reverse(f"slick_reporting_dashboard:{url_name}"), json.dumps(payload), content_type="application/json"
        )


class DashboardViewTest(DashboardTestBase):
    """The dashboard page picks one dashboard and renders its widgets through the report widget template."""

    def get_dashboard(self):
        """GET the dashboard page."""
        return self.client.get(reverse("slick_reporting_dashboard:dashboard"))

    def test_shared_default_renders_widget_template(self):
        """Each placement renders as a report widget with its URL, filters, title and width."""
        self.client.force_login(self.admin)
        response = self.get_dashboard()
        self.assertContains(response, f'data-report-url="{MATRIX_URL}"')
        self.assertContains(response, 'data-extra-params="client_id=1"')
        self.assertContains(response, "Clients matrix")
        self.assertContains(response, "col-lg-6")
        self.assertContains(response, "data-report-table")
        self.assertContains(response, reverse("slick_reporting_dashboard:configurator"))

    def test_personal_dashboard_wins_over_shared(self):
        """A user's own dashboard replaces the shared default."""
        mine = SavedWidget.objects.create(name="Monthly", report_url_name="report1", owner=self.admin)
        personal = Dashboard.objects.create(name="Mine", user=self.admin)
        DashboardWidget.objects.create(dashboard=personal, saved_widget=mine)
        self.client.force_login(self.admin)
        response = self.get_dashboard()
        self.assertContains(response, 'data-report-url="/report1/"')
        self.assertNotContains(response, MATRIX_URL)

    def test_shared_default_is_userless_and_flagged(self):
        """Another user's dashboard flagged default is not the shared one; an unflagged userless one is neither."""
        Dashboard.objects.all().delete()
        theirs = Dashboard.objects.create(name="Theirs", user=self.plain, is_default=True)
        DashboardWidget.objects.create(dashboard=theirs, saved_widget=self.widget)
        unflagged = Dashboard.objects.create(name="Draft")
        DashboardWidget.objects.create(
            dashboard=unflagged, saved_widget=SavedWidget.objects.create(name="Draft", report_url_name="report1")
        )
        self.client.force_login(self.admin)
        self.assertContains(self.get_dashboard(), "No widgets configured")

    def test_no_dashboard_at_all(self):
        """Without any dashboard the page shows the empty state."""
        Dashboard.objects.all().delete()
        self.client.force_login(self.admin)
        self.assertContains(self.get_dashboard(), "No widgets configured")

    @override_settings(SLICK_REPORTING_DASHBOARD_ALLOW_EDIT=False)
    def test_read_only_mode_shows_shared_default(self):
        """With editing off, the shared default shows even when a personal dashboard exists, with no edit link."""
        Dashboard.objects.create(name="Mine", user=self.admin)
        self.client.force_login(self.admin)
        response = self.get_dashboard()
        self.assertContains(response, MATRIX_URL)
        self.assertIsNone(response.context["edit_url"])

    def test_report_the_user_may_not_view_is_dropped(self):
        """A widget whose report fails the user's access test is not rendered."""
        self.client.force_login(self.plain)
        response = self.get_dashboard()
        self.assertNotContains(response, MATRIX_URL)
        self.assertContains(response, "No widgets configured")

    def test_unknown_report_is_dropped(self):
        """A widget pointing to a URL name that no longer exists is skipped."""
        gone = SavedWidget.objects.create(name="Gone", report_url_name="no-such-report")
        DashboardWidget.objects.create(dashboard=self.shared, saved_widget=gone, order=1)
        self.client.force_login(self.admin)
        response = self.get_dashboard()
        self.assertContains(response, MATRIX_URL)
        self.assertNotContains(response, "Gone")

    def test_login_required(self):
        """Anonymous users are sent to the login page."""
        self.assertEqual(self.get_dashboard().status_code, 302)


class DashboardTagTest(DashboardTestBase):
    """``{% slick_dashboard %}`` renders the same widgets inside any template, such as an admin index."""

    def render(self, user):
        """Render the tag for ``user``."""
        request = RequestFactory().get("/admin/")
        request.user = user
        return Template("{% load slick_dashboard_tags %}{% slick_dashboard %}").render(Context({"request": request}))

    def test_renders_saved_widget_html(self):
        """The tag output holds the widget exactly as ``SavedWidget.render()`` produces it."""
        html = self.render(self.admin)
        self.assertIn(self.widget.render(), html)
        self.assertIn(reverse("slick_reporting_dashboard:configurator"), html)

    def test_placements_load_in_one_query(self):
        """The shared default, the personal lookup and the placements with their widgets take three queries."""
        monthly = SavedWidget.objects.create(name="Monthly", report_url_name="report1")
        DashboardWidget.objects.create(dashboard=self.shared, saved_widget=monthly, order=1)
        with self.assertNumQueries(3):
            self.render(self.admin)

    def test_respects_report_access(self):
        """The tag drops widgets the user may not view."""
        self.assertNotIn(MATRIX_URL, self.render(self.plain))

    @override_settings(ROOT_URLCONF="tests.test_dashboard")
    def test_without_dashboard_urls(self):
        """Without the dashboard URLs the tag still renders the widgets, with no edit link."""
        html = self.render(self.admin)
        self.assertIn(MATRIX_URL, html)
        self.assertNotIn("Edit Dashboard", html)


class SavedWidgetRenderTest(TestCase):
    """``SavedWidget.render()`` passes its chart and display settings to the report widget template."""

    def test_chart_only(self):
        """The defaults show the first chart and no table."""
        html = SavedWidget(name="Monthly", report_url_name="report1").render()
        self.assertIn('data-chart-id="0"', html)
        self.assertIn("data-report-chart", html)
        self.assertNotIn("data-report-table", html)

    def test_table_only_with_chart_id(self):
        """A widget can pin a chart id and show the table without the chart."""
        widget = SavedWidget(
            name="Monthly", report_url_name="report1", chart_id="1", display_chart=False, display_table=True
        )
        html = widget.render()
        self.assertIn('data-chart-id="1"', html)
        self.assertNotIn("data-report-chart", html)
        self.assertIn("data-report-table", html)


class WidgetBuilderFormTest(DashboardTestBase):
    """The builder returns a report's own filter form and charts, for reports the user may view."""

    def get_form(self, **params):
        """GET the builder form endpoint."""
        return self.client.get(reverse("slick_reporting_dashboard:builder_form"), params)

    def test_unknown_or_non_report_url_name(self):
        """URL names that are missing or not report views answer 400."""
        self.client.force_login(self.admin)
        for url_name in ("no-such-report", "slick_reporting_dashboard:dashboard", "reports:plain"):
            response = self.get_form(report_url_name=url_name)
            self.assertEqual(
                (response.status_code, response.json()), (400, {"status": "error", "message": "Unknown report"})
            )

    def test_report_the_user_may_not_view(self):
        """A report failing the access test answers 403."""
        self.client.force_login(self.plain)
        response = self.get_form(report_url_name="product_crosstab_client")
        self.assertEqual((response.status_code, response.json()), (403, {"status": "error", "message": "Forbidden"}))

    def test_new_widget_defaults(self):
        """A new widget starts from the report title, its first chart, chart only and full width."""
        self.client.force_login(self.admin)
        data = self.get_form(report_url_name="product_crosstab_client").json()
        form_html = data.pop("form_html")
        expected = {
            "status": "ok",
            "charts": MATRIX_CHARTS,
            "report_title": "awesome report title",
            "name": "awesome report title",
            "chart_id": "0",
            "display_chart": True,
            "display_table": False,
            "column_span": 12,
        }
        self.assertEqual(data, expected)
        self.assertNotIn("<form", form_html)
        self.assertIn('name="client_id"', form_html)
        self.assertIn('name="start_date" value=""', form_html)
        self.assertIn('name="end_date" value=""', form_html)

    def test_report_without_charts(self):
        """A report without charts defaults to chart id "0" and no chart."""
        self.client.force_login(self.admin)
        data = self.get_form(report_url_name="report1").json()
        self.assertEqual((data["charts"], data["chart_id"], data["display_chart"]), ([], "0", False))

    def test_prefilled_from_saved_widget(self):
        """Editing a saved widget pre-fills its settings and its filters, single and repeated."""
        first, second = (Client.objects.create(name=f"Client {i}", notes="") for i in (1, 2))
        saved = SavedWidget.objects.create(
            name="Pinned",
            report_url_name="product_crosstab_client",
            chart_id="0",
            display_chart=False,
            column_span=4,
            extra_params=f"start_date=2026-01-01&client_id={first.pk}&client_id={second.pk}",
        )
        self.client.force_login(self.admin)
        data = self.get_form(report_url_name="product_crosstab_client", saved_widget_id=saved.pk).json()
        settings = {key: data[key] for key in ("name", "chart_id", "display_chart", "display_table", "column_span")}
        self.assertEqual(settings, {**settings, "name": "Pinned", "display_chart": False, "display_table": False})
        self.assertEqual(settings["column_span"], 4)
        self.assertRegex(data["form_html"], r'name="start_date" value="2026-01-01"')
        self.assertEqual(len(re.findall(r"<option value=\"\d+\" selected>", data["form_html"])), 2)

    def test_report_missing_from_registry(self):
        """A report view the registry does not list still gets its form, with empty report metadata."""
        self.client.force_login(self.admin)
        with patch.object(report_registry, "get_report", return_value=None):
            data = self.get_form(report_url_name="report1").json()
        self.assertEqual((data["charts"], data["report_title"], data["name"], data["chart_id"]), ([], "", "", "0"))

    def test_report_fk_hook_and_internal_fks(self):
        """The report's own FK hook applies, then internal FKs such as ``owner_id`` are dropped."""
        self.client.force_login(self.admin)
        data = self.get_form(report_url_name="builder-hook").json()
        self.assertEqual(data["chart_id"], "share")
        form_html = data["form_html"]
        self.assertIn('name="client_id"', form_html)
        self.assertNotIn('name="product_id"', form_html)
        self.assertNotIn('name="owner_id"', form_html)


class SavedWidgetViewTest(DashboardTestBase):
    """JSON CRUD of the widget library."""

    def test_list_holds_own_and_shared_with_html(self):
        """The list has the user's own and the shared widgets, not other users' private ones."""
        other = User.objects.create_superuser("other", "other@example.com", "pw")
        SavedWidget.objects.create(name="Private", report_url_name="report1", owner=other)
        mine = SavedWidget.objects.create(name="Mine", report_url_name="report1", owner=self.admin, column_span=3)
        self.client.force_login(self.admin)
        data = self.client.get(reverse("slick_reporting_dashboard:saved_widget")).json()
        self.assertEqual((data["status"], [w["name"] for w in data["widgets"]]), ("ok", ["Clients matrix", "Mine"]))
        expected = {
            "id": mine.pk,
            "name": "Mine",
            "report_url_name": "report1",
            "column_span": 3,
            "shared": False,
            "html": mine.render(),
        }
        self.assertEqual(data["widgets"][1], expected)

    def test_create_with_defaults(self):
        """A widget posted with a name and report only gets the default settings and its creator as owner."""
        self.client.force_login(self.admin)
        data = self.post_json("saved_widget", {"id": "", "name": " Monthly ", "report_url_name": "report1"}).json()
        widget = SavedWidget.objects.get(pk=data["widget"]["id"])
        self.assertEqual(data["status"], "ok")
        self.assertEqual(
            (widget.name, widget.owner, widget.chart_id, widget.display_chart, widget.display_table),
            ("Monthly", self.admin, "0", True, False),
        )
        self.assertEqual((widget.column_span, widget.extra_params), (12, ""))

    def test_create_with_settings(self):
        """Posted settings are stored; the width is kept within 1 and 12 columns."""
        self.client.force_login(self.admin)
        payload = {
            "name": "Monthly",
            "report_url_name": "report1",
            "chart_id": 2,
            "display_chart": False,
            "display_table": True,
            "column_span": 0,
            "extra_params": " start_date=2026-01-01 ",
        }
        widget = SavedWidget.objects.get(pk=self.post_json("saved_widget", payload).json()["widget"]["id"])
        self.assertEqual(
            (widget.chart_id, widget.display_chart, widget.display_table, widget.column_span, widget.extra_params),
            ("2", False, True, 1, "start_date=2026-01-01"),
        )

    def test_width_out_of_range_or_not_a_number(self):
        """A width over 12 becomes 12; a width that is not a number becomes 12."""
        self.client.force_login(self.admin)
        for column_span in (30, "wide"):
            payload = {"name": "Monthly", "report_url_name": "report1", "column_span": column_span}
            self.assertEqual(self.post_json("saved_widget", payload).json()["widget"]["column_span"], 12)

    def test_create_needs_a_name_and_a_viewable_report(self):
        """A widget without a name, or on a report the user may not view, is refused."""
        error = {"status": "error", "message": "Name and a valid report are required"}
        self.client.force_login(self.plain)
        response = self.post_json("saved_widget", {"name": "Matrix", "report_url_name": "product_crosstab_client"})
        self.assertEqual((response.status_code, response.json()), (400, error))
        self.client.force_login(self.admin)
        response = self.post_json("saved_widget", {"name": " ", "report_url_name": "report1"})
        self.assertEqual((response.status_code, response.json()), (400, error))

    def test_update_shared_widget(self):
        """A shared widget can be edited in place."""
        self.client.force_login(self.admin)
        payload = {"id": self.widget.pk, "name": "Renamed", "report_url_name": "product_crosstab_client"}
        self.post_json("saved_widget", payload)
        self.widget.refresh_from_db()
        self.assertEqual(self.widget.name, "Renamed")

    def test_delete(self):
        """A placed widget cannot be deleted, a missing one is not found, an unplaced one is deleted."""
        self.client.force_login(self.admin)
        in_use = self.post_json("saved_widget", {"action": "delete", "id": self.widget.pk})
        in_use_error = {"status": "error", "message": "Widget is in use on a dashboard; remove it there first."}
        self.assertEqual((in_use.status_code, in_use.json()), (409, in_use_error))
        missing = self.post_json("saved_widget", {"action": "delete", "id": 0})
        self.assertEqual((missing.status_code, missing.json()), (404, {"status": "error", "message": "Not found"}))
        spare = SavedWidget.objects.create(name="Spare", report_url_name="report1")
        deleted = self.post_json("saved_widget", {"action": "delete", "id": spare.pk})
        self.assertEqual((deleted.status_code, deleted.json()), (200, {"status": "ok"}))
        self.assertFalse(SavedWidget.objects.filter(pk=spare.pk).exists())

    def test_invalid_json(self):
        """A body that is not JSON answers 400."""
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("slick_reporting_dashboard:saved_widget"), "{", content_type="application/json"
        )
        self.assertEqual((response.status_code, response.json()), (400, {"status": "error", "message": "Invalid JSON"}))


class DashboardSaveTest(DashboardTestBase):
    """Saving the configurator writes the user's own dashboard."""

    def test_save_orders_placements(self):
        """Placements keep the posted order; another user's private widget is skipped."""
        monthly = SavedWidget.objects.create(name="Monthly", report_url_name="report1")
        other = User.objects.create_user("other")
        private = SavedWidget.objects.create(name="Private", report_url_name="report1", owner=other)
        self.client.force_login(self.admin)
        ids = [monthly.pk, private.pk, self.widget.pk]
        response = self.post_json("save", {"widgets": [{"saved_widget_id": pk} for pk in ids]})
        self.assertEqual(response.json(), {"status": "ok"})
        dashboard = Dashboard.objects.get(user=self.admin)
        self.assertEqual(dashboard.name, "admin's Dashboard")
        placements = [(p.saved_widget.name, p.order) for p in dashboard.widgets.all()]
        self.assertEqual(placements, [("Monthly", 0), ("Clients matrix", 2)])

    def test_save_without_widgets(self):
        """A save with no widget list leaves the user's dashboard empty."""
        self.client.force_login(self.admin)
        self.assertEqual(self.post_json("save", {}).json(), {"status": "ok"})
        self.assertFalse(Dashboard.objects.get(user=self.admin).widgets.exists())

    def test_invalid_json(self):
        """A body that is not JSON answers 400."""
        self.client.force_login(self.admin)
        response = self.client.post(reverse("slick_reporting_dashboard:save"), "{", content_type="application/json")
        self.assertEqual((response.status_code, response.json()), (400, {"status": "error", "message": "Invalid JSON"}))


@override_settings(SLICK_REPORTING_DASHBOARD_ALLOW_EDIT=False)
class ReadOnlyModeTest(DashboardTestBase):
    """With editing off, the editing endpoints are closed."""

    def test_editing_endpoints_closed(self):
        """The configurator redirects to the dashboard; the JSON endpoints answer 403."""
        self.client.force_login(self.admin)
        response = self.client.get(reverse("slick_reporting_dashboard:configurator"))
        self.assertRedirects(response, reverse("slick_reporting_dashboard:dashboard"))
        self.assertEqual(self.client.get(reverse("slick_reporting_dashboard:builder_form")).status_code, 403)
        self.assertEqual(self.post_json("saved_widget", {}).status_code, 403)
        self.assertEqual(self.post_json("save", {}).status_code, 403)


class ConfiguratorAndRegistryTest(DashboardTestBase):
    """The configurator offers the report views of the URLconf that the user may view."""

    def setUp(self):
        """Walk the URLconf afresh."""
        report_registry.clear_cache()

    def test_registry_lists_named_report_views(self):
        """Named report views are listed with their metadata, namespaces included; other patterns are not."""
        reports = {r["url_name"]: r for r in report_registry.get_available_reports()}
        expected = {
            "url_name": "product_crosstab_client",
            "title": "awesome report title",
            "report_slug": "productclientsalesmatrix",
            "description": "",
            "charts": MATRIX_CHARTS,
        }
        self.assertEqual(reports["product_crosstab_client"], expected)
        self.assertEqual(reports["builder-hook"]["description"], "Clients by product")
        self.assertIn("reports:monthly", reports)
        self.assertEqual(reports["reports:inner:matrix"]["charts"], MATRIX_CHARTS)
        self.assertEqual(
            [name for name in reports if name.startswith("reports:")], ["reports:monthly", "reports:inner:matrix"]
        )
        self.assertFalse([name for name in reports if name.startswith("slick_reporting_dashboard:")])

    def test_configurator_context(self):
        """The configurator holds the dashboard, the placed widgets with their HTML and the viewable reports."""
        self.client.force_login(self.admin)
        response = self.client.get(reverse("slick_reporting_dashboard:configurator"))
        self.assertEqual(response.context["dashboard"], self.shared)
        self.assertEqual([w["name"] for w in response.context["current_widgets_json"]], ["Clients matrix"])
        self.assertIn(MATRIX_URL, response.context["current_widgets_json"][0]["html"])
        self.assertIn("report1", [r["url_name"] for r in response.context["available_reports"]])

    def test_available_reports_respect_access(self):
        """The report list holds the reports the user may view: all for a superuser, none for a plain user."""
        url = reverse("slick_reporting_dashboard:available_reports")
        self.client.force_login(self.admin)
        self.assertIn("product_crosstab_client", [r["url_name"] for r in self.client.get(url).json()["reports"]])
        self.client.force_login(self.plain)
        self.assertEqual(self.client.get(url).json(), {"reports": []})

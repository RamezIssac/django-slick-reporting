import json

from django.contrib.auth.models import User
from django.template import Context, Template
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse

from slick_reporting.dashboard.models import Dashboard, DashboardWidget, SavedWidget
from slick_reporting.dashboard.registry import report_registry

MATRIX_URL = "/product_crosstab_client/"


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

    @override_settings(SLICK_REPORTING_DASHBOARD_ALLOW_EDIT=False)
    def test_read_only_mode_shows_shared_default(self):
        """With editing off, the shared default shows even when a personal dashboard exists, with no edit link."""
        Dashboard.objects.create(name="Mine", user=self.admin)
        self.client.force_login(self.admin)
        response = self.get_dashboard()
        self.assertContains(response, MATRIX_URL)
        self.assertNotContains(response, reverse("slick_reporting_dashboard:configurator"))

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

    def test_respects_report_access(self):
        """The tag drops widgets the user may not view."""
        self.assertNotIn(MATRIX_URL, self.render(self.plain))


class WidgetBuilderFormTest(DashboardTestBase):
    """The builder returns a report's own filter form and charts, for reports the user may view."""

    def get_form(self, **params):
        """GET the builder form endpoint."""
        return self.client.get(reverse("slick_reporting_dashboard:builder_form"), params)

    def test_unknown_or_non_report_url_name(self):
        """URL names that are missing or not report views answer 400."""
        self.client.force_login(self.admin)
        self.assertEqual(self.get_form(report_url_name="no-such-report").status_code, 400)
        self.assertEqual(self.get_form(report_url_name="slick_reporting_dashboard:dashboard").status_code, 400)

    def test_report_the_user_may_not_view(self):
        """A report failing the access test answers 403."""
        self.client.force_login(self.plain)
        self.assertEqual(self.get_form(report_url_name="product_crosstab_client").status_code, 403)

    def test_form_and_charts(self):
        """The response holds the report form and its charts, defaults for a new widget."""
        self.client.force_login(self.admin)
        data = self.get_form(report_url_name="product_crosstab_client").json()
        self.assertIn('name="start_date"', data["form_html"])
        self.assertEqual([c["type"] for c in data["charts"]], ["pie"])
        self.assertEqual(data["name"], "awesome report title")
        self.assertIs(data["display_table"], False)

    def test_prefilled_from_saved_widget(self):
        """Editing a saved widget pre-fills its name, display flags and width."""
        self.client.force_login(self.admin)
        data = self.get_form(report_url_name="product_crosstab_client", saved_widget_id=self.widget.pk).json()
        self.assertEqual((data["name"], data["display_table"], data["column_span"]), ("Clients matrix", True, 6))


class SavedWidgetViewTest(DashboardTestBase):
    """JSON CRUD of the widget library."""

    def test_list_holds_own_and_shared_with_html(self):
        """The list has the user's and shared widgets, each with its rendered widget HTML."""
        other = User.objects.create_superuser("other", "other@example.com", "pw")
        SavedWidget.objects.create(name="Private", report_url_name="report1", owner=other)
        self.client.force_login(self.admin)
        widgets = self.client.get(reverse("slick_reporting_dashboard:saved_widget")).json()["widgets"]
        self.assertEqual([w["name"] for w in widgets], ["Clients matrix"])
        self.assertIn("data-report-widget", widgets[0]["html"])

    def test_create_clamps_width(self):
        """A new widget belongs to its creator and its width stays within 12 columns."""
        self.client.force_login(self.admin)
        data = self.post_json("saved_widget", {"name": "Monthly", "report_url_name": "report1", "column_span": 30})
        widget = SavedWidget.objects.get(pk=data.json()["widget"]["id"])
        self.assertEqual((widget.owner, widget.column_span), (self.admin, 12))

    def test_create_needs_a_viewable_report(self):
        """A widget on a report the user may not view is refused."""
        self.client.force_login(self.plain)
        response = self.post_json("saved_widget", {"name": "Matrix", "report_url_name": "product_crosstab_client"})
        self.assertEqual(response.status_code, 400)

    def test_update_shared_widget(self):
        """A shared widget can be edited in place."""
        self.client.force_login(self.admin)
        payload = {"id": self.widget.pk, "name": "Renamed", "report_url_name": "product_crosstab_client"}
        self.post_json("saved_widget", payload)
        self.widget.refresh_from_db()
        self.assertEqual(self.widget.name, "Renamed")

    def test_delete(self):
        """A placed widget cannot be deleted; an unplaced one can."""
        self.client.force_login(self.admin)
        self.assertEqual(self.post_json("saved_widget", {"action": "delete", "id": self.widget.pk}).status_code, 409)
        spare = SavedWidget.objects.create(name="Spare", report_url_name="report1")
        self.assertEqual(self.post_json("saved_widget", {"action": "delete", "id": spare.pk}).status_code, 200)
        self.assertFalse(SavedWidget.objects.filter(pk=spare.pk).exists())

    def test_invalid_json(self):
        """A body that is not JSON answers 400."""
        self.client.force_login(self.admin)
        url = reverse("slick_reporting_dashboard:saved_widget")
        self.assertEqual(self.client.post(url, "{", content_type="application/json").status_code, 400)


class DashboardSaveTest(DashboardTestBase):
    """Saving the configurator writes the user's own dashboard."""

    def test_save_orders_placements(self):
        """Placements keep the posted order; another user's private widget is skipped."""
        monthly = SavedWidget.objects.create(name="Monthly", report_url_name="report1")
        other = User.objects.create_user("other")
        private = SavedWidget.objects.create(name="Private", report_url_name="report1", owner=other)
        self.client.force_login(self.admin)
        ids = [monthly.pk, private.pk, self.widget.pk]
        self.post_json("save", {"widgets": [{"saved_widget_id": pk} for pk in ids]})
        placements = Dashboard.objects.get(user=self.admin).widgets.all()
        self.assertEqual([(p.saved_widget.name, p.order) for p in placements], [("Monthly", 0), ("Clients matrix", 2)])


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

    def test_registry_lists_report_views_only(self):
        """Report views are listed with their charts; other views are not."""
        reports = {r["url_name"]: r for r in report_registry.get_available_reports()}
        self.assertEqual([c["type"] for c in reports["product_crosstab_client"]["charts"]], ["pie"])
        self.assertIn("report1", reports)
        self.assertFalse([name for name in reports if name.startswith("slick_reporting_dashboard:")])

    def test_configurator_context(self):
        """The configurator holds the placed widgets with their HTML and the viewable reports."""
        self.client.force_login(self.admin)
        response = self.client.get(reverse("slick_reporting_dashboard:configurator"))
        self.assertEqual([w["name"] for w in response.context["current_widgets_json"]], ["Clients matrix"])
        self.assertIn(MATRIX_URL, response.context["current_widgets_json"][0]["html"])
        self.assertIn("report1", [r["url_name"] for r in response.context["available_reports"]])

    def test_available_reports_respect_access(self):
        """A user who may view no report gets an empty report list."""
        self.client.force_login(self.plain)
        response = self.client.get(reverse("slick_reporting_dashboard:available_reports"))
        self.assertEqual(response.json(), {"reports": []})

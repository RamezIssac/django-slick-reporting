from django.conf import settings
from django.db import models

from slick_reporting.templatetags.slick_reporting_tags import get_widget_from_url


class Dashboard(models.Model):
    """An ordered set of widgets: a user's personal dashboard, or the shared default when ``user`` is empty."""

    name = models.CharField(max_length=200)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="slick_dashboard",
    )
    is_default = models.BooleanField(
        default=False,
        help_text="Mark as the shared fallback for users without a personal dashboard.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Admin names."""

        verbose_name = "Dashboard"
        verbose_name_plural = "Dashboards"

    def __str__(self):
        """Name the owner, or mark the dashboard as shared."""
        if self.user:
            return f"{self.user}'s Dashboard"
        return f"{self.name} (shared)"


class SavedWidget(models.Model):
    """
    A reusable, named, fully-configured widget: a report plus a chosen chart, a
    serialized filter querystring (date range + fixed FK ids), and display flags.
    Built once via the dashboard widget builder and droppable onto any dashboard.
    """

    name = models.CharField(max_length=200, help_text="Shown as the widget title.")
    report_url_name = models.CharField(
        max_length=255,
        help_text="Django URL name of the ReportView (e.g. 'myapp:sales_report').",
    )
    chart_id = models.CharField(
        max_length=50,
        default="0",
        blank=True,
        help_text="Id of the chart from the report's chart_settings to display.",
    )
    display_chart = models.BooleanField(default=True)
    display_table = models.BooleanField(default=False)
    column_span = models.PositiveSmallIntegerField(
        default=12,
        help_text="Width of the widget on the dashboard, in Bootstrap's 12-column grid "
        "(12=full row, 6=half, 4=third, 3=quarter). Lets widgets sit side by side.",
    )
    extra_params = models.TextField(
        blank=True,
        default="",
        help_text="Serialized filter querystring replayed against the report "
        "(e.g. 'start_date=...&end_date=...&product_id=3&product_id=7').",
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="slick_saved_widgets",
        help_text="Owner of this widget; leave empty to share it with everyone.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Admin names and default ordering."""

        verbose_name = "Saved Widget"
        verbose_name_plural = "Saved Widgets"
        ordering = ["name"]  # noqa: RUF012

    def __str__(self):
        """Return the widget title."""
        return self.name

    def render(self):
        """Render the widget HTML through the report widget template, as ``{% get_widget_from_url %}`` does."""
        return get_widget_from_url(
            url_name=self.report_url_name,
            chart_id=self.chart_id,
            display_chart=self.display_chart,
            display_table=self.display_table,
            extra_params=self.extra_params,
            title=self.name,
        )


class DashboardWidget(models.Model):
    """A placement of a SavedWidget on a Dashboard, at a given vertical order."""

    dashboard = models.ForeignKey(Dashboard, on_delete=models.CASCADE, related_name="widgets")
    saved_widget = models.ForeignKey(
        SavedWidget,
        on_delete=models.PROTECT,
        related_name="placements",
        help_text="The reusable widget shown here.",
    )
    order = models.IntegerField(default=0)

    class Meta:
        """Admin names and default ordering."""

        verbose_name = "Dashboard Widget"
        verbose_name_plural = "Dashboard Widgets"
        ordering = ["order"]  # noqa: RUF012

    def __str__(self):
        """Name the widget and its dashboard."""
        return f"{self.saved_widget} on {self.dashboard}"

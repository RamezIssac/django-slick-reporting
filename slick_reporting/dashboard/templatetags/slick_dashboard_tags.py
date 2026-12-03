from django import template

from ..views import dashboard_context

register = template.Library()


@register.inclusion_tag("slick_reporting/dashboard/widgets.html", takes_context=True)
def slick_dashboard(context):
    """Render the request user's dashboard widgets, e.g. inside an admin index template."""
    return dashboard_context(context["request"])

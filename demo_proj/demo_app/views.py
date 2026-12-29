from django.conf import settings
from django.views.generic import TemplateView

# Create your views here.


class HomeView(TemplateView):
    template_name = "home.html"


class Dashboard(TemplateView):
    template_name = "dashboard.html"

    def get_context_data(self, **kwargs):
        """Say whether the assistant is on."""
        return super().get_context_data(ask_the_data=settings.ASK_THE_DATA, **kwargs)

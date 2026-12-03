from django.http import HttpResponse
from slick_reporting.views import ReportView, ListReportView
from slick_reporting.fields import ComputationField, TotalReportField
from django.db.models import Sum, Count
from .models import SimpleSales, ComplexSales, SimpleSales2
from django.utils.translation import gettext_lazy as _


class MonthlyProductSales(ReportView):
    report_model = SimpleSales
    date_field = "doc_date"
    group_by = "client"
    columns = ["slug", "name"]
    time_series_pattern = "monthly"
    time_series_columns = ["__total__", "__balance__"]


class MonthlyProductSalesToFIeldSet(ReportView):
    report_model = SimpleSales2
    date_field = "doc_date"
    group_by = "client"
    columns = ["slug", "name"]
    time_series_pattern = "monthly"
    time_series_columns = ["__total__", "__balance__"]


class ProductClientSalesMatrix(ReportView):
    report_title = "awesome report title"
    report_model = SimpleSales
    date_field = "doc_date"

    group_by = "product"
    columns = ["slug", "name"]

    crosstab_field = "client"
    crosstab_columns = [TotalReportField]

    chart_settings = [
        {
            "type": "pie",
            "date_source": "__total__",
            "title_source": "__total__",
        }
    ]


class ProductClientSalesMatrixToFieldSet(ReportView):
    report_title = "awesome report title"
    report_model = SimpleSales2
    date_field = "doc_date"

    group_by = "product"
    columns = ["slug", "name"]

    crosstab_field = "client"
    crosstab_columns = ["__total__"]

    chart_settings = [
        {
            "type": "pie",
            "date_source": "__total__",
            "title_source": "__total__",
        }
    ]


class CrossTabColumnOnFly(ReportView):
    report_title = "awesome report title"
    report_model = SimpleSales
    date_field = "doc_date"

    group_by = "product"
    columns = ["slug", "name"]

    crosstab_field = "client"
    crosstab_columns = [
        ComputationField.create(
            Sum, "value", name="value__sum", verbose_name=_("Sales")
        )
    ]

    chart_settings = [
        {
            "type": "pie",
            "date_source": "value__sum",
            "title_source": "name",
        }
    ]


class CrossTabColumnOnFlyToFieldSet(ReportView):
    report_title = "awesome report title"
    report_model = SimpleSales2
    date_field = "doc_date"

    group_by = "product"
    columns = ["slug", "name"]

    crosstab_field = "client"
    crosstab_columns = [
        ComputationField.create(
            Sum, "value", name="value__sum", verbose_name=_("Sales")
        )
    ]

    chart_settings = [
        {
            "type": "pie",
            "date_source": "value__sum",
            "title_source": "name",
        }
    ]


class MonthlyProductSalesWQS(ReportView):
    queryset = SimpleSales.objects.all()
    date_field = "doc_date"
    group_by = "client"
    columns = ["slug", "name"]
    time_series_pattern = "monthly"
    time_series_columns = [TotalReportField, "__balance__"]


def plain_view(request):
    """A function view, which the dashboard report registry skips."""
    return HttpResponse("")


class BuilderHookReport(ProductClientSalesMatrix):
    """A report whose FK hook drops product and adds the client FK again under an internal name."""

    report_description = "Clients by product"
    chart_settings = [{"id": "share", "type": "pie", "data_source": ["__total__"], "title_source": ["name"]}]

    @staticmethod
    def fkeys_filter_func_hook(fkeys):
        """Drop ``product_id``; add ``owner_id``, a name the widget builder strips."""
        fkeys = {name: field for name, field in fkeys.items() if name != "product_id"}
        return {**fkeys, "owner_id": fkeys["client_id"]}


class MonthlyProductSalesFilteredQS(MonthlyProductSalesWQS):
    queryset = SimpleSales.objects.filter(client__name="Client 1")


class SimpleSalesListReport(ListReportView):
    report_model = SimpleSales
    date_field = "doc_date"
    columns = ["slug", "doc_date", "client__name", "quantity", "price", "value"]


class TaxSales(ReportView):
    # report_model = SimpleSales
    queryset = ComplexSales.objects.all()
    date_field = "doc_date"
    group_by = "tax__name"
    columns = [
        "tax__name",
        ComputationField.create(
            Count, "tax", name="tax__count", verbose_name=_("Sales")
        ),
    ]
    chart_settings = [
        {
            "type": "pie",
            "date_source": "tax__count",
            "title_source": "tax__name",
        }
    ]


class MonthlyProductSalesToFIeldSet(ReportView):
    report_model = SimpleSales2
    date_field = "doc_date"
    group_by = "client"
    columns = ["slug", "name"]
    time_series_pattern = "monthly"
    time_series_columns = ["__total__", "__balance__"]


class TaxSales(ReportView):
    # report_model = SimpleSales
    queryset = ComplexSales.objects.all()
    date_field = "doc_date"
    group_by = "tax__name"
    columns = [
        "tax__name",
        ComputationField.create(
            Count, "tax", name="tax__count", verbose_name=_("Sales")
        ),
    ]
    chart_settings = [
        {
            "type": "pie",
            "date_source": "tax__count",
            "title_source": "tax__name",
        }
    ]

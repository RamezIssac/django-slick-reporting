from django.urls import include, path
from . import views

urlpatterns = [
    path("report1/", views.MonthlyProductSales.as_view(), name="report1"),
    path(
        "product_crosstab_client/",
        views.ProductClientSalesMatrix.as_view(),
        name="product_crosstab_client",
    ),
    path(
        "report-to-field-set/",
        views.MonthlyProductSalesToFIeldSet.as_view(),
        name="report-to-field-set",
    ),
    path(
        "product_crosstab_client/",
        views.ProductClientSalesMatrix.as_view(),
        name="product_crosstab_client",
    ),
    path(
        "product_crosstab_client-to_field-set/",
        views.ProductClientSalesMatrixToFieldSet.as_view(),
        name="product_crosstab_client_to_field_set",
    ),
    path(
        "crosstab-columns-on-fly/",
        views.CrossTabColumnOnFly.as_view(),
        name="crosstab-columns-on-fly",
    ),
    path(
        "crosstab-columns-on-fly-to-field-set/",
        views.CrossTabColumnOnFlyToFieldSet.as_view(),
        name="crosstab-columns-on-fly-to-field-set",
    ),
    path(
        "queryset-only/", views.MonthlyProductSalesWQS.as_view(), name="queryset-only"
    ),
    path(
        "list-report/", views.SimpleSalesListReport.as_view(), name="list-report"
    ),
    path("dashboard/", include("slick_reporting.dashboard.urls")),
    path("builder-hook/", views.BuilderHookReport.as_view(), name="builder-hook"),
    path(
        "reports/",
        include(
            (
                [
                    path("monthly/", views.MonthlyProductSales.as_view(), name="monthly"),
                    path("unnamed/", views.MonthlyProductSales.as_view()),
                    path("plain/", views.plain_view, name="plain"),
                    path("nested/", include(([path("matrix/", views.ProductClientSalesMatrix.as_view(), name="matrix")], "inner"))),
                ],
                "reports",
            )
        ),
    ),
]

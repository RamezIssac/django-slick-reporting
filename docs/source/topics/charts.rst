Charts Customization
====================

Charts Configuration
---------------------

ReportView ``charts_settings`` is a list of objects which each object represent a chart configurations.
The chart configurations are:

* title: the Chart title. Defaults to the `report_title`.
* type: A string. Examples are pie, bar, line, etc ...
* engine_name: A string, default to the ReportView ``chart_engine`` attribute, then to the ``SLICK_REPORTING_DEFAULT_CHARTS_ENGINE`` setting.
* data_source: string, the field name containing the numbers we want to plot.
* title_source: string, the field name containing labels of the data_source
* plot_total: if True the chart will plot the total of the columns. Useful with time series and crosstab reports.
* entryPoint: the javascript entry point to display the chart, the entryPoint function accepts the data, $elem and the chartSettings parameters.

On front end, for each chart needed we pass the whole response to the relevant chart helper function and it handles the rest.



Customizing the entryPoint for a chart
--------------------------------------

Sometimes you want to display the chart differently, in this case, you can just change the entryPoint function.

Example:

.. code-block:: python

    class ProductSalesApexChart(ReportView):
        # ..
        template_name = "product_sales_report.html"
        chart_settings = [
            # ..
            Chart(
                "Total sold $",
                type="bar",
                data_source=["value__sum"],
                title_source=["name"],
                entryPoint="displayChartCustomEntryPoint",  # this is the new entryPoint
            ),
        ]


Then in your template `product_sales_report.html` add the javascript function specified as the new entryPoint.

.. code-block:: html+django

            {% extends "slick_reporting/report.html" %}
            {% load  slick_reporting_tags %}
            {% block extra_js %}
                {{ block.super }}
                <script>
                    function displayChartCustomEntryPoint(data, $elem, chartSettings) {
                        // data: is the ajax response coming from server
                        // $elem: is the jquery element where the chart should be rendered
                        // chartSettings: is the relevant chart dictionary/object in your ReportView chart_settings
                        // do your custom logic here
                    }
                </script>

            {% endblock %}

Built-in chart engines
----------------------

Three engines ship with slick reporting. Pick one per report with ``chart_engine``, or for the whole project with
the ``SLICK_REPORTING_DEFAULT_CHARTS_ENGINE`` Django setting (``"highcharts"`` by default).

==================  ===============================================  =================================================
``chart_engine``    Library                                          Wrapper script
==================  ===============================================  =================================================
``"highcharts"``    `Highcharts <https://www.highcharts.com/>`_ 11   ``slick_reporting/slick_reporting.highchart.js``
``"chartsjs"``      `Chart.js <https://www.chartjs.org/>`_           ``slick_reporting/slick_reporting.chartsjs.js``
``"apexcharts"``    `ApexCharts <https://apexcharts.com/>`_ 8        ``slick_reporting/slick_reporting.apexcharts.js``
==================  ===============================================  =================================================

.. code-block:: python

    class ProductSalesApexChart(ReportView):
        report_model = SalesTransaction
        date_field = "date"
        group_by = "product"
        chart_engine = "apexcharts"
        columns = ["name", ComputationField.create(Sum, "value", name="value__sum", verbose_name="Total sold $")]
        chart_settings = [
            Chart("Total sold $", Chart.PIE, data_source=["value__sum"], title_source=["name"]),
            Chart("Total sold $", Chart.COLUMN, data_source=["value__sum"], title_source=["name"]),
        ]

The ApexCharts wrapper draws ``bar`` charts horizontally and ``column`` charts vertically, as Highcharts does.

Each engine is an entry in ``SLICK_REPORTING_SETTINGS["CHARTS"]``. A project entry with the same name replaces the
built-in one.

Adding a new charting engine
----------------------------

Any other charting library plugs in through the same entry: one setting and one script.

#. Add the engine to the settings. The css and js are handled like Django's ``Form.Media``.

   .. code-block:: python

       SLICK_REPORTING_SETTINGS = {
           "CHARTS": {
               "mycharts": {
                   "entryPoint": "displayMyChart",
                   "js": (
                       "https://cdn.example.com/mycharts.min.js",
                       "js_file_for_my_chart.js",  # holds the entryPoint function, compiles the data and renders the chart
                   ),
                   "css": {"all": ("https://cdn.example.com/mycharts.min.css",)},
               }
           },
       }

#. Write the entry point function in ``js_file_for_my_chart.js``.
   It receives the report response (columnar: one array of values per column), the jQuery element to draw in,
   and the chart's settings.

   .. code-block:: javascript

       function displayMyChart(data, $elem, chartOptions) {
           let titles = data.data[chartOptions.title_source[0]];
           let values = data.data[chartOptions.data_source[0]];
           // draw `values` labelled by `titles` with your library inside $elem[0]
       }

#. Set ``chart_engine = "mycharts"`` on the report.

``slick_reporting/slick_reporting.apexcharts.js`` is a complete wrapper to start from: it covers group-by,
time series and crosstab reports, ``plot_total`` and ``stacking``.

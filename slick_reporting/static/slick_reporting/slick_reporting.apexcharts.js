// ApexCharts wrapper: turns a columnar report response into ApexCharts options.
// Entry point: $.slick_reporting.apexcharts.displayChart(data, $elem, chartOptions)

(function ($) {

    function plainText(value) {
        // Row titles may arrive as links; keep their text, parsed in an inert document.
        if (typeof value !== 'string') return value;
        return $($.parseHTML(value)).text() || value;
    }

    function toNumber(value) {
        // Report values may be strings or null; charts need numbers.
        return parseFloat(value) || 0;
    }

    function getSeriesColumnNames(response, dataSource) {
        // The report columns computed from each data_source field: one per period or crosstab id.
        let names = [];
        dataSource.forEach(function (source) {
            response.columns.forEach(function (col) {
                if (col.computation_field === source) names.push(col.name);
            });
        });
        return names;
    }

    function extractSeries(response, chartOptions) {
        // Returns {categories, series: [{name, data}]} for the group-by, time series and crosstab shapes.
        let dataSource = [].concat(chartOptions.data_source);
        let titleValues = response.data[[].concat(chartOptions.title_source)[0]] || [];
        let rowCount = $.slick_reporting.getReportRowCount(response);
        let metadata = response.metadata || {};
        let isTimeSeries = chartOptions.time_series_support !== false && !!metadata.time_series_pattern;
        let rowTitles = [];
        for (let i = 0; i < rowCount; i++) rowTitles.push(plainText(titleValues[i]));

        if (!isTimeSeries && !metadata.crosstab_model) {
            let verboseNames = {};
            response.columns.forEach(function (col) {
                verboseNames[col.name] = col.verbose_name;
            });
            return {
                categories: rowTitles,
                series: dataSource.map(function (source) {
                    return {
                        name: plainText(verboseNames[source] || chartOptions.title),
                        data: (response.data[source] || []).map(toNumber),
                    };
                }),
            };
        }

        let categories = isTimeSeries ? metadata.time_series_column_verbose_names : metadata.crosstab_column_verbose_names;
        let columnNames = getSeriesColumnNames(response, dataSource);
        if (chartOptions.plot_total || chartOptions.type === 'pie') {
            let totals = $.slick_reporting.calculateTotalOnColumnArray(response.data, columnNames);
            return {
                categories: categories,
                series: [{name: chartOptions.title, data: columnNames.map(function (name) {
                    return toNumber(totals[name]);
                })}],
            };
        }
        return {
            categories: categories,
            series: rowTitles.map(function (title, row) {
                return {
                    name: title,
                    data: columnNames.map(function (name) {
                        return toNumber((response.data[name] || [])[row]);
                    }),
                };
            }),
        };
    }

    function createChartObject(response, chartOptions) {
        // ApexCharts options for one chart; bar is horizontal and column vertical, as in Highcharts.
        let extracted = extractSeries(response, chartOptions);
        let type = chartOptions.type === 'column' ? 'bar' : chartOptions.type;
        let messages = $.slick_reporting.defaults.messages;
        let toolbarWords = {
            menu: messages.chart_menu, exportToSVG: messages.download_svg,
            exportToPNG: messages.download_png, exportToCSV: messages.download_csv,
            zoomIn: messages.zoom_in, zoomOut: messages.zoom_out, selectionZoom: messages.selection_zoom,
            pan: messages.pan, reset: messages.reset_zoom,
        };
        let options = {
            chart: {
                type: type, height: 400, stacked: chartOptions.stacking === true,
                locales: [{name: 'slick', options: {toolbar: toolbarWords}}], defaultLocale: 'slick',
            },
            title: {text: chartOptions.title},
            dataLabels: {enabled: type === 'pie'},
        };
        if (type === 'pie') {
            options.series = extracted.series[0] ? extracted.series[0].data : [];
            options.labels = extracted.categories;
        } else {
            options.series = extracted.series;
            options.xaxis = {categories: extracted.categories};
            options.plotOptions = {bar: {horizontal: chartOptions.type === 'bar'}};
        }
        return options;
    }

    function displayChart(data, $elem, chartOptions) {
        // Entry point: draws the chart in $elem, replacing the chart drawn there before.
        if ($elem.find('[data-inner-chart-container]').length === 0) {
            $elem.append('<div data-inner-chart-container></div>');
        }
        // The chart lives on its container: the loader prepends the chart selector after the first draw.
        let $container = $elem.find('[data-inner-chart-container]').first();
        let previousChart = $container.data('apexchart');
        if (previousChart) previousChart.destroy();
        let chart = new ApexCharts($container[0], createChartObject(data, chartOptions));
        $container.data('apexchart', chart);
        chart.render();
    }

    $.slick_reporting.apexcharts = {
        createChartObject: createChartObject,
        displayChart: displayChart,
    };

}(jQuery));

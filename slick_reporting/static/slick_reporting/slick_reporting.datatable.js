/**
 * Created by ramez on 2/5/15.
 * A wrapper around Datatables.net
 *
 */


(function ($) {
    let _cache = {};
    let _instances = {}
    // Screen only: a printed table is not in a scroll box. The minmax(0, 1fr) column keeps the table out of
    // the card's minimum width.
    $('<style>').text('@media screen { .slick-reporting-table-scroll { display: grid; ' +
        'grid-template-columns: minmax(0, 1fr); overflow-x: auto; } }').appendTo('head');


    function constructTable(css_class, cols, cols_names, add_footer, total_verbose, total_fields, data) {
        // Construct an HTML table , header and footer , without a body as it is filled by th datatable.net plugin
        // `data` is the columnar response data: an object mapping each column name to an array of values (one per row)
        cols = typeof cols != 'undefined' ? cols : false;
        cols_names = typeof cols_names != 'undefined' ? cols_names : cols;

        let $table = $('<table>').addClass(css_class);
        let $headerRow = $('<tr>');
        let $footerCells = [];
        let footer_colspan = 0;
        let stop_colspan_detection = false;
        let totals_container = $.slick_reporting.calculateFooterTotals(data, cols);
        let rowCount = 0;
        if (cols && cols.length > 0) {
            let firstColValues = data[cols[0].name];
            rowCount = firstColValues ? firstColValues.length : 0;
        }
        if (rowCount <= 1) {
            add_footer = false;
        }

        let colFormatMap = {};
        for (let i = 0; i < cols.length; i++) {
            if (cols[i].number_format) {
                colFormatMap[cols[i].name] = cols[i].number_format;
            }
        }

        for (let i = 0; i < cols.length; i++) {
            let col_name = cols[i].name;
            $headerRow.append($('<th>').attr('data-id', col_name).text(cols_names[i]));
            if (total_fields.indexOf(col_name) !== -1) {
                stop_colspan_detection = true;
            }
            if (!stop_colspan_detection) {
                footer_colspan += 1;
            } else {
                let column_total = totals_container[col_name];
                if (!(column_total || column_total === 0)) {
                    column_total = '';
                } else {
                    let fmt = colFormatMap[col_name] || $.slick_reporting.defaults.number_format;
                    if (fmt) {
                        column_total = $.slick_reporting.formatNumber(column_total, fmt);
                    }
                }
                $footerCells.push($('<th>').attr('data-id', col_name).text(column_total));
            }
        }
        $table.append($('<thead>').append($headerRow));
        if (add_footer && stop_colspan_detection) {
            let $totalLabel = $('<th>').attr('colspan', footer_colspan).css('text-align', 'left').text(total_verbose);
            let $footerRow = $('<tr class="tr-totals active">').append($totalLabel).append($footerCells);
            $table.append($('<tfoot>').append($footerRow));
        }
        return $table.prop('outerHTML');
    }


    function buildAndInitializeDataTable(data, $elem, extraOptions, successFunction) {
        // Responsible for turning a ReportView Response into a datatable.

        let opts = $.extend({}, $.slick_reporting.datatable.defaults, extraOptions);
        opts['datatableContainer'] = $elem;

        let datatable_container = opts.datatableContainer;

        let provide_total = true; // typeof provide_total == 'undefined' ? true : provide_total;
        let total_fields = []; //# frontend_settings.total_fields || [];
        let column_names = [];
        for (let i = 0; i < data['columns'].length; i++) {
            let col = data['columns'][i];
            column_names.push(col['verbose_name']);
            if (col['is_summable'] === true || col['is_running_balance'] === true) {
                total_fields.push(col['name'])
            }
        }

        if (total_fields.length === 0) provide_total = false;

        datatable_container.html(constructTable(
            $.slick_reporting.datatable.defaults.tableCssClass, data['columns'], column_names,
            provide_total, opts.messages.total || $.slick_reporting.defaults.total_label, total_fields, data.data));
        initializeReportDatatable(datatable_container.find('table'), data, opts);

        if (typeof (successFunction) === 'function') {
            successFunction(data);
        }

    }


    function getDatatableColumns(data) {
        let columns = [];
        for (let i = 0; i < data['columns'].length; i++) {

            let server_data = data['columns'][i];
            let col_data = {
                "data": server_data['name'],
                'visible': server_data['visible'],
                // DataTables writes cells as HTML; render.text() escapes them. The title comes from the escaped <th>.
                'render': $.fn.dataTable.render.text()
            };

            if (server_data['type'] === 'number') {
                let fmt = server_data['number_format'] || $.slick_reporting.defaults.number_format;
                if (fmt) {
                    col_data['render'] = function (cellData, type) {
                        if (type === 'display' && cellData !== null && cellData !== undefined && cellData !== ''
                            && !isNaN(parseFloat(cellData))) {
                            return $.slick_reporting.formatNumber(cellData, fmt);
                        }
                        return $.fn.dataTable.render.text().display(cellData);
                    };
                }
            }

            columns.push(col_data);

        }
        return columns;
    }


    function compareRowLast(a, b, direction) {
        // Order two cells as numbers or as lower-case texts; a cell of the row to keep last follows every other one
        if (a.last !== b.last) return a.last ? 1 : -1;
        let x = a.value, y = b.value;
        if (typeof x !== 'number' || typeof y !== 'number') {
            x = x === null || x === undefined ? '' : String(x).toLowerCase();
            y = y === null || y === undefined ? '' : String(y).toLowerCase();
        }
        return x < y ? -direction : x > y ? direction : 0;
    }

    function keepRowLast(columns, rowIndex) {
        // Order every column through a type that keeps the row `rowIndex`, metadata.empty_group_row, under the others
        $.fn.dataTable.ext.type.order['slick-row-last-asc'] = function (a, b) {
            return compareRowLast(a, b, 1);
        };
        $.fn.dataTable.ext.type.order['slick-row-last-desc'] = function (a, b) {
            return compareRowLast(a, b, -1);
        };
        columns.forEach(function (column) {
            let render = column.render;
            column.type = 'slick-row-last';
            column.render = function (cellData, type, row, meta) {
                if (type === 'sort') return {last: meta.row === rowIndex, value: cellData};
                let renderer = typeof render === 'function' ? render : render[type];
                return renderer ? renderer(cellData, type, row, meta) : cellData;
            };
        });
    }

    function initializeReportDatatable(tableSelector, data, extraOptions) {
        tableSelector = typeof tableSelector != 'undefined' ? tableSelector : '.datatable';
        extraOptions = typeof extraOptions != 'undefined' ? extraOptions : {};

        let opts = $.extend({}, $.slick_reporting.datatable.defaults, extraOptions);


        let dom = typeof (extraOptions.dom) == 'undefined' ? 'lfrtip' : extraOptions.dom;
        let paging = typeof (extraOptions.paging) == 'undefined' ? true : extraOptions.paging;
        let ordering = typeof (extraOptions.ordering) == 'undefined' ? true : extraOptions.ordering;
        let info = typeof (extraOptions.info) == 'undefined' ? true : extraOptions.info;
        let searching = typeof (extraOptions.searching) == 'undefined' ? true : extraOptions.searching;
        if ($.slick_reporting.getReportRowCount(data) === 0) dom = '<"mb-20"t>';

        let datatableOptions = $.extend({}, extraOptions['datatableOptions']);

        datatableOptions.dom = dom;
        datatableOptions.ordering = ordering;
        datatableOptions.paging = paging;
        datatableOptions.info = info;
        datatableOptions.searching = searching;

        datatableOptions.sorting = [];
        datatableOptions.processing = true;
        // datatables.net expects row-oriented data; convert the columnar response data
        datatableOptions.data = $.slick_reporting.dataToRows(data);
        datatableOptions.columns = getDatatableColumns(data);
        let emptyGroupRow = (data.metadata || {}).empty_group_row;
        if (typeof emptyGroupRow === 'number') keepRowLast(datatableOptions.columns, emptyGroupRow);
        datatableOptions.initComplete = function (settings, json) {
            // A wide table scrolls inside its own box, or inside the one DataTables builds for scrollX and scrollY.
            let scrollBox = settings.nScrollBody ? $(settings.nScrollBody).parent()
                : $(settings.nTable).wrap('<div>').parent();
            scrollBox.addClass('slick-reporting-table-scroll');
            setTimeout(function () {
                if (opts.enableFixedHeader) {
                    new $.fn.dataTable.FixedHeader(dt, {"zTop": "2001"});
                }
            }, 100);

        };
        // DataTables keeps a percentage width and does not pin the table to its first pixel width.
        // scrollX and scrollY size their own header, body and footer tables.
        if (!datatableOptions.scrollX && !datatableOptions.scrollY) {
            $(tableSelector).css('width', '100%');
        }
        _instances[data.report_slug] = $(tableSelector).DataTable(datatableOptions);
    }


    $.slick_reporting.datatable = {
        initializeDataTable: initializeReportDatatable,
        _cache: _cache,
        buildAdnInitializeDatatable: buildAndInitializeDataTable,
        constructTable: constructTable,
        keepRowLast: keepRowLast,
        instances: _instances
    }
}(jQuery));

$.slick_reporting.datatable.defaults = {

    enableFixedHeader: false,
    fixedHeaderZindex: 2001,
    messages: {
        total: null,  // null: $.slick_reporting.defaults.total_label, read when the table is built
    },
    tableCssClass: 'table table-xxs datatable-basic table-bordered table-striped table-hover ',

    datatableOptions: { // datatables options sent to its constructor.
        css_class: 'display'

    }
};
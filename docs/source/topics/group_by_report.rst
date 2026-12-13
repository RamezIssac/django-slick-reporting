.. _group_by_topic:

================
Group By Reports
================

General use case
----------------

Group by reports are reports that group the data by a specific field, while doing some kind of calculation on the grouped fields. For example, a report that groups the expenses by the expense type.


Example:

.. code-block:: python

    class GroupByReport(ReportView):
        report_model = SalesTransaction
        report_title = _("Group By Report")
        date_field = "date"
        group_by = "product"

        columns = [
            "name",
            ComputationField.create(
                method=Sum,
                field="value",
                name="value__sum",
                verbose_name="Total sold $",
                is_summable=True,
            ),
        ]

        # Charts
        chart_settings = [
            Chart(
                "Total sold $",
                Chart.BAR,
                data_source=["value__sum"],
                title_source=["name"],
            ),
        ]


A Sample group by report would look like this:

.. image:: _static/group_report.png
  :width: 800
  :alt: Group Report
  :align: center

In the columns you can access to fields on the model that is being grouped by, in this case the Expense model, and the computation fields.

Group by a traversing field
---------------------------

``group_by`` value can be a traversing field. If set, the report will be grouped by the last field in the traversing path,
    and, the columns available will be those of the last model in the traversing path.


Example:

.. code-block:: python

    # Inherit from previous report and make another version, keeping the columns and charts
    class GroupByTraversingFieldReport(GroupByReport):

        report_title = _("Group By Traversing Field")
        group_by = "product__product_category"  # Note the traversing


.. _group_by_several_fields_topic:

Group by several fields
-----------------------

``group_by`` can be a list of fields. The report then has one row per combination of their values found in the
filtered data, ordered by those fields, and every computation field is computed per combination.

.. code-block:: python

    class ClientProductSales(ReportView):
        report_model = SalesTransaction
        date_field = "date"
        group_by = ["client", "product"]

        columns = [
            "client__name",
            "product__name",
            ComputationField.create(
                Sum, "value", name="value__sum", verbose_name=_("Total sold $")
            ),
        ]

Each item in the list can be a field on the report model or a traversing field (``"client__country"``).
A combination whose value is empty (a null foreign key) is a row of its own.

Note: name database columns as report model paths that start at a group field (``client__name``), not as fields of
one group model (``name``), because a list has no single group model. A column that starts elsewhere, or that crosses
a one-to-many or many-to-many relation, raises ``ImproperlyConfigured``.

Time series and crosstab columns work as with one field: each period or crosstab id holds the value of the
combination. The number of queries is the same as with one field: one for the rows, and one per computation field
per time series period or crosstab column.

Custom computation fields receive the combination as a tuple of strings in ``current_pk``; see
:ref:`computation_field_group_key`.

.. _group_by_custom_querysets_topic:

Group by custom querysets
-------------------------

Grouping can also be over a curated queryset(s).

Example:

.. code-block:: python

        class GroupByCustomQueryset(ReportView):
            report_model = SalesTransaction
            report_title = _("Group By Custom Queryset")
            date_field = "date"

            group_by_custom_querysets = [
                SalesTransaction.objects.filter(product__size__in=["big", "extra_big"]),
                SalesTransaction.objects.filter(product__size__in=["small", "extra_small"]),
                SalesTransaction.objects.filter(product__size="medium"),
            ]
            group_by_custom_querysets_column_verbose_name = _("Product Size")

            columns = [
                "__index__",
                ComputationField.create(
                    Sum, "value", verbose_name=_("Total Sold $"), name="value"
                ),
            ]

            chart_settings = [
                Chart(
                    title="Total sold By Size $",
                    type=Chart.PIE,
                    data_source=["value"],
                    title_source=["__index__"],
                ),
                Chart(
                    title="Total sold By Size $",
                    type=Chart.BAR,
                    data_source=["value"],
                    title_source=["__index__"],
                ),
            ]

            def format_row(self, row_obj):
                # Put the verbose names we need instead of the integer index
                index = row_obj["__index__"]
                if index == 0:
                    row_obj["__index__"] = "Big"
                elif index == 1:
                    row_obj["__index__"] = "Small"
                elif index == 2:
                    row_obj["__index__"] = "Medium"
                return row_obj


This report will create two groups, one for pending sales and another for paid and overdue together.

The ``__index__`` column is a "magic" column, it will added automatically to the report if it's not added.
It just hold the index of the row in the group.
its verbose name (ie the one on the table header) can be customized via ``group_by_custom_querysets_column_verbose_name``

You can then customize the *value* of the __index__ column via ``format_row`` hook

.. _no_group_by_topic:

The No Group By
---------------
Sometimes you want to get some calculations done on the whole report_model, without a group_by.
You can do that by having the calculation fields you need in the columns, and leave out the group by.

Example:

.. code-block:: python

    class NoGroupByReport(ReportView):
        report_model = SalesTransaction
        report_title = _("No-Group-By Report [WIP]")
        date_field = "date"
        group_by = ""

        columns = [
            ComputationField.create(
                method=Sum,
                field="value",
                name="value__sum",
                verbose_name="Total sold $",
                is_summable=True,
            ),
        ]

This report will give one number, the sum of all the values in the ``value`` field of the ``SalesTransaction`` model, within a period.

Exporting
=========

Exporting to CSV
-----------------
To trigger an export to CSV, just add ``?_export=csv`` to the url. This is performed by by the Export to CSV button in the default form.

This will call the export_csv on the view class, engaging a `ExportToStreamingCSV`

Having an `_export` parameter not implemented, ie the view class do not implement ``export_{parameter_name}``,  will be ignored.


Configuring the CSV export option
---------------------------------

You can disable the CSV export option by setting the ``csv_export_class`` attribute to ``False`` on the view class.
and you can override the function and its attributes to customize the button text

.. code-block:: python

    class CustomExportReport(GroupByReport):
        report_title = _("Custom Export Report")

        def export_csv(self, report_data):
            return super().export_csv(report_data)

        export_csv.title = _("My Custom CSV export Title")
        export_csv.css_class = "btn btn-success"


Adding an export option
-----------------------

Add an ``export_<format>`` method to the view class and list its name in ``export_actions``.
The method receives the report data (the JSON response) and returns the HTTP response to send.
``?_export=<format>`` in the url calls it, and the filter form shows one button per listed action.
The ``title``, ``icon``, ``css_class`` and ``new_window`` attributes of the method set that button.
An error raised inside the method propagates like any other view error.

Example: a PDF export
~~~~~~~~~~~~~~~~~~~~~

The PDF library is the project's choice and stays out of Slick Reporting's requirements.
The demo project adds a PDF export with `WeasyPrint <https://weasyprint.org/>`_: ``PDFExport`` renders the
report's print page and converts it to PDF. The PDF has the print page's table and its
``print_report_header.html`` and ``print_report_footer.html`` overrides.

.. code-block:: console

    pip install weasyprint

Note: install WeasyPrint's system libraries (Pango) as its installation guide describes, not only the pip
package, because ``import weasyprint`` raises ``OSError`` without them.

.. literalinclude:: ../../../demo_proj/demo_app/pdf_export.py
    :language: python
    :caption: pdf_export.py

Add the mixin to a report and list the action:

.. code-block:: python

    from .pdf_export import PDFExportMixin


    class ProductSalesReport(PDFExportMixin, ReportView):
        # ... the report declaration ...
        export_actions = ["export_pdf"]

The PDF holds the print page's table; charts are drawn in the browser and are not in it.
For a PDF with the charts, render the report page with a headless browser.
A PDF-only layout is a ``template_name`` on ``PDFExport`` that points to a template of your own.
Another PDF library plugs in the same way: only ``PDFExport.get_response`` changes.

.. note::

    **Breaking change**: ``report_data["data"]`` is now **columnar**: a dictionary mapping each column
    name to a list holding one value per row, instead of a list of row objects.
    Use ``ReportGenerator.columns_to_rows(report_data["data"], [col["name"] for col in report_data["columns"]])``
    to rebuild the row-oriented list of dictionaries.


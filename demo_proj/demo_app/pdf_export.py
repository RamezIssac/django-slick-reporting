"""Server-side PDF export for report views: WeasyPrint renders the print page to PDF."""

import io

from django.http import FileResponse
from django.utils.translation import gettext_lazy as _

from slick_reporting.views import PrintHTMLExport


class PDFExport(PrintHTMLExport):
    """Render the print page, template overrides included, as a PDF download."""

    def get_response(self):
        """Return the print page as a PDF attachment named after the report title."""
        # Imported here: pages without a PDF export run without WeasyPrint installed.
        from weasyprint import HTML

        html = super().get_response().content.decode()
        pdf = HTML(string=html, base_url=self.request.build_absolute_uri()).write_pdf()
        return FileResponse(
            io.BytesIO(pdf),
            as_attachment=True,
            filename=f"{self.report_title}.pdf",
            content_type="application/pdf",
        )


class PDFExportMixin:
    """The "Export PDF" action; list ``"export_pdf"`` in the view's ``export_actions``."""

    def export_pdf(self, report_data):
        """Answer ``?_export=pdf`` with the report as a PDF."""
        return PDFExport(self.request, report_data, self.get_report_title()).get_response()

    export_pdf.title = _("Export PDF")
    export_pdf.css_class = "btn btn-secondary"

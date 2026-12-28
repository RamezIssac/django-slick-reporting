import uuid

from django.db import models
from django.utils.translation import gettext_lazy as _


# Create your models here.
class Client(models.Model):
    name = models.CharField(max_length=100, verbose_name="Client Name")
    country = models.CharField(_("Country"), max_length=255, default="US")

    class Meta:
        verbose_name = _("Client")
        verbose_name_plural = _("Clients")

    def __str__(self):
        return self.name


class ProductCategory(models.Model):
    name = models.CharField(max_length=100, verbose_name="Product Category Name")

    def __str__(self):
        return self.name


class Product(models.Model):
    name = models.CharField(max_length=100, verbose_name="Product Name")
    # category = models.CharField(max_length=100, verbose_name="Product Category", default="Medium")
    product_category = models.ForeignKey(ProductCategory, on_delete=models.CASCADE, null=True)

    sku = models.CharField(_("SKU"), max_length=255, default=uuid.uuid4)
    size = models.CharField(max_length=100, verbose_name="Size", default="Medium")

    class Meta:
        verbose_name = _("Product")
        verbose_name_plural = _("Products")

    def __str__(self):
        return self.name


class SalesTransaction(models.Model):
    number = models.CharField(max_length=100, verbose_name="Sales Transaction #")
    date = models.DateTimeField()
    notes = models.TextField(blank=True, null=True)
    client = models.ForeignKey(Client, on_delete=models.PROTECT, verbose_name=_("Client"))
    product = models.ForeignKey(Product, on_delete=models.PROTECT, verbose_name=_("Product"))
    value = models.DecimalField(max_digits=9, decimal_places=2)
    quantity = models.DecimalField(max_digits=9, decimal_places=2)
    price = models.DecimalField(max_digits=9, decimal_places=2)

    class Meta:
        verbose_name = _("Sales Transaction")
        verbose_name_plural = _("Sales Transactions")

    def __str__(self):
        return f"{self.number} - {self.date}"

    def save(
        self,
        *args,
        **kwargs,
    ):
        """Store value as price times quantity."""
        self.value = self.price * self.quantity
        super().save(*args, **kwargs)


class MonthlySalesSummary(models.Model):
    """Pre-aggregated monthly sales data for demonstrating crosstab_precomputed."""

    product = models.ForeignKey(Product, on_delete=models.CASCADE, verbose_name=_("Product"))
    month = models.DateField(verbose_name=_("Month"))
    total_sales = models.DecimalField(max_digits=12, decimal_places=2, verbose_name=_("Total Sales"))
    total_quantity = models.DecimalField(max_digits=12, decimal_places=2, verbose_name=_("Total Quantity"))

    class Meta:
        verbose_name = _("Monthly Sales Summary")
        verbose_name_plural = _("Monthly Sales Summaries")
        unique_together = ("product", "month")

    def __str__(self):
        return f"{self.product} - {self.month}"


class AssistantQuestion(models.Model):
    """One question to "Ask the data": what was asked, what came back, and a random mark per visitor."""

    class Status(models.TextChoices):
        """Pending while the assistant works on the question."""

        PENDING = "pending", _("Pending")
        ANSWERED = "answered", _("Answered")
        FAILED = "failed", _("Failed")

    created_at = models.DateTimeField(_("Time"), auto_now_add=True, db_index=True)
    visitor = models.CharField(_("Visitor"), max_length=32, db_index=True)
    question = models.TextField(_("Question"))
    answer = models.TextField(_("Answer"), blank=True)
    report_config = models.JSONField(_("Report that was run"), null=True, blank=True)
    model = models.CharField(_("Model"), max_length=255, blank=True)
    seconds = models.FloatField(_("Seconds"), null=True, blank=True)
    error = models.TextField(_("Error"), blank=True)
    status = models.CharField(_("Status"), max_length=10, choices=Status.choices, default=Status.PENDING)

    class Meta:
        """Newest first."""

        verbose_name = _("Assistant question")
        verbose_name_plural = _("Assistant questions")
        ordering = ["-created_at"]

    def __str__(self):
        """The question, cut to 80 characters."""
        return self.question[:80]

from django.contrib import admin

from .models import AssistantQuestion


@admin.register(AssistantQuestion)
class AssistantQuestionAdmin(admin.ModelAdmin):
    """The "Ask the data" log, read-only; the status filter finds the failed questions."""

    list_display = ("created_at", "visitor", "question", "status", "model", "seconds")
    list_filter = ("status",)
    search_fields = ("question", "answer", "error")
    date_hierarchy = "created_at"

    def has_add_permission(self, request):
        """Entries come from the assistant only."""
        return False

    def has_change_permission(self, request, obj=None):
        """The log is read-only."""
        return False

    def has_delete_permission(self, request, obj=None):
        """Entries leave after KEEP_DAYS days."""
        return False

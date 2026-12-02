from django.contrib import admin

from .models import Source


@admin.register(Source)
class SourceAdmin(admin.ModelAdmin):
    list_display = (
        "organization",
        "provider",
        "token",
        "enabled",
        "last_synced_at",
        "added_by",
    )
    list_filter = ("provider", "enabled")
    search_fields = ("organization", "token")
    readonly_fields = ("last_synced_at", "last_error")

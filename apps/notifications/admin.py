from django.contrib import admin

from .models import Notification, NotificationPreference, SavedSearch


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ("user", "kind", "title", "read", "emailed", "created_at")
    list_filter = ("kind", "read", "emailed")
    search_fields = ("user__username", "title", "message", "dedupe_key")


@admin.register(NotificationPreference)
class NotificationPreferenceAdmin(admin.ModelAdmin):
    list_display = ("user", "email_enabled", "digest_hour")
    list_filter = ("email_enabled",)
    search_fields = ("user__username",)


@admin.register(SavedSearch)
class SavedSearchAdmin(admin.ModelAdmin):
    list_display = ("name", "user", "alerts_enabled", "last_alerted_at", "created_at")
    list_filter = ("alerts_enabled",)
    search_fields = ("name", "user__username")

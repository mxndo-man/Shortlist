from django.contrib import admin

from .models import Application, Task


class TaskInline(admin.TabularInline):
    """Shows an application's tasks on its admin page."""

    model = Task
    extra = 0
    fields = ("title", "due_at", "done")


@admin.register(Application)
class ApplicationAdmin(admin.ModelAdmin):
    list_display = ("posting", "user", "status", "applied_on", "updated_at")
    list_filter = ("status",)
    search_fields = ("posting__title", "posting__organization", "user__username")
    # A search box instead of a dropdown of every posting.
    raw_id_fields = ("user", "posting")
    inlines = (TaskInline,)


@admin.register(Task)
class TaskAdmin(admin.ModelAdmin):
    list_display = ("title", "user", "due_at", "done", "application")
    list_filter = ("done",)
    search_fields = ("title", "user__username")
    raw_id_fields = ("user", "application")

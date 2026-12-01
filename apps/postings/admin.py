from django.contrib import admin

from .models import BoardPosting, Comment, FieldReview, Posting


class FieldReviewInline(admin.TabularInline):
    """A posting's flagged fields, shown on its admin page."""

    model = FieldReview
    extra = 0
    fields = ("field_name", "proposed_value", "confidence", "status", "resolved_by")
    raw_id_fields = ("resolved_by",)


@admin.register(Posting)
class PostingAdmin(admin.ModelAdmin):
    list_display = (
        "title",
        "organization",
        "deadline",
        "status",
        "extraction_status",
        "verified",
    )
    list_filter = (
        "status",
        "extraction_status",
        "verified",
        "citizenship",
        "clearance",
        "work_mode",
        "source__provider",
    )
    search_fields = ("title", "organization", "location", "external_id")
    raw_id_fields = ("source", "added_by")
    readonly_fields = ("content_hash", "created_at", "updated_at")
    date_hierarchy = "first_seen_at"
    inlines = (FieldReviewInline,)


@admin.register(BoardPosting)
class BoardPostingAdmin(admin.ModelAdmin):
    list_display = ("posting", "board", "saved_by", "saved_at")
    search_fields = ("posting__title", "board__name")
    raw_id_fields = ("board", "posting", "saved_by")


@admin.register(FieldReview)
class FieldReviewAdmin(admin.ModelAdmin):
    list_display = ("posting", "field_name", "confidence", "status", "resolved_at")
    list_filter = ("status", "field_name")
    search_fields = ("posting__title", "field_name")
    raw_id_fields = ("posting", "resolved_by")


@admin.register(Comment)
class CommentAdmin(admin.ModelAdmin):
    list_display = ("board_posting", "author", "created_at")
    search_fields = ("body",)
    raw_id_fields = ("board_posting", "author")

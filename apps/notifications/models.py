from django.conf import settings
from django.core.validators import MaxValueValidator
from django.db import models


class Notification(models.Model):
    class Kind(models.TextChoices):
        TASK_DUE = "TASK_DUE", "Task due"
        DEADLINE_SOON = "DEADLINE_SOON", "Deadline soon"
        NEW_MATCH = "NEW_MATCH", "New match"
        POSTING_CLOSED = "POSTING_CLOSED", "Posting closed"
        WELCOME = "WELCOME", "Welcome"
        NEW_BOARD = "NEW_BOARD", "New board"
        MEMBER_JOINED = "MEMBER_JOINED", "Member joined"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notifications",
    )
    kind = models.CharField(max_length=20, choices=Kind.choices)
    title = models.CharField(max_length=255, blank=True)
    message = models.CharField(max_length=300)
    link_url = models.CharField(max_length=300, blank=True)
    dedupe_key = models.CharField(max_length=200)
    read = models.BooleanField(default=False)
    emailed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = (
            models.Index(fields=["-created_at"]),
            models.Index(fields=["user", "-created_at"]),
            models.Index(fields=["user", "read", "-created_at"]),
        )
        constraints = (
            models.UniqueConstraint(
                fields=("user", "dedupe_key"),
                name="notif_user_dedupe_uniq",
            ),
        )


class NotificationPreference(models.Model):
    """One user's notification settings (at most one row per user).

    A user has no row until they change a setting, so views should use
    NotificationPreference.objects.get_or_create(user=request.user).
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notification_preference",
    )
    email_enabled = models.BooleanField(default=True)
    # Hour of the day (0 to 23) in the user's own time zone.
    digest_hour = models.PositiveSmallIntegerField(
        default=8,
        validators=[MaxValueValidator(23)],
    )

    def __str__(self):
        return f"Notification settings for {self.user}"


class SavedSearch(models.Model):
    """A private, saved Discover filter. Only its owner ever sees it."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="saved_searches",
    )
    name = models.CharField(max_length=100)
    # Same keys as Discover's filters, e.g. {"citizenship": ["NONE_MENTIONED"]}.
    # Run it through apps/postings/filters.py::filter_postings so it matches Discover.
    filters = models.JSONField(default=dict, blank=True)
    # Include new matches in the daily digest.
    alerts_enabled = models.BooleanField(default=True)
    # Only postings first seen after this count as new. Null means never alerted yet.
    last_alerted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)  # newest first, as the settings page lists them
        verbose_name_plural = "saved searches"

    def __str__(self):
        return self.name

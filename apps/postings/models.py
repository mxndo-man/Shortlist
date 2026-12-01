"""Postings: the shared job postings, and how boards save and talk about them.

See docs/contracts.md section 2.4. The choice values match what the extractor service
returns (contracts section 6, "Field values").
"""

import hashlib
from typing import TYPE_CHECKING, ClassVar

from django.conf import settings
from django.db import models
from django.db.models import Q

if TYPE_CHECKING:
    from django.db.models.manager import RelatedManager

    from apps.tracker.models import Application
from django.urls import reverse
from django.utils import timezone


class Posting(models.Model):
    """One real-world job posting, stored once and shared by everyone.

    A null choice field means "we haven't read this yet". NONE_MENTIONED means "we read
    the posting, and it doesn't say". Discover's filters need to tell them apart.
    """

    class DeadlineType(models.TextChoices):
        FIXED = "FIXED", "Fixed date"
        ROLLING = "ROLLING", "Rolling"  # reviewed as applications arrive
        NONE_MENTIONED = "NONE_MENTIONED", "Not mentioned"

    class DegreeLevel(models.TextChoices):
        # degree_levels is a JSON list, so these are the values allowed inside it.
        HIGH_SCHOOL = "HIGH_SCHOOL", "High school"
        ASSOCIATE = "ASSOCIATE", "Associate"
        BACHELOR = "BACHELOR", "Bachelor's"
        MASTER = "MASTER", "Master's"
        PHD = "PHD", "PhD"

    class Citizenship(models.TextChoices):
        US_CITIZEN = "US_CITIZEN", "US citizens only"
        US_PERSON = "US_PERSON", "US citizens or permanent residents"
        NO_SPONSORSHIP = "NO_SPONSORSHIP", "No visa sponsorship"
        WORK_AUTHORIZED = "WORK_AUTHORIZED", "Must be authorized to work"
        NONE_MENTIONED = "NONE_MENTIONED", "Not mentioned"

    class Clearance(models.TextChoices):
        REQUIRED = "REQUIRED", "Must already hold one"
        ABLE_TO_OBTAIN = "ABLE_TO_OBTAIN", "Must be able to get one"
        PREFERRED = "PREFERRED", "Preferred"
        NONE_MENTIONED = "NONE_MENTIONED", "Not mentioned"

    class WorkMode(models.TextChoices):
        ONSITE = "ONSITE", "On-site"
        HYBRID = "HYBRID", "Hybrid"
        REMOTE = "REMOTE", "Remote"
        NONE_MENTIONED = "NONE_MENTIONED", "Not mentioned"

    class PayPeriod(models.TextChoices):
        HOUR = "HOUR", "An hour"
        YEAR = "YEAR", "A year"
        UNKNOWN = "UNKNOWN", "Not stated"

    class ExtractionStatus(models.TextChoices):
        PENDING = "PENDING", "Waiting for the AI"
        EXTRACTING = "EXTRACTING", "AI is reading it"
        DONE = "DONE", "Done"
        FAILED = "FAILED", "Failed"
        MANUAL = "MANUAL", "Filled in by hand"

    class Status(models.TextChoices):
        OPEN = "OPEN", "Open"
        CLOSED = "CLOSED", "Closed"

    # Values for field_sources (contracts section 3). Precedence: user > api > model/rules.
    SOURCE_USER = "user"
    SOURCE_API = "api"
    SOURCE_MODEL = "model"
    SOURCE_RULES = "rules"

    # ---- Where it came from ----
    source = models.ForeignKey(
        "ingestion.Source", null=True, blank=True, on_delete=models.SET_NULL
    )  # empty for hand-added postings
    # The posting's ID on the job board.
    external_id = models.CharField(max_length=100, blank=True)
    source_url = models.URLField(max_length=500, blank=True)  # users apply here
    source_text = models.TextField()  # the plain-text description the AI reads
    # The job board's location exactly as it lists it. Not shown: `location` holds the AI's
    # cleaned-up version. Sent to the AI in the posting's header, as in training.
    source_location = models.CharField(max_length=400, blank=True)
    content_hash = models.CharField(max_length=71, db_index=True)  # "sha256:" + 64 hex
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="added_postings",
    )  # never shown to other users

    # ---- What we know about it ----
    title = models.CharField(max_length=300)
    organization = models.CharField(max_length=200)
    deadline = models.DateField(null=True, blank=True)  # a day, not a time
    deadline_type = models.CharField(
        max_length=20, choices=DeadlineType.choices, null=True, blank=True
    )
    start_term = models.CharField(max_length=50, blank=True)  # e.g. "Summer 2027"
    degree_levels = models.JSONField(default=list, blank=True)  # DegreeLevel values
    citizenship = models.CharField(
        max_length=20, choices=Citizenship.choices, null=True, blank=True
    )
    clearance = models.CharField(
        max_length=20, choices=Clearance.choices, null=True, blank=True
    )
    # Job boards send locations up to ~330 characters, so leave some headroom.
    location = models.CharField(max_length=400, blank=True)
    work_mode = models.CharField(
        max_length=20, choices=WorkMode.choices, null=True, blank=True
    )
    pay_min = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True
    )
    pay_max = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True
    )
    pay_period = models.CharField(
        max_length=10, choices=PayPeriod.choices, null=True, blank=True
    )
    # The extractor returns a currency (USD, CAD, EUR, ...). Blank: not stated.
    pay_currency = models.CharField(max_length=3, blank=True)  # ISO code, e.g. "USD"
    skills = models.JSONField(default=list, blank=True)
    # Where each field's value came from: {"deadline": "model", "title": "api"}
    field_sources = models.JSONField(default=dict, blank=True)
    # Confidence and evidence for AI-filled fields:
    # {"deadline": {"confidence": 0.94, "evidence": "Applications close Nov 15."}}
    field_details = models.JSONField(default=dict, blank=True)

    # ---- Bookkeeping ----
    extraction_status = models.CharField(
        max_length=20,
        choices=ExtractionStatus.choices,
        default=ExtractionStatus.PENDING,
    )
    extraction_model_version = models.CharField(max_length=50, blank=True)
    verified = models.BooleanField(default=False)  # every flagged field resolved
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.OPEN
    )
    # When we first saw it; used for "new posting" alerts.
    first_seen_at = models.DateTimeField(default=timezone.now)
    last_seen_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Django adds these at runtime; the annotations tell pyright about them.
    fieldreview_set: RelatedManager[FieldReview]
    application_set: RelatedManager[Application]

    class Meta:
        ordering = ("deadline", "id")
        constraints: ClassVar[list] = [
            # A sync never adds the same job twice. Hand-added postings (no source, no
            # external_id) are left out, so there can be many of them; content_hash
            # catches their duplicates instead.
            models.UniqueConstraint(
                fields=["source", "external_id"],
                condition=Q(source__isnull=False) & ~Q(external_id=""),
                name="one_posting_per_source_external_id",
            ),
        ]
        # Indexes keep Discover's filters fast as postings grow.
        indexes: ClassVar[list] = [
            models.Index(fields=["deadline"], name="posting_deadline_idx"),
            models.Index(fields=["citizenship"], name="posting_citizenship_idx"),
            models.Index(fields=["clearance"], name="posting_clearance_idx"),
            models.Index(fields=["status"], name="posting_status_idx"),
        ]

    def __str__(self):
        return f"{self.title} ({self.organization})"

    def get_absolute_url(self):
        return reverse("postings:detail", args=[self.pk])

    @staticmethod
    def hash_text(text):
        """The content_hash for some text: "sha256:" + 64 hex characters."""
        return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()

    def save(self, *args, **kwargs):
        # Hand-added postings don't get a hash from the extractor, so make one.
        if not self.content_hash and self.source_text:
            self.content_hash = self.hash_text(self.source_text)
        return super().save(*args, **kwargs)


class BoardPosting(models.Model):
    """A board's saved link to a posting. The board's comments hang off this.

    No related_name on purpose: the templates read board.boardposting_set.
    """

    board = models.ForeignKey("boards.Board", on_delete=models.CASCADE)
    posting = models.ForeignKey(Posting, on_delete=models.CASCADE)
    saved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="saved_board_postings",
    )
    saved_at = models.DateTimeField(auto_now_add=True)

    # The raw ids behind the foreign keys (Django adds them); annotated for pyright.
    board_id: int
    saved_by_id: int | None
    comment_set: RelatedManager[Comment]

    class Meta:
        constraints: ClassVar[list] = [
            # A board saves each posting once.
            models.UniqueConstraint(
                fields=["board", "posting"], name="one_board_posting_per_board"
            ),
        ]

    def __str__(self):
        return f"{self.posting} on {self.board}"

    def get_absolute_url(self):
        # The board page with this posting selected.
        return f"{self.board.get_absolute_url()}?item={self.pk}"


class FieldReview(models.Model):
    """One field the AI wasn't confident about, waiting for a person to check it."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "Waiting for review"
        ACCEPTED = "ACCEPTED", "Accepted"
        EDITED = "EDITED", "Edited"

    posting = models.ForeignKey(Posting, on_delete=models.CASCADE)
    field_name = models.CharField(max_length=50)  # e.g. "citizenship"
    # What the AI guessed. JSON so it can hold any field's type. Null is allowed
    # because "no deadline" can itself be the guess.
    proposed_value = models.JSONField(null=True, blank=True)
    # 0 to 1. Null for postings from the extractor's batch run, which had no score.
    confidence = models.FloatField(null=True, blank=True)
    evidence = models.TextField(blank=True)  # the sentence the guess came from
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.PENDING
    )
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="resolved_field_reviews",
    )
    resolved_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.field_name} on {self.posting}"

    def get_absolute_url(self):
        # The field's tile on the posting page.
        return f"{self.posting.get_absolute_url()}#fact-{self.field_name}"


class Comment(models.Model):
    """A note on a board's saved posting. Only that board's members see it."""

    board_posting = models.ForeignKey(BoardPosting, on_delete=models.CASCADE)
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="posting_comments",
    )  # comments survive if the author deletes their account
    body = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("created_at", "id")  # oldest first, like a conversation

    def __str__(self):
        return f"Comment by {self.author} on {self.board_posting}"

    def get_absolute_url(self):
        return f"{self.board_posting.get_absolute_url()}#comment-{self.pk}"

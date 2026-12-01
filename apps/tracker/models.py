from typing import TYPE_CHECKING, ClassVar

from django.conf import settings
from django.db import models
from django.urls import reverse

if TYPE_CHECKING:
    from django.db.models.manager import RelatedManager


class Application(models.Model):
    """One user's application to one posting.

    The posting is shared by everyone; the application (status, notes, dates)
    belongs to just this user.
    """

    class Status(models.TextChoices):
        """Where the application is in the pipeline, in order.

        The first five are the Tracker board's columns. REJECTED and WITHDRAWN
        are "closed" and show in the list under the board.
        """

        SAVED = "SAVED", "Saved"
        APPLYING = "APPLYING", "Applying"
        APPLIED = "APPLIED", "Applied"
        INTERVIEW = "INTERVIEW", "Interview"
        OFFER = "OFFER", "Offer"
        REJECTED = "REJECTED", "Rejected"
        WITHDRAWN = "WITHDRAWN", "Withdrawn"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    # PROTECT: a posting someone applied to can't be deleted out from under them.
    posting = models.ForeignKey("postings.Posting", on_delete=models.PROTECT)
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.SAVED
    )
    applied_on = models.DateField(null=True, blank=True)
    # For example an interview time.
    next_step_at = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Django adds this at runtime; the annotation tells pyright about it.
    task_set: RelatedManager[Task]

    class Meta:
        ordering = ("-updated_at",)
        constraints: ClassVar[list] = [
            models.UniqueConstraint(
                fields=["user", "posting"], name="one_application_per_posting"
            ),
        ]

    def __str__(self):
        return f"{self.user} -> {self.posting} ({self.status})"

    def get_absolute_url(self):
        # Its own page (status, dates, notes, tasks); the posting page's "Open in tracker".
        return reverse("tracker:application_detail", args=[self.pk])


class Task(models.Model):
    """A to-do with a due date, optionally tied to one application.

    For example "ask for a rec letter" linked to the application it's for.
    """

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    # SET_NULL: deleting the application keeps the task, just unlinked.
    application = models.ForeignKey(
        Application, null=True, blank=True, on_delete=models.SET_NULL
    )
    title = models.CharField(max_length=200)
    due_at = models.DateTimeField()
    done = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("done", "due_at")
        # "Due this week" and the TASK_DUE digest look up open tasks by due date.
        indexes: ClassVar[list] = [
            models.Index(
                fields=["user", "done", "due_at"], name="task_user_done_due_idx"
            ),
        ]

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        # Its own page: edit or delete it.
        return reverse("tracker:task_detail", args=[self.pk])

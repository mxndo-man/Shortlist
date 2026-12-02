from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.test import TestCase
from django.utils import timezone

from apps.postings.models import Posting
from apps.ui.templatetags.ui import APPLICATION_STATUSES

from .models import Application, Task


def make_posting(number=1):
    """A minimal hand-added posting (no source)."""
    return Posting.objects.create(
        title=f"Software Intern {number}",
        organization="Example Corp",
        source_text="Example posting text.",
        content_hash=f"sha256:{number:064d}",
        first_seen_at=timezone.now(),
    )


class TrackerModelTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.user = user_model.objects.create_user(
            username="student",
            email="student@example.com",
            password="test-password",
        )
        self.other_user = user_model.objects.create_user(
            username="other",
            email="other@example.com",
            password="test-password",
        )
        self.posting = make_posting()

    def test_new_application_starts_saved(self):
        application = Application.objects.create(user=self.user, posting=self.posting)
        self.assertEqual(application.status, Application.Status.SAVED)

    def test_one_application_per_user_and_posting(self):
        Application.objects.create(user=self.user, posting=self.posting)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Application.objects.create(user=self.user, posting=self.posting)

    def test_two_users_can_apply_to_the_same_posting(self):
        Application.objects.create(user=self.user, posting=self.posting)
        Application.objects.create(user=self.other_user, posting=self.posting)
        self.assertEqual(self.posting.application_set.count(), 2)

    def test_posting_with_an_application_cannot_be_deleted(self):
        Application.objects.create(user=self.user, posting=self.posting)
        with self.assertRaises(ProtectedError):
            self.posting.delete()

    def test_deleting_an_application_keeps_its_tasks(self):
        application = Application.objects.create(user=self.user, posting=self.posting)
        task = Task.objects.create(
            user=self.user,
            application=application,
            title="Ask for a rec letter",
            due_at=timezone.now() + timedelta(days=3),
        )
        application.delete()
        task.refresh_from_db()
        self.assertIsNone(task.application)

    def test_deleting_a_user_deletes_their_applications_and_tasks(self):
        Application.objects.create(user=self.user, posting=self.posting)
        Task.objects.create(
            user=self.user, title="Write cover letter", due_at=timezone.now()
        )
        self.user.delete()
        self.assertFalse(Application.objects.exists())
        self.assertFalse(Task.objects.exists())

    def test_task_set_is_the_reverse_name_templates_use(self):
        application = Application.objects.create(user=self.user, posting=self.posting)
        Task.objects.create(
            user=self.user, application=application, title="Prep", due_at=timezone.now()
        )
        self.assertEqual(application.task_set.count(), 1)

    def test_statuses_match_the_ui_list(self):
        # The Tracker board's columns come from this list in apps/ui.
        self.assertEqual(list(Application.Status.choices), list(APPLICATION_STATUSES))

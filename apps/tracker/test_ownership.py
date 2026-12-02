"""Step 10: nobody can see or change another person's applications or tasks.

Each test logs in as an intruder and tries every tracker page and form against the
victim's rows. Every attempt must be a 404 (as if the row didn't exist) or simply not show
the row, and the victim's data must be unchanged afterwards.
"""

from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import CustomUser

from .models import Application, Task
from .tests import make_posting


def user(name):
    return CustomUser.objects.create_user(
        username=name, email=f"{name}@example.com", password="pass12345"
    )


class OwnershipTests(TestCase):
    def setUp(self):
        self.victim = user("victim")
        self.intruder = user("intruder")
        self.posting = make_posting(1)
        self.application = Application.objects.create(
            user=self.victim,
            posting=self.posting,
            status=Application.Status.INTERVIEW,
            notes="Private notes about the interview.",
        )
        self.task = Task.objects.create(
            user=self.victim,
            application=self.application,
            title="Private task",
            due_at=timezone.now() + timedelta(days=1),
        )
        # The intruder has their own application, to try linking across.
        self.intruders_application = Application.objects.create(
            user=self.intruder, posting=make_posting(2)
        )
        self.client.force_login(self.intruder)

    def tearDown(self):
        # Whatever the intruder tried, the victim's rows are exactly as they were.
        self.application.refresh_from_db()
        self.task.refresh_from_db()
        self.assertEqual(self.application.status, Application.Status.INTERVIEW)
        self.assertEqual(self.application.notes, "Private notes about the interview.")
        self.assertEqual(self.application.user, self.victim)
        self.assertEqual(self.task.title, "Private task")
        self.assertFalse(self.task.done)
        self.assertEqual(self.task.user, self.victim)
        self.assertEqual(self.task.application, self.application)

    def assert_404(self, response):
        self.assertEqual(response.status_code, 404)

    # ---- Seeing ---------------------------------------------------------------------

    def test_lists_never_show_them(self):
        board = self.client.get(reverse("tracker:applications"))
        tasks = self.client.get(reverse("tracker:tasks"))
        for response in (board, tasks):
            self.assertNotContains(response, "Private task")
            self.assertNotContains(response, "Software Intern 1")

    def test_detail_pages_are_404(self):
        self.assert_404(self.client.get(self.application.get_absolute_url()))
        self.assert_404(self.client.get(self.task.get_absolute_url()))

    def test_posting_page_doesnt_show_their_application(self):
        response = self.client.get(self.posting.get_absolute_url())
        self.assertIsNone(response.context["application"])
        self.assertNotContains(response, self.application.get_absolute_url())

    # ---- Changing -------------------------------------------------------------------

    def test_editing_is_404(self):
        self.assert_404(
            self.client.post(
                self.application.get_absolute_url(), {"status": "OFFER", "notes": "hi"}
            )
        )
        self.assert_404(
            self.client.post(
                self.task.get_absolute_url(),
                {"title": "Mine now", "due_at": "2026-12-01T10:00"},
            )
        )

    def test_moving_and_ticking_are_404(self):
        self.assert_404(
            self.client.post(
                reverse("tracker:move_application"),
                {"application": self.application.pk, "status": "REJECTED"},
            )
        )
        self.assert_404(
            self.client.post(
                reverse("tracker:toggle_task"), {"task": self.task.pk, "done": "1"}
            )
        )

    def test_deleting_is_404(self):
        self.assert_404(
            self.client.post(
                reverse("tracker:delete_application", args=[self.application.pk])
            )
        )
        self.assert_404(
            self.client.post(reverse("tracker:delete_task", args=[self.task.pk]))
        )
        self.assertTrue(Application.objects.filter(pk=self.application.pk).exists())
        self.assertTrue(Task.objects.filter(pk=self.task.pk).exists())

    def test_cant_hang_a_task_on_their_application(self):
        # A forged application id isn't in the intruder's choices, so the form refuses it.
        self.client.post(
            reverse("tracker:add_task"),
            {
                "title": "Sneaky",
                "due_at": "2026-12-01T10:00",
                "application": self.application.pk,
            },
        )
        self.assertFalse(Task.objects.filter(title="Sneaky").exists())
        mine = Task.objects.create(
            user=self.intruder, title="Mine", due_at=timezone.now()
        )
        self.client.post(
            mine.get_absolute_url(),
            {
                "title": "Mine",
                "due_at": "2026-12-01T10:00",
                "application": self.application.pk,
            },
        )
        mine.refresh_from_db()
        self.assertIsNone(mine.application)

    def test_tracking_the_same_posting_makes_my_own(self):
        # Tracking a posting someone else tracks creates the intruder's own application;
        # it never touches or returns theirs.
        self.client.post(reverse("tracker:track"), {"posting": self.posting.pk})
        self.assertEqual(Application.objects.filter(posting=self.posting).count(), 2)

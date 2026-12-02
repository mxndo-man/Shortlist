"""The application pages (step 8): track, the board, move, the detail page, delete.

Every view filters by the logged-in user, so the "someone else's" tests matter most.
"""

from datetime import date, timedelta

from django.contrib.messages import get_messages
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import CustomUser

from .models import Application, Task
from .tests import make_posting

BOARD = reverse("tracker:applications")
TRACK = reverse("tracker:track")
MOVE = reverse("tracker:move_application")


def user(name):
    return CustomUser.objects.create_user(
        username=name, email=f"{name}@example.com", password="pass12345"
    )


class TrackerTestCase(TestCase):
    def setUp(self):
        self.me = user("student")
        self.other = user("someone")
        self.posting = make_posting(1)
        self.client.force_login(self.me)

    def messages(self, response):
        return [str(m) for m in get_messages(response.wsgi_request)]

    def mine(self, status=Application.Status.SAVED, number=None, **fields):
        posting = make_posting(number) if number else self.posting
        return Application.objects.create(
            user=self.me, posting=posting, status=status, **fields
        )


class TrackTests(TrackerTestCase):
    def test_track_starts_a_saved_application_once(self):
        response = self.client.post(
            TRACK, {"posting": self.posting.pk, "next": "/postings/1/"}
        )
        self.assertRedirects(response, "/postings/1/", fetch_redirect_response=False)
        self.assertIn("Added to your tracker.", self.messages(response))
        application = Application.objects.get()
        self.assertEqual(
            (application.user, application.posting, application.status),
            (self.me, self.posting, Application.Status.SAVED),
        )
        self.client.post(TRACK, {"posting": self.posting.pk})
        self.assertEqual(Application.objects.count(), 1)

    def test_the_posting_page_then_links_to_it(self):
        self.client.post(TRACK, {"posting": self.posting.pk})
        page = self.client.get(self.posting.get_absolute_url())
        self.assertContains(page, "Open in tracker")
        self.assertContains(page, Application.objects.get().get_absolute_url())

    def test_someone_elses_application_doesnt_count_as_mine(self):
        Application.objects.create(user=self.other, posting=self.posting)
        self.client.post(TRACK, {"posting": self.posting.pk})
        self.assertEqual(Application.objects.filter(user=self.me).count(), 1)

    def test_bad_requests(self):
        self.assertEqual(self.client.post(TRACK, {}).status_code, 400)
        self.assertEqual(self.client.post(TRACK, {"posting": 999}).status_code, 404)
        self.assertEqual(self.client.get(TRACK).status_code, 405)
        self.client.logout()
        response = self.client.post(TRACK, {"posting": self.posting.pk})
        self.assertIn(reverse("login"), response["Location"])
        self.assertFalse(Application.objects.exists())


class BoardTests(TrackerTestCase):
    def test_columns_and_the_closed_list(self):
        self.mine(Application.Status.APPLIED, number=2)
        self.mine(Application.Status.INTERVIEW, number=3)
        self.mine(Application.Status.REJECTED, number=4)
        Application.objects.create(user=self.other, posting=make_posting(5))
        response = self.client.get(BOARD)
        self.assertEqual(response.status_code, 200)
        columns = {c["status"]: c["applications"] for c in response.context["columns"]}
        self.assertEqual(
            [a.posting.title for a in columns["APPLIED"]], ["Software Intern 2"]
        )
        self.assertEqual(len(columns["INTERVIEW"]), 1)
        self.assertEqual(
            [a.posting.title for a in response.context["closed"]], ["Software Intern 4"]
        )
        self.assertNotContains(response, "Software Intern 5")  # someone else's
        self.assertContains(response, "2 applications in progress")
        self.assertContains(response, "Notes and details")

    def test_add_an_application_points_to_discover(self):
        response = self.client.get(BOARD)
        self.assertContains(response, "Find it in Discover")
        self.assertNotContains(response, "its text or a PDF")

    def test_brand_new_user_sees_empty_columns(self):
        response = self.client.get(BOARD)
        self.assertContains(response, "0 applications in progress")
        self.assertContains(response, "No offers yet.")

    def test_query_count_doesnt_grow_with_applications(self):
        def count():
            with CaptureQueriesContext(connection) as ctx:
                self.client.get(BOARD)
            return len(ctx)

        self.mine(number=2)
        few = count()
        for n in range(3, 7):
            application = self.mine(Application.Status.APPLYING, number=n)
            Task.objects.create(
                user=self.me,
                application=application,
                title="Ask for a letter",
                due_at=timezone.now() + timedelta(days=2),
            )
        self.assertEqual(count(), few)

    def test_needs_log_in(self):
        self.client.logout()
        self.assertIn(reverse("login"), self.client.get(BOARD)["Location"])


class MoveTests(TrackerTestCase):
    def move(self, application, status):
        return self.client.post(
            MOVE, {"application": application.pk, "status": status, "next": BOARD}
        )

    def test_move_changes_the_status_and_goes_back(self):
        application = self.mine()
        response = self.move(application, "INTERVIEW")
        self.assertRedirects(response, BOARD, fetch_redirect_response=False)
        application.refresh_from_db()
        self.assertEqual(application.status, "INTERVIEW")

    def test_moving_to_applied_fills_the_date_once(self):
        application = self.mine()
        self.move(application, "APPLIED")
        application.refresh_from_db()
        self.assertEqual(application.applied_on, timezone.localdate())
        application.applied_on = date(2026, 10, 1)
        application.save()
        self.move(application, "SAVED")
        self.move(application, "APPLIED")
        application.refresh_from_db()
        self.assertEqual(application.applied_on, date(2026, 10, 1))  # kept

    def test_reopen_sends_saved(self):
        application = self.mine(Application.Status.WITHDRAWN)
        self.move(application, "SAVED")
        application.refresh_from_db()
        self.assertEqual(application.status, "SAVED")

    def test_unknown_status_is_refused(self):
        application = self.mine()
        self.assertEqual(self.move(application, "HIRED").status_code, 400)
        application.refresh_from_db()
        self.assertEqual(application.status, "SAVED")

    def test_cant_move_someone_elses(self):
        theirs = Application.objects.create(user=self.other, posting=self.posting)
        self.assertEqual(self.move(theirs, "REJECTED").status_code, 404)
        theirs.refresh_from_db()
        self.assertEqual(theirs.status, "SAVED")


class DetailTests(TrackerTestCase):
    def setUp(self):
        super().setUp()
        self.application = self.mine(notes="Talked to the recruiter.")
        self.url = self.application.get_absolute_url()

    def test_shows_the_application_its_posting_and_its_tasks(self):
        Task.objects.create(
            user=self.me,
            application=self.application,
            title="Send thank-you note",
            due_at=timezone.now() + timedelta(days=1),
        )
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Talked to the recruiter.")
        self.assertContains(response, "Send thank-you note")
        self.assertContains(response, self.posting.get_absolute_url())

    def test_edit_saves_status_dates_and_notes(self):
        response = self.client.post(
            self.url,
            {
                "status": "INTERVIEW",
                "applied_on": "2026-11-02",
                "next_step_at": "2026-12-03T14:30",
                "notes": "Second round with the team.",
            },
        )
        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, "INTERVIEW")
        self.assertEqual(self.application.applied_on, date(2026, 11, 2))
        local = timezone.localtime(self.application.next_step_at)
        self.assertEqual((local.day, local.hour, local.minute), (3, 14, 30))
        self.assertEqual(self.application.notes, "Second round with the team.")

    def test_a_bad_date_shows_the_error_and_saves_nothing(self):
        response = self.client.post(
            self.url, {"status": "APPLIED", "applied_on": "soon", "notes": "x"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Enter a valid date.")
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, "SAVED")

    def test_someone_elses_is_404_to_read_and_to_edit(self):
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(
            self.client.post(self.url, {"status": "OFFER", "notes": ""}).status_code,
            404,
        )
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, "SAVED")


class DeleteTests(TrackerTestCase):
    def setUp(self):
        super().setUp()
        self.application = self.mine()
        self.url = reverse("tracker:delete_application", args=[self.application.pk])

    def test_delete_keeps_its_tasks_unlinked(self):
        task = Task.objects.create(
            user=self.me,
            application=self.application,
            title="Prep",
            due_at=timezone.now(),
        )
        response = self.client.post(self.url)
        self.assertRedirects(response, BOARD, fetch_redirect_response=False)
        self.assertFalse(Application.objects.exists())
        task.refresh_from_db()
        self.assertIsNone(task.application)

    def test_someone_elses_is_404_and_stays(self):
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(self.url).status_code, 404)
        self.assertTrue(Application.objects.exists())

    def test_get_is_not_allowed(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)

    def test_remove_is_on_every_card_and_in_the_closed_list(self):
        closed = self.mine(Application.Status.REJECTED, number=2)
        board = self.client.get(BOARD)
        for application in (self.application, closed):
            url = reverse("tracker:delete_application", args=[application.pk])
            self.assertContains(board, f'action="{url}"')
        self.assertContains(board, "from your tracker")

    def test_remove_goes_back_and_leaves_the_posting(self):
        response = self.client.post(self.url, {"next": BOARD + "?x=1"})
        self.assertRedirects(response, BOARD + "?x=1", fetch_redirect_response=False)
        self.assertIn(
            f"Removed {self.posting.title} from your tracker.",
            [str(m) for m in get_messages(response.wsgi_request)],
        )
        self.posting.refresh_from_db()  # the shared posting is untouched
        # And it can be tracked again from its page.
        self.client.post(TRACK, {"posting": self.posting.pk})
        self.assertEqual(Application.objects.filter(user=self.me).count(), 1)

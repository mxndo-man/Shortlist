"""The home dashboard (/home/, #27, user story 13)."""

from datetime import timedelta
from decimal import Decimal

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.accounts.models import CustomUser
from apps.boards.models import Board, Membership
from apps.notifications.models import SavedSearch
from apps.postings.models import BoardPosting, Comment, Posting
from apps.tracker.models import Application, Task

HOME = "/home/"


def user(name):
    return CustomUser.objects.create_user(
        username=name, email=f"{name}@example.com", password="pass12345"
    )


def posting(title, days=None, **fields):
    deadline = timezone.localdate() + timedelta(days=days) if days is not None else None
    return Posting.objects.create(
        title=title,
        organization="Example Corp",
        source_text=f"Text of {title}",
        deadline=deadline,
        **fields,
    )


def board_for(person, name="Our board"):
    board = Board.objects.create(name=name, created_by=person)
    Membership.objects.create(board=board, user=person, role="OWNER")
    return board


class HomeTestCase(TestCase):
    def setUp(self):
        self.me = user("student")
        self.friend = user("friend")
        self.client.force_login(self.me)

    def home(self):
        return self.client.get(HOME)


class NewUserTests(HomeTestCase):
    def test_a_brand_new_user_sees_every_empty_state(self):
        response = self.home()
        self.assertEqual(response.status_code, 200)
        for text in (
            "0 postings close in the next two weeks, and 0 tasks are due this week.",
            "Nothing closes in the next two weeks.",
            "Save this search",
            "Nothing tracked yet.",
            "Nothing due this week.",
            "When friends comment on postings in your boards",
        ):
            with self.subTest(text=text):
                self.assertContains(response, text)

    def test_needs_log_in(self):
        self.client.logout()
        self.assertEqual(self.home().status_code, 302)


class ClosingSoonTests(HomeTestCase):
    def test_only_my_postings_closing_in_14_days_soonest_first(self):
        board = board_for(self.me)
        on_board = posting("On my board", days=10)
        tracked = posting("Tracked", days=3)
        both = posting("Both", days=5)
        for p in (on_board, both):
            BoardPosting.objects.create(board=board, posting=p)
        for p in (tracked, both):
            Application.objects.create(user=self.me, posting=p)
        # Not shown: too far off, not mine, given up on, closed, already past.
        BoardPosting.objects.create(board=board, posting=posting("Far", days=20))
        posting("Not mine", days=2)
        Application.objects.create(
            user=self.me, posting=posting("Rejected", days=2), status="REJECTED"
        )
        BoardPosting.objects.create(
            board=board, posting=posting("Closed", days=2, status="CLOSED")
        )
        BoardPosting.objects.create(board=board, posting=posting("Past", days=-1))
        friends = board_for(self.friend, "Friend's board")
        BoardPosting.objects.create(board=friends, posting=posting("Theirs", days=2))

        response = self.home()
        self.assertEqual(
            [p.title for p in response.context["closing"]],
            ["Tracked", "Both", "On my board"],  # "Both" once, not twice
        )
        self.assertContains(response, "3 postings close in the next two weeks")


class NewMatchesTests(HomeTestCase):
    def test_newest_alerting_search_newest_postings_at_most_three(self):
        now = timezone.now()
        for n in range(5):
            posting(
                f"Paid {n}",
                pay_max=Decimal(20),
                pay_period="HOUR",
                first_seen_at=now - timedelta(days=n),
            )
        posting("Unpaid")
        SavedSearch.objects.create(user=self.me, name="Old", filters={"q": "Unpaid"})
        SavedSearch.objects.create(
            user=self.me, name="Muted", filters={}, alerts_enabled=False
        )
        search = SavedSearch.objects.create(
            user=self.me, name="Paid ones", filters={"paid": True}
        )
        # Saved searches are newest first; "Muted" is newer than "Old" but has alerts off.
        SavedSearch.objects.filter(pk=search.pk).update(created_at=now + timedelta(1))
        response = self.home()
        self.assertEqual(response.context["saved_search"], search)
        self.assertEqual(
            [p.title for p in response.context["new_matches"]],
            ["Paid 0", "Paid 1", "Paid 2"],
        )
        self.assertContains(response, "From your saved search “Paid ones”")

    def test_leaves_out_what_is_already_closing_soon(self):
        soon = posting("Soon", days=2, pay_max=Decimal(20), pay_period="HOUR")
        Application.objects.create(user=self.me, posting=soon)
        posting("Other", pay_max=Decimal(20), pay_period="HOUR")
        SavedSearch.objects.create(user=self.me, name="Paid", filters={"paid": True})
        self.assertEqual(
            [p.title for p in self.home().context["new_matches"]], ["Other"]
        )

    def test_someone_elses_saved_search_never_shows(self):
        SavedSearch.objects.create(user=self.friend, name="Theirs", filters={})
        self.assertIsNone(self.home().context["saved_search"])


class TrackerCardsTests(HomeTestCase):
    def test_counts_and_this_weeks_tasks_are_mine_only(self):
        application = Application.objects.create(
            user=self.me, posting=posting("Mine"), status="APPLIED"
        )
        Application.objects.create(user=self.friend, posting=posting("Theirs"))
        Task.objects.create(
            user=self.me,
            application=application,
            title="Send thank-you note",
            due_at=timezone.now() + timedelta(days=2),
        )
        Task.objects.create(
            user=self.friend,
            title="Their task",
            due_at=timezone.now() + timedelta(days=1),
        )
        response = self.home()
        self.assertEqual(len(response.context["applications"]), 1)
        self.assertContains(response, "1 in progress")
        self.assertContains(response, "Send thank-you note")
        self.assertNotContains(response, "Their task")


class ActivityTests(HomeTestCase):
    def test_others_comments_on_my_boards_newest_first_at_most_three(self):
        board = board_for(self.me)
        Membership.objects.create(board=board, user=self.friend)
        item = BoardPosting.objects.create(board=board, posting=posting("Shared"))
        now = timezone.now()
        for n in range(4):
            comment = Comment.objects.create(
                board_posting=item, author=self.friend, body=f"Comment {n}"
            )
            Comment.objects.filter(pk=comment.pk).update(
                created_at=now - timedelta(hours=n)
            )
        Comment.objects.create(board_posting=item, author=self.me, body="My own")
        elsewhere = BoardPosting.objects.create(
            board=board_for(self.friend, "Not mine"), posting=posting("Elsewhere")
        )
        Comment.objects.create(
            board_posting=elsewhere, author=self.friend, body="Secret"
        )

        response = self.home()
        self.assertEqual(
            [c.body for c in response.context["activity"]],
            ["Comment 0", "Comment 1", "Comment 2"],
        )
        self.assertNotContains(response, "My own")
        self.assertNotContains(response, "Secret")


class QueryCountTests(HomeTestCase):
    def test_doesnt_grow_with_data(self):
        def count():
            with CaptureQueriesContext(connection) as ctx:
                self.home()
            return len(ctx)

        board = board_for(self.me)
        Membership.objects.create(board=board, user=self.friend)
        SavedSearch.objects.create(user=self.me, name="All", filters={})

        def add(n):
            p = posting(f"P{n}", days=3)
            item = BoardPosting.objects.create(board=board, posting=p)
            application = Application.objects.create(user=self.me, posting=p)
            Task.objects.create(
                user=self.me,
                application=application,
                title=f"T{n}",
                due_at=timezone.now() + timedelta(days=1),
            )
            Comment.objects.create(board_posting=item, author=self.friend, body="hi")

        add(0)
        few = count()
        for n in range(1, 5):
            add(n)
        self.assertEqual(count(), few)

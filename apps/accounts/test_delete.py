"""Deleting your own account (Settings > Delete account)."""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import CustomUser
from apps.boards.models import Board, Membership
from apps.boards.services import create_user_board, join_by_code
from apps.notifications.models import Notification, SavedSearch
from apps.postings.models import BoardPosting, Comment
from apps.postings.tests import make_posting
from apps.tracker.models import Application

DELETE = reverse("accounts:delete")
PASSWORD = "Strong-password-834!"


class DeleteAccountTests(TestCase):
    def setUp(self):
        users = CustomUser.objects
        self.me = users.create_user("me", "me@example.com", PASSWORD)
        self.friend = users.create_user("friend", "friend@example.com", PASSWORD)
        self.later = users.create_user("later", "later@example.com", PASSWORD)
        self.shared = create_user_board(self.me, "Shared")
        join_by_code(self.friend, self.shared.join_code)
        join_by_code(self.later, self.shared.join_code)
        self.solo = create_user_board(self.me, "Just me")
        self.theirs = create_user_board(self.friend, "Friend's")
        join_by_code(self.me, self.theirs.join_code)
        self.posting = make_posting()
        self.client.force_login(self.me)

    def _comment(self, board, author, body):
        item, _ = BoardPosting.objects.get_or_create(
            board=board, posting=self.posting, defaults={"saved_by": self.me}
        )
        return Comment.objects.create(board_posting=item, author=author, body=body)

    def test_page_lists_what_happens_to_each_board(self):
        response = self.client.get(DELETE)
        self.assertContains(response, "Shared</span> goes to friend")
        self.assertContains(response, "Just me")
        # A board I'm only a member of isn't listed (its name is still in the bell menu's
        # "You joined ..." notification, so look for it as a listed board).
        self.assertNotContains(response, "Friend&#x27;s</span>")

    def test_wrong_password_deletes_nothing(self):
        response = self.client.post(DELETE, {"password": "nope"})
        self.assertContains(response, "That password is wrong.")
        self.assertTrue(get_user_model().objects.filter(pk=self.me.pk).exists())

    def test_deleting_removes_my_data_and_hands_shared_boards_on(self):
        mine_here = self._comment(self.shared, self.me, "mine")
        friends = self._comment(self.shared, self.friend, "friend's")
        self._comment(self.theirs, self.me, "mine elsewhere")
        Application.objects.create(user=self.me, posting=self.posting)
        SavedSearch.objects.create(user=self.me, name="s", filters={})

        response = self.client.post(DELETE, {"password": PASSWORD})

        self.assertRedirects(
            response, reverse("landing"), fetch_redirect_response=False
        )
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertFalse(get_user_model().objects.filter(username="me").exists())
        # The shared board stays, owned by the member who joined first.
        self.assertEqual(
            Membership.objects.get(board=self.shared, user=self.friend).role,
            Membership.Role.OWNER,
        )
        self.assertEqual(
            Membership.objects.get(board=self.shared, user=self.later).role,
            Membership.Role.MEMBER,
        )
        # The board only I was on is gone; my membership elsewhere is gone, the board isn't.
        self.assertFalse(Board.objects.filter(pk=self.solo.pk).exists())
        self.assertTrue(Board.objects.filter(pk=self.theirs.pk).exists())
        # All my comments go; the friend's stays; what I saved stays, without my name.
        self.assertEqual(list(Comment.objects.all()), [friends])
        self.assertFalse(Comment.objects.filter(pk=mine_here.pk).exists())
        self.assertIsNone(BoardPosting.objects.get(board=self.shared).saved_by)
        self.assertFalse(Application.objects.exists())
        self.assertFalse(SavedSearch.objects.exists())
        self.assertFalse(Notification.objects.filter(user_id=self.me.pk).exists())

    def test_the_new_owner_can_manage_the_board(self):
        self.client.post(DELETE, {"password": PASSWORD})
        self.client.force_login(self.friend)
        response = self.client.post(
            reverse("boards:edit", args=[self.shared.pk]), {"name": "Renamed"}
        )
        self.assertEqual(response.status_code, 302)
        self.shared.refresh_from_db()
        self.assertEqual(self.shared.name, "Renamed")

    def test_the_new_owner_hears_when_someone_joins(self):
        self.client.post(DELETE, {"password": PASSWORD})
        self.shared.refresh_from_db()
        self.assertEqual(self.shared.created_by, self.friend)
        newcomer = CustomUser.objects.create_user("new", "new@example.com", PASSWORD)
        before = Notification.objects.filter(user=self.friend).count()
        join_by_code(newcomer, self.shared.join_code)
        self.assertEqual(
            Notification.objects.filter(user=self.friend).count(), before + 1
        )

    def test_logged_out_users_are_sent_to_log_in(self):
        self.client.logout()
        response = self.client.post(DELETE, {"password": PASSWORD})
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])
        self.assertTrue(get_user_model().objects.filter(username="me").exists())

    def test_profile_links_to_delete(self):
        self.assertContains(self.client.get(reverse("accounts:profile")), DELETE)

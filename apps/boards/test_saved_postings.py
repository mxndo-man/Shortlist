"""Saving postings to a board, the board page, and comments (steps 4-5)."""

import json
from datetime import timedelta

from django.contrib.messages import get_messages
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import CustomUser
from apps.postings.models import BoardPosting, Comment, Posting

from .services import create_user_board, join_by_code

SAVE = reverse("boards:save_posting")
REMOVE = reverse("boards:remove_posting")
COMMENT = reverse("boards:comment")


def user(name):
    return CustomUser.objects.create_user(
        username=name, email=f"{name}@example.com", password="pass12345"
    )


def posting(title="Software Intern"):
    return Posting.objects.create(
        title=title, organization="Example Corp", source_text=f"Text for {title}"
    )


class BoardTestCase(TestCase):
    def setUp(self):
        self.owner = user("owner")
        self.member = user("member")
        self.outsider = user("outsider")
        self.board = create_user_board(self.owner, "Summer hunt")
        join_by_code(self.member, self.board.join_code)
        self.posting = posting()

    def messages(self, response):
        return [str(m) for m in get_messages(response.wsgi_request)]

    def save(self, who, board=None, target=None, **extra):
        self.client.force_login(who)
        data = {
            "board": (board or self.board).pk,
            "posting": (target or self.posting).pk,
            "next": "/postings/",
        }
        data.update(extra)
        return self.client.post(SAVE, data)

    def remove(self, who, target=None):
        self.client.force_login(who)
        return self.client.post(
            REMOVE, {"board": self.board.pk, "posting": (target or self.posting).pk}
        )


class SaveToBoardTests(BoardTestCase):
    def test_saving_adds_it_once_and_says_so(self):
        response = self.save(self.member)
        self.assertRedirects(response, "/postings/", fetch_redirect_response=False)
        self.assertIn("Saved to Summer hunt.", self.messages(response))
        item = BoardPosting.objects.get()
        self.assertEqual(
            (item.board, item.posting, item.saved_by),
            (self.board, self.posting, self.member),
        )
        again = self.save(self.owner)
        self.assertIn("Already on Summer hunt.", self.messages(again))
        self.assertEqual(BoardPosting.objects.count(), 1)
        self.assertEqual(
            BoardPosting.objects.get().saved_by, self.member
        )  # first saver kept

    def test_saving_bumps_the_board(self):
        old = timezone.now() - timedelta(days=3)
        type(self.board).objects.filter(pk=self.board.pk).update(updated_at=old)
        self.save(self.member)
        self.board.refresh_from_db()
        self.assertGreater(self.board.updated_at, old)

    def test_not_my_board_is_404_and_saves_nothing(self):
        self.assertEqual(self.save(self.outsider).status_code, 404)
        self.assertFalse(BoardPosting.objects.exists())

    def test_bad_requests(self):
        self.client.force_login(self.member)
        self.assertEqual(
            self.client.post(SAVE, {"board": self.board.pk}).status_code, 400
        )
        self.assertEqual(
            self.client.post(
                SAVE, {"board": self.board.pk, "posting": 999}
            ).status_code,
            404,
        )
        self.assertEqual(self.client.get(SAVE).status_code, 405)

    def test_logged_out_goes_to_log_in(self):
        response = self.client.post(
            SAVE, {"board": self.board.pk, "posting": self.posting.pk}
        )
        self.assertIn(reverse("login"), response["Location"])
        self.assertFalse(BoardPosting.objects.exists())

    def test_next_on_another_site_is_ignored(self):
        response = self.save(self.member, next="https://evil.example.com/")
        self.assertRedirects(
            response, self.posting.get_absolute_url(), fetch_redirect_response=False
        )

    def test_the_save_menu_ticks_the_board_afterwards(self):
        self.save(self.member)
        page = self.client.get(self.posting.get_absolute_url())
        self.assertContains(page, "Saved to Summer hunt")
        self.assertContains(page, f'action="{REMOVE}"')


class RemoveFromBoardTests(BoardTestCase):
    def setUp(self):
        super().setUp()
        self.item = BoardPosting.objects.create(
            board=self.board, posting=self.posting, saved_by=self.member
        )
        Comment.objects.create(board_posting=self.item, author=self.owner, body="Nice")

    def test_the_saver_can_remove_it_and_its_comments_go_too(self):
        response = self.remove(self.member)
        self.assertIn("Removed from Summer hunt.", self.messages(response))
        self.assertFalse(BoardPosting.objects.exists())
        self.assertFalse(Comment.objects.exists())

    def test_the_owner_can_remove_what_a_member_saved(self):
        self.remove(self.owner)
        self.assertFalse(BoardPosting.objects.exists())

    def test_another_member_cant(self):
        other = user("other")
        join_by_code(other, self.board.join_code)
        response = self.remove(other)
        self.assertIn(
            "Only the person who saved it or the board's owner can remove it.",
            self.messages(response),
        )
        self.assertTrue(BoardPosting.objects.exists())

    def test_outsider_gets_404(self):
        self.assertEqual(self.remove(self.outsider).status_code, 404)
        self.assertTrue(BoardPosting.objects.exists())

    def test_removing_what_isnt_there(self):
        response = self.remove(self.member, target=posting("Other"))
        self.assertIn("It wasn't on Summer hunt.", self.messages(response))


class BoardPageTests(BoardTestCase):
    def setUp(self):
        super().setUp()
        now = timezone.now()
        self.older = BoardPosting.objects.create(
            board=self.board, posting=self.posting, saved_by=self.member
        )
        self.newer = BoardPosting.objects.create(
            board=self.board, posting=posting("Data Intern"), saved_by=self.owner
        )
        BoardPosting.objects.filter(pk=self.older.pk).update(
            saved_at=now - timedelta(days=1)
        )
        for body in ("First", "Second"):
            Comment.objects.create(
                board_posting=self.older, author=self.member, body=body
            )
        self.client.force_login(self.owner)

    def page(self, query=""):
        return self.client.get(self.board.get_absolute_url() + query)

    def test_saved_postings_newest_first_with_comment_counts(self):
        response = self.page()
        items = response.context["board_postings"]
        self.assertEqual(
            [i.posting.title for i in items], ["Data Intern", "Software Intern"]
        )
        self.assertEqual([i.comment_count for i in items], [0, 2])
        self.assertContains(response, "2 saved postings")
        self.assertContains(response, "Saved by you")

    def test_item_picks_the_discussion(self):
        self.assertEqual(self.page().context["selected"], self.newer)  # default: first
        response = self.page(f"?item={self.older.pk}")
        self.assertEqual(response.context["selected"], self.older)
        self.assertEqual(
            [c.body for c in response.context["comments"]], ["First", "Second"]
        )

    def test_an_item_from_another_board_is_ignored(self):
        theirs = create_user_board(self.outsider, "Private")
        item = BoardPosting.objects.create(board=theirs, posting=self.posting)
        Comment.objects.create(board_posting=item, author=self.outsider, body="Secret")
        response = self.page(f"?item={item.pk}")
        self.assertEqual(response.context["selected"], self.newer)
        self.assertNotContains(response, "Secret")

    def test_empty_board_shows_the_empty_state(self):
        BoardPosting.objects.all().delete()
        self.assertContains(self.page(), "No postings yet")

    def test_outsiders_get_404(self):
        self.client.force_login(self.outsider)
        self.assertEqual(self.page().status_code, 404)

    def test_boards_list_shows_what_each_board_holds(self):
        response = self.client.get(reverse("boards:list"))
        self.assertContains(response, "2 postings")
        self.assertContains(response, "Data Intern · Example Corp")

    def test_query_counts_dont_grow_with_postings(self):
        def count(url):
            with CaptureQueriesContext(connection) as ctx:
                self.client.get(url)
            return len(ctx)

        detail, listing = (
            count(self.board.get_absolute_url()),
            count(reverse("boards:list")),
        )
        for n in range(4):
            item = BoardPosting.objects.create(
                board=self.board, posting=posting(f"P{n}")
            )
            Comment.objects.create(board_posting=item, author=self.owner, body="hi")
        self.assertEqual(count(self.board.get_absolute_url()), detail)
        self.assertEqual(count(reverse("boards:list")), listing)


class CommentTests(BoardTestCase):
    def setUp(self):
        super().setUp()
        self.item = BoardPosting.objects.create(
            board=self.board, posting=self.posting, saved_by=self.owner
        )

    def comment(self, who, body="Worth applying?", item=None):
        self.client.force_login(who)
        return self.client.post(
            COMMENT,
            {
                "board_posting": (item or self.item).pk,
                "body": body,
                "next": "/elsewhere/",
            },
        )

    def test_a_member_comments_and_lands_on_it(self):
        response = self.comment(self.member, body="  Deadline is soon!  ")
        new = Comment.objects.get()
        self.assertEqual((new.author, new.body), (self.member, "Deadline is soon!"))
        self.assertRedirects(
            response,
            f"{self.item.get_absolute_url()}#comment-{new.pk}",
            fetch_redirect_response=False,
        )
        page = self.client.get(self.item.get_absolute_url())
        self.assertContains(page, "Deadline is soon!")
        self.assertContains(page, f'id="comment-{new.pk}"')

    def test_outsider_cant_comment_even_knowing_the_id(self):
        self.assertEqual(self.comment(self.outsider).status_code, 404)
        self.assertFalse(Comment.objects.exists())

    def test_blank_or_too_long_is_refused(self):
        response = self.comment(self.member, body="   ")
        self.assertIn("Write something first.", self.messages(response))
        response = self.comment(self.member, body="x" * 2001)
        self.assertIn("Keep it under 2,000 characters.", self.messages(response))
        self.assertFalse(Comment.objects.exists())

    def test_comments_stay_inside_their_board(self):
        # The same posting saved on two boards has two separate discussions.
        other_board = create_user_board(self.outsider, "Other")
        other_item = BoardPosting.objects.create(
            board=other_board, posting=self.posting
        )
        self.comment(self.member, body="Only for Summer hunt")
        self.client.force_login(self.outsider)
        page = self.client.get(
            other_board.get_absolute_url() + f"?item={other_item.pk}"
        )
        self.assertNotContains(page, "Only for Summer hunt")
        self.assertContains(page, "No comments yet")

    def test_a_former_members_comment_stays(self):
        self.comment(self.member, body="Still here")
        self.member.delete()
        self.client.force_login(self.owner)
        page = self.client.get(self.item.get_absolute_url())
        self.assertContains(page, "Still here")
        self.assertContains(page, "A former member")

    def test_bad_requests(self):
        self.client.force_login(self.member)
        self.assertEqual(self.client.post(COMMENT, {"body": "hi"}).status_code, 400)
        self.assertEqual(
            self.client.post(COMMENT, {"board_posting": 999, "body": "hi"}).status_code,
            404,
        )
        self.client.logout()
        response = self.client.post(
            COMMENT, {"board_posting": self.item.pk, "body": "hi"}
        )
        self.assertIn(reverse("login"), response["Location"])


class RenameBoardTests(BoardTestCase):
    def edit(self, who, **data):
        self.client.force_login(who)
        values = {"name": "Fall 2027 hunt", "description": "Data roles"}
        values.update(data)
        return self.client.post(reverse("boards:edit", args=[self.board.pk]), values)

    def test_the_owner_renames_the_board(self):
        response = self.edit(self.owner)
        self.assertRedirects(
            response, self.board.get_absolute_url(), fetch_redirect_response=False
        )
        self.board.refresh_from_db()
        self.assertEqual(
            (self.board.name, self.board.description), ("Fall 2027 hunt", "Data roles")
        )
        self.assertContains(self.client.get(self.board.get_absolute_url()), "Rename")

    def test_a_member_cant_and_doesnt_see_the_button(self):
        response = self.edit(self.member)
        self.assertIn("Only the board's owner can rename it.", self.messages(response))
        self.board.refresh_from_db()
        self.assertEqual(self.board.name, "Summer hunt")
        page = self.client.get(self.board.get_absolute_url())
        self.assertNotContains(page, "Board settings")

    def test_outsider_gets_404(self):
        self.assertEqual(self.edit(self.outsider).status_code, 404)

    def test_a_blank_name_is_refused(self):
        response = self.edit(self.owner, name="  ")
        self.assertIn("Name: This field is required.", self.messages(response))
        self.board.refresh_from_db()
        self.assertEqual(self.board.name, "Summer hunt")

    def test_get_is_not_allowed(self):
        self.client.force_login(self.owner)
        url = reverse("boards:edit", args=[self.board.pk])
        self.assertEqual(self.client.get(url).status_code, 405)


class RemoveOnTheBoardPageTests(BoardTestCase):
    def setUp(self):
        super().setUp()
        self.mine = BoardPosting.objects.create(
            board=self.board, posting=self.posting, saved_by=self.member
        )
        self.theirs = BoardPosting.objects.create(
            board=self.board, posting=posting("Owner's pick"), saved_by=self.owner
        )

    def remove_buttons(self, who):
        self.client.force_login(who)
        body = self.client.get(self.board.get_absolute_url()).content.decode()
        return body.count("from this board</span>")

    def test_the_owner_can_remove_every_saved_posting(self):
        self.assertEqual(self.remove_buttons(self.owner), 2)

    def test_a_member_only_sees_remove_on_what_they_saved(self):
        self.assertEqual(self.remove_buttons(self.member), 1)

    def test_removing_from_the_board_page_returns_to_the_board(self):
        self.client.force_login(self.owner)
        response = self.client.post(
            REMOVE,
            {
                "board": self.board.pk,
                "posting": self.posting.pk,
                "next": self.board.get_absolute_url(),
            },
        )
        self.assertRedirects(
            response, self.board.get_absolute_url(), fetch_redirect_response=False
        )
        self.assertFalse(BoardPosting.objects.filter(pk=self.mine.pk).exists())


class DeleteBoardTests(BoardTestCase):
    def delete(self, who):
        self.client.force_login(who)
        return self.client.post(reverse("boards:delete", args=[self.board.pk]))

    def test_the_owner_deletes_it_and_everything_on_it(self):
        item = BoardPosting.objects.create(
            board=self.board, posting=self.posting, saved_by=self.member
        )
        Comment.objects.create(board_posting=item, author=self.member, body="Nice")
        response = self.delete(self.owner)
        self.assertRedirects(
            response, reverse("boards:list"), fetch_redirect_response=False
        )
        self.assertIn("Deleted the board “Summer hunt”.", self.messages(response))
        self.assertFalse(type(self.board).objects.filter(pk=self.board.pk).exists())
        self.assertFalse(BoardPosting.objects.exists())
        self.assertFalse(Comment.objects.exists())
        self.assertTrue(Posting.objects.filter(pk=self.posting.pk).exists())  # shared

    def test_a_member_cant(self):
        response = self.delete(self.member)
        self.assertIn("Only the board's owner can delete it.", self.messages(response))
        self.assertTrue(type(self.board).objects.filter(pk=self.board.pk).exists())

    def test_outsider_gets_404_and_get_is_refused(self):
        self.assertEqual(self.delete(self.outsider).status_code, 404)
        self.client.force_login(self.owner)
        url = reverse("boards:delete", args=[self.board.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertTrue(type(self.board).objects.filter(pk=self.board.pk).exists())

    def test_the_owner_sees_delete_in_board_settings(self):
        self.client.force_login(self.owner)
        page = self.client.get(self.board.get_absolute_url())
        self.assertContains(page, "Delete board")


class SaveWithoutReloadTests(BoardTestCase):
    """With htmx, saving swaps in just the menu, so the page (and Show more) stays put."""

    def htmx_post(self, url, **data):
        values = {
            "board": self.board.pk,
            "posting": self.posting.pk,
            "next": "/postings/",
        }
        values.update(data)
        return self.client.post(url, values, HTTP_HX_REQUEST="true")

    def test_save_returns_the_ticked_menu_and_a_toast(self):
        self.client.force_login(self.member)
        response = self.htmx_post(SAVE)
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertTrue(body.lstrip().startswith("<div data-save-menu"))
        self.assertIn('aria-checked="true"', body)  # this board is now ticked
        self.assertNotIn("<html", body)  # just the menu, not a page
        trigger = json.loads(response["HX-Trigger"])
        self.assertEqual(trigger, {"toast": {"message": "Saved to Summer hunt."}})
        # Nothing waits in the message queue to pop up again on the next page.
        self.assertEqual(self.messages(response), [])
        self.assertTrue(BoardPosting.objects.filter(board=self.board).exists())

    def test_remove_returns_the_unticked_menu(self):
        BoardPosting.objects.create(
            board=self.board, posting=self.posting, saved_by=self.member
        )
        self.client.force_login(self.member)
        response = self.htmx_post(REMOVE)
        self.assertIn('aria-checked="false"', response.content.decode())
        self.assertEqual(
            json.loads(response["HX-Trigger"])["toast"]["message"],
            "Removed from Summer hunt.",
        )
        self.assertFalse(BoardPosting.objects.exists())

    def test_the_posting_pages_button_variant_survives_the_swap(self):
        self.client.force_login(self.member)
        response = self.htmx_post(SAVE, variant="button")
        self.assertIn("Saved to Summer hunt", response.content.decode())

    def test_refused_remove_still_answers_with_the_menu(self):
        BoardPosting.objects.create(
            board=self.board, posting=self.posting, saved_by=self.owner
        )
        other = user("other")
        join_by_code(other, self.board.join_code)
        self.client.force_login(other)
        response = self.htmx_post(REMOVE)
        self.assertIn("Only the person who saved it", response["HX-Trigger"])
        self.assertTrue(BoardPosting.objects.exists())

    def test_the_forms_post_with_htmx_and_still_work_without_it(self):
        self.client.force_login(self.member)
        page = self.client.get(self.posting.get_absolute_url()).content.decode()
        self.assertIn(f'hx-post="{SAVE}"', page)
        self.assertIn(f'action="{SAVE}"', page)  # the no-JavaScript fallback


class HtmxEdgeCaseTests(BoardTestCase):
    def test_logged_out_htmx_save_redirects_the_page_to_log_in(self):
        response = self.client.post(
            SAVE,
            {
                "board": self.board.pk,
                "posting": self.posting.pk,
                "next": "/postings/?q=x",
            },
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 204)
        self.assertEqual(
            response["HX-Redirect"], "/accounts/login/?next=%2Fpostings%2F%3Fq%3Dx"
        )
        self.assertFalse(BoardPosting.objects.exists())

    def test_the_menu_ignores_a_second_click_while_one_is_saving(self):
        self.client.force_login(self.member)
        page = self.client.get(self.posting.get_absolute_url()).content.decode()
        self.assertIn('hx-sync="closest [data-save-menu]:drop"', page)

    def test_failed_htmx_requests_show_a_toast(self):
        page = self.client.get("/postings/").content.decode()
        self.assertIn("htmx:responseError", page)


class DeleteBoardNotificationTests(BoardTestCase):
    def test_deleting_a_board_removes_notifications_that_link_to_it(self):
        from apps.notifications.models import Notification

        url = self.board.get_absolute_url()
        self.assertTrue(Notification.objects.filter(link_url=url).exists())
        other = create_user_board(self.owner, "Keep me")
        self.client.force_login(self.owner)
        self.client.post(reverse("boards:delete", args=[self.board.pk]))
        self.assertFalse(Notification.objects.filter(link_url=url).exists())
        self.assertTrue(
            Notification.objects.filter(link_url=other.get_absolute_url()).exists()
        )

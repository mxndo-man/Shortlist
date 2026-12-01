"""Saved searches (step 11): save from Discover, list, alerts on/off, delete."""

import html
import json
import re

from django.contrib.messages import get_messages
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import CustomUser
from apps.ui.templatetags.ui import discover_query

from .models import SavedSearch
from .views import clean_filters

DISCOVER = reverse("postings:discover")
LIST = reverse("notifications:saved_searches")
SAVE = reverse("notifications:save_search")
ALERTS = reverse("notifications:toggle_alerts")
DELETE = reverse("notifications:delete_saved_search")


def user(name):
    return CustomUser.objects.create_user(
        username=name, email=f"{name}@example.com", password="pass12345"
    )


def save_form(page):
    """The hidden fields of Discover's save-search form, exactly as the page renders them."""
    body = page.content.decode()
    match = re.search(r'<form id="save-search".*?</form>', body, re.DOTALL)
    assert match is not None, "Discover has no save-search form"
    form = match.group(0)
    fields = dict(re.findall(r'name="(\w+)" value="([^"]*)"', form))
    return {key: html.unescape(value) for key, value in fields.items()}


class CleanFiltersTests(TestCase):
    def test_keeps_discovers_shape(self):
        raw = json.dumps(
            {"paid": True, "clearance": ["NONE_MENTIONED"], "deadline_within_days": 30}
        )
        self.assertEqual(
            clean_filters(raw),
            {"paid": True, "clearance": ["NONE_MENTIONED"], "deadline_within_days": 30},
        )

    def test_drops_what_discover_wouldnt_read(self):
        raw = json.dumps(
            {
                "q": " data ",
                "evil": "x",
                "deadline_within_days": "soon",
                "work_mode": "REMOTE",  # a list key sent as one string: a one-item list
                "paid": False,
            }
        )
        self.assertEqual(clean_filters(raw), {"q": "data", "work_mode": ["REMOTE"]})

    def test_not_a_json_object(self):
        for raw in ("", "not json", "[1, 2]", "null"):
            with self.subTest(raw=raw):
                self.assertIsNone(clean_filters(raw))


class SaveSearchTests(TestCase):
    def setUp(self):
        self.me = user("student")
        self.client.force_login(self.me)

    def messages(self, response):
        return [str(m) for m in get_messages(response.wsgi_request)]

    def test_save_from_discover_then_discover_says_saved(self):
        # The menu's "No citizenship requirement" option.
        query = (
            "?applied=1&q=data&paid=1"
            "&citizenship=NONE_MENTIONED,WORK_AUTHORIZED,NO_SPONSORSHIP"
        )
        page = self.client.get(DISCOVER + query)
        self.assertContains(page, "Save this search")
        response = self.client.post(SAVE, save_form(page))
        self.assertRedirects(response, DISCOVER + query, fetch_redirect_response=False)
        search = SavedSearch.objects.get()
        self.assertEqual(search.user, self.me)
        self.assertEqual(
            search.filters,
            {
                "q": "data",
                "paid": True,
                "citizenship": ["NONE_MENTIONED", "WORK_AUTHORIZED", "NO_SPONSORSHIP"],
            },
        )
        self.assertEqual(search.name, "“data”, paid, no citizenship requirement")
        self.assertContains(self.client.get(DISCOVER + query), "Search saved")

    def test_the_first_visit_defaults_can_be_saved_too(self):
        page = self.client.get(DISCOVER)
        self.client.post(SAVE, save_form(page))
        self.assertTrue(self.client.get(DISCOVER).context["search_saved"])

    def test_a_saved_searchs_link_opens_the_same_discover(self):
        year = timezone.localdate().year + 1  # a term that hasn't started yet
        page = self.client.get(
            DISCOVER + f"?applied=1&work_mode=REMOTE&start_term=Summer+{year}"
        )
        self.client.post(SAVE, save_form(page))
        search = SavedSearch.objects.get()
        listing = self.client.get(LIST)
        link = f"{DISCOVER}?{discover_query(search.filters)}"
        self.assertContains(listing, html.escape(link))
        self.assertTrue(self.client.get(link).context["search_saved"])

    def test_saving_twice_keeps_one(self):
        data = {"name": "Remote", "filters": json.dumps({"work_mode": ["REMOTE"]})}
        self.client.post(SAVE, data)
        response = self.client.post(SAVE, data)
        self.assertIn("You already saved this search.", self.messages(response))
        self.assertEqual(SavedSearch.objects.count(), 1)

    def test_name_defaults_and_is_cut_to_fit(self):
        self.client.post(SAVE, {"name": "  ", "filters": "{}"})
        self.client.post(SAVE, {"name": "x" * 150, "filters": '{"paid": true}'})
        names = sorted(SavedSearch.objects.values_list("name", flat=True), key=len)
        self.assertEqual(names, ["All internships", "x" * 100])

    def test_bad_filters_are_refused(self):
        response = self.client.post(SAVE, {"name": "x", "filters": "nope"})
        self.assertIn("That search couldn't be saved.", self.messages(response))
        self.assertFalse(SavedSearch.objects.exists())

    def test_next_on_another_site_is_ignored(self):
        response = self.client.post(
            SAVE, {"name": "x", "filters": "{}", "next": "https://evil.example.com/"}
        )
        self.assertRedirects(response, LIST, fetch_redirect_response=False)

    def test_logged_out_and_get(self):
        self.assertEqual(self.client.get(SAVE).status_code, 405)
        self.client.logout()
        response = self.client.post(SAVE, {"name": "x", "filters": "{}"})
        self.assertIn(reverse("login"), response["Location"])
        self.assertFalse(SavedSearch.objects.exists())


class SavedSearchPageTests(TestCase):
    def setUp(self):
        self.me = user("student")
        self.other = user("someone")
        self.client.force_login(self.me)
        self.search = SavedSearch.objects.create(
            user=self.me, name="Remote, paid", filters={"paid": True}
        )
        self.theirs = SavedSearch.objects.create(
            user=self.other, name="Their secret search", filters={}
        )

    def test_lists_only_mine(self):
        response = self.client.get(LIST)
        self.assertContains(response, "Remote, paid")
        self.assertContains(response, "Alerts are on")
        self.assertNotContains(response, "Their secret search")

    def test_empty_state(self):
        SavedSearch.objects.filter(user=self.me).delete()
        self.assertContains(self.client.get(LIST), "No saved searches")

    def test_alerts_off_and_on(self):
        self.client.post(ALERTS, {"search": self.search.pk, "alerts_enabled": "false"})
        self.search.refresh_from_db()
        self.assertFalse(self.search.alerts_enabled)
        self.assertContains(self.client.get(LIST), "Alerts are off")
        self.client.post(ALERTS, {"search": self.search.pk, "alerts_enabled": "true"})
        self.search.refresh_from_db()
        self.assertTrue(self.search.alerts_enabled)

    def test_delete(self):
        response = self.client.post(DELETE, {"search": self.search.pk, "next": LIST})
        self.assertRedirects(response, LIST, fetch_redirect_response=False)
        self.assertFalse(SavedSearch.objects.filter(pk=self.search.pk).exists())

    def test_someone_elses_is_404_and_unchanged(self):
        r1 = self.client.post(
            ALERTS, {"search": self.theirs.pk, "alerts_enabled": "false"}
        )
        r2 = self.client.post(DELETE, {"search": self.theirs.pk})
        self.assertEqual((r1.status_code, r2.status_code), (404, 404))
        self.theirs.refresh_from_db()
        self.assertTrue(self.theirs.alerts_enabled)

    def test_missing_id_is_404(self):
        self.assertEqual(self.client.post(DELETE, {}).status_code, 404)

    def test_needs_log_in(self):
        self.client.logout()
        self.assertIn(reverse("login"), self.client.get(LIST)["Location"])

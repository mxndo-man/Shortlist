"""Discover (postings:discover) and the posting page (postings:detail)."""

import re
from datetime import timedelta
from decimal import Decimal

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import CustomUser
from apps.boards.models import Board, Membership
from apps.ingestion.models import Source
from apps.notifications.models import SavedSearch
from apps.tracker.models import Application

from .filters import DEFAULT_FILTERS, discover_filters
from .models import BoardPosting, FieldReview, Posting
from .tests import make_posting

URL = reverse("postings:discover")


def days(n):
    return timezone.localdate() + timedelta(days=n)


def default_match(**fields):
    """A paid posting with no clearance requirement."""
    values = {
        "pay_max": Decimal(30),
        "pay_period": Posting.PayPeriod.HOUR,
        "clearance": Posting.Clearance.NONE_MENTIONED,
    }
    values.update(fields)
    return make_posting(**values)


class DiscoverFiltersTests(TestCase):
    """discover_filters: defaults on a first visit, the query string otherwise."""

    def test_first_visit_has_no_filters_on(self):
        self.assertEqual(discover_filters({}), {})
        # Paging or sorting alone is still a first visit.
        self.assertEqual(discover_filters({"page": "2", "sort": "pay"}), {})

    def test_applied_with_nothing_ticked_means_no_filters(self):
        self.assertEqual(discover_filters({"applied": "1"}), {})

    def test_a_filter_key_alone_skips_the_defaults(self):
        self.assertEqual(discover_filters({"q": "data"}), {"q": "data"})


class DiscoverViewTests(TestCase):
    def get(self, query=""):
        return self.client.get(URL + query)

    def titles(self, response):
        return [p.title for p in response.context["page_obj"]]

    def test_first_visit_shows_every_open_posting(self):
        default_match(title="Paid")
        default_match(title="Unpaid", pay_max=None)
        default_match(title="Clearance", clearance=Posting.Clearance.REQUIRED)
        response = self.get()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.titles(response), ["Paid", "Unpaid", "Clearance"])
        self.assertEqual(response.context["filters"], {})
        # No chip starts ticked.
        self.assertNotContains(
            response, 'value="NONE_MENTIONED" class="sr-only" checked'
        )

    def test_applied_shows_every_open_posting_but_never_closed_or_past(self):
        make_posting(title="Open, never read")  # PENDING, every fact null
        make_posting(title="Closed", status=Posting.Status.CLOSED)
        make_posting(title="Past", deadline=days(-1))
        response = self.get("?applied=1")
        self.assertEqual(self.titles(response), ["Open, never read"])

    def test_filters_from_the_query_string(self):
        make_posting(title="Data Intern", citizenship=Posting.Citizenship.US_PERSON)
        make_posting(title="Data Analyst", citizenship=Posting.Citizenship.US_CITIZEN)
        make_posting(title="Design Intern", citizenship=Posting.Citizenship.US_PERSON)
        response = self.get("?applied=1&q=data&citizenship=NONE_MENTIONED,US_PERSON")
        self.assertEqual(self.titles(response), ["Data Intern"])
        self.assertEqual(
            response.context["filters"],
            {"q": "data", "citizenship": ["NONE_MENTIONED", "US_PERSON"]},
        )

    def test_sorts(self):
        make_posting(title="Soon", deadline=days(2), first_seen_at=timezone.now())
        make_posting(
            title="Later",
            deadline=days(20),
            pay_max=Decimal(90000),
            pay_period=Posting.PayPeriod.YEAR,
            first_seen_at=timezone.now() - timedelta(days=3),
        )
        make_posting(
            title="Rolling",
            pay_max=Decimal(50),  # 50/hr = 104,000/yr, the best pay
            pay_period=Posting.PayPeriod.HOUR,
            first_seen_at=timezone.now() - timedelta(days=1),
        )
        self.assertEqual(
            self.titles(self.get("?applied=1")), ["Soon", "Later", "Rolling"]
        )
        self.assertEqual(
            self.titles(self.get("?applied=1&sort=pay")), ["Rolling", "Later", "Soon"]
        )
        self.assertEqual(
            self.titles(self.get("?applied=1&sort=newest")),
            ["Soon", "Rolling", "Later"],
        )

    def test_unknown_sort_falls_back_to_closing(self):
        response = self.get("?applied=1&sort=drop-table")
        self.assertEqual(response.context["sort"], "closing")

    def test_six_per_page_and_a_bad_page_number_shows_the_last_page(self):
        for n in range(8):
            make_posting(title=f"P{n}", deadline=days(n + 1))
        first = self.get("?applied=1")
        self.assertEqual(len(first.context["page_obj"]), 6)
        self.assertContains(first, "Show more")
        self.assertEqual(self.titles(self.get("?applied=1&page=2")), ["P6", "P7"])
        self.assertEqual(self.titles(self.get("?applied=1&page=99")), ["P6", "P7"])
        self.assertEqual(len(self.get("?applied=1&page=abc").context["page_obj"]), 6)

    def more_nav(self, response):
        body = response.content.decode()
        match = re.search(r'<nav id="more-results".*?</nav>', body, re.DOTALL)
        assert match is not None, "no #more-results nav"
        return match.group(0)

    def test_show_more_appends_the_next_page_with_htmx(self):
        for n in range(14):
            make_posting(title=f"P{n}", deadline=days(n + 1))
        nav = self.more_nav(self.get("?applied=1&q=P"))
        # A real link (works without JavaScript) that htmx fetches and appends instead.
        self.assertIn('href="?applied=1&amp;q=P&amp;page=2"', nav)
        self.assertIn('hx-get="?applied=1&amp;q=P&amp;page=2"', nav)
        self.assertIn('hx-select="#results > *"', nav)
        self.assertIn('hx-swap="beforeend"', nav)
        self.assertIn('hx-select-oob="#more-results"', nav)
        # What htmx gets back for page 2: its cards in #results, and a nav that points at
        # page 3 with no Back link (the earlier cards are still on screen).
        page2 = self.client.get(URL + "?applied=1&q=P&page=2", HTTP_HX_REQUEST="true")
        self.assertEqual(self.titles(page2), [f"P{n}" for n in range(6, 12)])
        nav = self.more_nav(page2)
        self.assertNotIn("Back", nav)
        self.assertIn("page=3", nav)
        # The last page has no Show more, so the button disappears after it's appended.
        page3 = self.client.get(URL + "?applied=1&q=P&page=3", HTTP_HX_REQUEST="true")
        self.assertNotIn("Show more", self.more_nav(page3))

    def test_appended_cards_save_back_to_the_list_and_focus_moves(self):
        user = CustomUser.objects.create_user(
            "saver", email="saver@example.com", password="pw-12345"
        )
        board = Board.objects.create(name="Mine", created_by=user)
        Membership.objects.create(board=board, user=user, role="OWNER")
        self.client.force_login(user)
        for n in range(8):
            make_posting(title=f"P{n}")
        page2 = self.client.get(
            URL + "?applied=1&q=P&page=2", HTTP_HX_REQUEST="true"
        ).content.decode()
        # The save menus on appended cards (the #results grid, which is all htmx keeps)
        # return to the list, not to page 2 alone.
        match = re.search(
            r'<div id="results".*?<nav id="more-results"', page2, re.DOTALL
        )
        assert match is not None
        cards = match.group(0)
        self.assertIn('name="next" value="/postings/?applied=1&amp;q=P"', cards)
        self.assertNotIn("page=2", cards)
        # The page-1 render keeps its own address; the focus script and status are there.
        page1 = self.get("?applied=1&q=P").content.decode()
        self.assertIn('id="show-more"', page1)
        self.assertIn('id="results-status"', page1)
        self.assertIn("htmx:afterSettle", page1)

    def test_without_javascript_page_two_still_has_back(self):
        for n in range(8):
            make_posting(title=f"P{n}")
        self.assertIn("Back", self.more_nav(self.get("?applied=1&page=2")))

    def test_heading_counts_only_what_discover_can_show(self):
        make_posting(organization="Example Corp")
        make_posting(organization="Example Corp")
        make_posting(organization="Sample Labs")
        make_posting(organization="Gone Inc", status=Posting.Status.CLOSED)
        response = self.get("?applied=1")
        self.assertEqual(response.context["total_count"], 3)
        self.assertEqual(response.context["employer_count"], 2)
        self.assertContains(response, "3 internships from 2 employers")

    def test_start_term_suggestions_are_valid_terms_in_calendar_order(self):
        year = timezone.localdate().year
        for term in (f"Fall {year + 1}", f"summer {year + 1}", f"Spring {year + 2}",
                     f"Winter {year + 2}", "Spring", f"Summer {year - 2}", ""):  # fmt: skip
            make_posting(start_term=term)
        make_posting(start_term=f"Winter {year + 1}", status=Posting.Status.CLOSED)
        # No bare "Spring", nothing that has started, nothing from closed postings; in the
        # order they start (Winter is January, before Spring in March).
        self.assertEqual(
            self.get().context["start_terms"],
            [
                f"Summer {year + 1}",
                f"Fall {year + 1}",
                f"Winter {year + 2}",
                f"Spring {year + 2}",
            ],
        )

    def test_start_term_box_filters_and_tidies_what_was_typed(self):
        year = timezone.localdate().year + 1
        make_posting(title="Match", start_term=f"Summer {year}")
        make_posting(title="Other", start_term=f"Fall {year}")
        response = self.get(f"?applied=1&start_term=+summer++{year}+")
        self.assertEqual(self.titles(response), ["Match"])
        self.assertEqual(response.context["filters"]["start_term"], f"Summer {year}")
        self.assertEqual(response.context["start_term_error"], "")

    def test_a_refused_start_term_cant_be_saved_as_a_different_search(self):
        user = CustomUser.objects.create_user(
            "saver", email="saver@example.com", password="pw-12345"
        )
        self.client.force_login(user)
        response = self.get("?applied=1&paid=1&start_term=Sumer+2027")
        self.assertContains(response, "Fix the start term to save")
        self.assertNotContains(response, 'id="save-search"')

    def test_a_bad_start_term_is_refused_and_explained(self):
        year = timezone.localdate().year
        make_posting(title="A", start_term=f"Summer {year + 1}")
        for typed in (
            "Sumer 2027",
            "Summer",
            f"Summer {year - 1}",
            f"Summer {year + 9}",
        ):
            with self.subTest(typed=typed):
                response = self.get("?applied=1&start_term=" + typed.replace(" ", "+"))
                self.assertNotIn("start_term", response.context["filters"])
                self.assertEqual(self.titles(response), ["A"])  # not filtered by it
                self.assertContains(response, "isn&#x27;t a start term we can search")
                self.assertContains(response, "hasn&#x27;t started yet")
                self.assertContains(response, 'aria-invalid="true"')

    def test_last_synced_at_is_the_latest_sync(self):
        latest = timezone.now() - timedelta(hours=2)
        Source.objects.create(
            provider="GREENHOUSE", token="a", organization="A", last_synced_at=latest
        )
        Source.objects.create(
            provider="LEVER",
            token="b",
            organization="B",
            last_synced_at=latest - timedelta(days=1),
        )
        Source.objects.create(provider="ASHBY", token="c", organization="C")
        self.assertEqual(self.get().context["last_synced_at"], latest)

    def test_no_results_shows_the_empty_state(self):
        self.assertContains(self.get(), "No internships match")

    def test_degree_menu_offers_phd(self):
        make_posting(title="PhD only", degree_levels=["PHD"])
        make_posting(title="Undergrad", degree_levels=["BACHELOR"])
        page = self.get("?applied=1")
        self.assertContains(page, "working toward a PhD")
        self.assertEqual(
            self.titles(self.get("?applied=1&degree_levels=PHD")), ["PhD only"]
        )

    def test_no_add_a_posting_button(self):
        # Adding postings by hand was cut (Nov 29); the button hides when nothing serves it.
        self.assertNotContains(self.get(), "Add a posting")


class DiscoverLoggedInTests(TestCase):
    def setUp(self):
        self.me = CustomUser.objects.create_user(
            "student", email="student@example.com", password="pw-12345"
        )
        self.other = CustomUser.objects.create_user(
            "someone", email="someone@example.com", password="pw-12345"
        )
        self.client.force_login(self.me)

    def board_for(self, user, name):
        board = Board.objects.create(name=name, created_by=user)
        Membership.objects.create(board=board, user=user, role="OWNER")
        return board

    def test_logged_out_visitors_can_browse_and_are_asked_to_log_in_to_save(self):
        self.client.logout()
        posting = default_match()
        response = self.client.get(URL)
        self.assertEqual(response.context["my_boards"], [])
        self.assertContains(response, posting.get_absolute_url())
        self.assertContains(response, f"Log in to save {posting.title}")

    def test_my_boards_are_only_mine_and_the_save_menu_ticks_saved_ones(self):
        posting = default_match()
        mine = self.board_for(self.me, "Summer hunt")
        self.board_for(self.other, "Not mine")
        BoardPosting.objects.create(board=mine, posting=posting, saved_by=self.me)
        response = self.client.get(URL)
        self.assertEqual(
            [b.name for b in response.context["my_boards"]], ["Summer hunt"]
        )
        self.assertNotContains(response, "Not mine")
        self.assertContains(response, "Saved to Summer hunt")

    def test_search_saved_compares_with_my_saved_searches_only(self):
        SavedSearch.objects.create(user=self.other, name="x", filters=DEFAULT_FILTERS)
        self.assertFalse(self.client.get(URL).context["search_saved"])
        SavedSearch.objects.create(user=self.me, name="y", filters=DEFAULT_FILTERS)
        response = self.client.get(URL)
        self.assertTrue(response.context["search_saved"])
        self.assertContains(response, "Search saved")

    def test_query_count_does_not_grow_with_postings_or_boards(self):
        for n in range(2):
            BoardPosting.objects.create(
                board=self.board_for(self.me, f"B{n}"), posting=make_posting()
            )
        few = self._count_queries()
        for n in range(4):
            BoardPosting.objects.create(
                board=self.board_for(self.me, f"C{n}"), posting=make_posting()
            )
        self.assertEqual(self._count_queries(), few)

    def _count_queries(self):
        with CaptureQueriesContext(connection) as ctx:
            self.client.get(URL + "?applied=1")
        return len(ctx)


class PostingDetailTests(TestCase):
    def setUp(self):
        self.source = Source.objects.create(
            provider="GREENHOUSE", token="examplecorp", organization="Example Corp"
        )
        self.me = CustomUser.objects.create_user(
            "student", email="student@example.com", password="pw-12345"
        )

    def read_posting(self, **fields):
        """A posting the AI has read: pay from the board, the rest extracted."""
        values = {
            "source": self.source,
            "source_url": "https://boards.example.com/examplecorp/jobs/1",
            "extraction_status": Posting.ExtractionStatus.DONE,
            "pay_min": Decimal(25),
            "pay_max": Decimal(30),
            "pay_period": Posting.PayPeriod.HOUR,
            "citizenship": Posting.Citizenship.US_PERSON,
            "clearance": Posting.Clearance.NONE_MENTIONED,
            "work_mode": Posting.WorkMode.HYBRID,
            "degree_levels": ["BACHELOR"],
            "location": "Austin, TX",
            "field_sources": {
                "pay": "api",
                "citizenship": "model",
                "clearance": "model",
                "work_mode": "model",
                "degree_levels": "user",
                "location": "model",
                "deadline": "model",
                "start_term": "model",
            },
            "field_details": {
                # Imported teacher facts have no confidence; live ones do.
                "citizenship": {
                    "confidence": None,
                    "evidence": "Must be a US citizen or permanent resident.",
                },
                "clearance": {"confidence": 0.94, "evidence": None},
            },
        }
        values.update(fields)
        return make_posting(**values)

    def facts(self, response):
        return {fact["key"]: fact for fact in response.context["facts"]}

    def get(self, posting):
        return self.client.get(posting.get_absolute_url())

    def test_each_fact_says_where_it_came_from_with_its_quote(self):
        response = self.get(self.read_posting())
        self.assertEqual(response.status_code, 200)
        facts = self.facts(response)
        self.assertEqual(facts["pay"]["source"], "From Greenhouse")
        self.assertEqual(facts["pay"]["value"], "$25–30 an hour")
        # The score is uncalibrated, so it is never shown, with or without one.
        self.assertEqual(facts["citizenship"]["source"], "Extracted")
        self.assertEqual(facts["clearance"]["source"], "Extracted")
        self.assertNotContains(response, "% confident")
        self.assertEqual(facts["degree_levels"]["source"], "Checked by a student")
        self.assertContains(response, "Must be a US citizen or permanent resident.")
        self.assertContains(response, "Source: Greenhouse")

    def test_apply_links_to_the_employers_page_in_a_new_tab(self):
        response = self.get(self.read_posting())
        self.assertContains(
            response, 'href="https://boards.example.com/examplecorp/jobs/1"'
        )
        self.assertContains(response, 'rel="noopener noreferrer"')
        self.assertContains(response, "Apply on Example Corp")

    def test_closed_posting_without_a_deadline_hides_apply(self):
        response = self.get(self.read_posting(status=Posting.Status.CLOSED))
        self.assertContains(response, "This posting has closed")
        self.assertNotContains(response, "Apply on Example Corp")

    def test_pending_review_shows_the_guess_and_the_banner(self):
        posting = self.read_posting()
        FieldReview.objects.create(
            posting=posting,
            field_name="citizenship",
            proposed_value="US_CITIZEN",
            confidence=0.62,
            evidence="Applicants must be US citizens.",
        )
        response = self.get(posting)
        fact = self.facts(response)["citizenship"]
        self.assertTrue(fact["needs_check"])
        self.assertEqual(fact["value"], "US citizens only")  # the AI's guess
        self.assertEqual(fact["source"], "Extracted")
        self.assertContains(response, "1 fact needs a second look")
        self.assertContains(response, "Log in to check this fact")
        self.client.force_login(self.me)
        self.assertContains(self.get(posting), "Looks right")

    def test_reviews_without_a_tile_and_resolved_reviews_are_left_out(self):
        posting = self.read_posting()
        # deadline_type has no tile (the deadline tile covers it).
        FieldReview.objects.create(posting=posting, field_name="deadline_type")
        FieldReview.objects.create(
            posting=posting, field_name="pay", status=FieldReview.Status.ACCEPTED
        )
        response = self.get(posting)
        self.assertEqual(response.context["reviews"], [])
        self.assertNotContains(response, "need a second look")
        self.assertNotContains(response, "needs a second look")

    def test_skills_are_a_key_fact_with_chips_not_a_list_after_the_text(self):
        posting = self.read_posting(
            skills=["Python", "SQL"], source_text="Long description here."
        )
        posting.field_sources["skills"] = "model"
        posting.save()
        response = self.get(posting)
        fact = self.facts(response)["skills"]
        self.assertEqual(fact["items"], ["Python", "SQL"])
        self.assertEqual(fact["value"], "Python, SQL")
        body = response.content.decode()
        tile = body.index('id="fact-skills"')
        about = body.index('id="about-role"')
        self.assertLess(tile, about)  # in Key facts, above the description
        self.assertNotIn("You'll do well here", body)
        self.assertNotIn("Which fact wins", body)

    def test_a_flagged_skills_fact_can_be_checked(self):
        posting = self.read_posting(skills=["Excel"])
        FieldReview.objects.create(
            posting=posting, field_name="skills", proposed_value=["Excel"]
        )
        response = self.get(posting)
        self.assertTrue(self.facts(response)["skills"]["needs_check"])
        self.assertContains(response, "1 fact needs a second look")

    def test_verified_posting_says_all_facts_checked(self):
        self.assertContains(
            self.get(self.read_posting(verified=True)), "All facts checked"
        )

    def test_posting_not_read_yet_says_so_instead_of_guessing(self):
        response = self.get(make_posting(title="Hardware Intern"))
        self.assertContains(response, "Hardware Intern")
        facts = self.facts(response)
        self.assertEqual(facts["degree_levels"]["value"], "Not read yet")
        self.assertEqual(facts["degree_levels"]["source"], "Not extracted yet")

    def test_someone_elses_application_and_boards_are_not_mine(self):
        other = CustomUser.objects.create_user(
            "someone", email="someone@example.com", password="pw-12345"
        )
        posting = self.read_posting()
        Application.objects.create(user=other, posting=posting)
        board = Board.objects.create(name="Their board", created_by=other)
        Membership.objects.create(board=board, user=other, role="OWNER")
        self.client.force_login(self.me)
        response = self.get(posting)
        self.assertIsNone(response.context["application"])
        self.assertEqual(response.context["my_boards"], [])
        self.assertContains(response, "Track this application")

    def test_query_count_does_not_grow_with_reviews(self):
        posting = self.read_posting()

        def count():
            with CaptureQueriesContext(connection) as ctx:
                self.get(posting)
            return len(ctx)

        FieldReview.objects.create(posting=posting, field_name="pay")
        few = count()
        for name in ("citizenship", "clearance", "location"):
            FieldReview.objects.create(posting=posting, field_name=name)
        self.assertEqual(count(), few)

    def test_unknown_posting_is_404(self):
        self.assertEqual(
            self.client.get(reverse("postings:detail", args=[999])).status_code, 404
        )

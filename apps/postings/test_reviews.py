"""Checking a flagged fact (postings:review): "Looks right" and "Fix it"."""

from datetime import date
from decimal import Decimal

from django.contrib.messages import get_messages
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import CustomUser
from apps.ingestion.sync import apply_api_values, clear_ai_values

from .models import FieldReview, Posting
from .tasks import fields_to_extract
from .tests import make_posting

URL = reverse("postings:review")


class ReviewFieldTests(TestCase):
    def setUp(self):
        self.me = CustomUser.objects.create_user(
            "student", email="student@example.com", password="pw-12345"
        )
        self.client.force_login(self.me)
        # Read by the AI: citizenship and pay flagged, the quote kept in field_details.
        self.posting = make_posting(
            extraction_status=Posting.ExtractionStatus.DONE,
            citizenship=Posting.Citizenship.US_CITIZEN,
            pay_min=Decimal(20),
            pay_max=Decimal(25),
            pay_period=Posting.PayPeriod.HOUR,
            pay_currency="USD",
            deadline_type=Posting.DeadlineType.ROLLING,
            field_sources={
                "citizenship": "model",
                "pay": "model",
                "deadline": "model",
                "deadline_type": "model",
                "degree_levels": "model",
                "location": "model",
            },
            field_details={
                "citizenship": {"confidence": 0.6, "evidence": "US citizens only."},
                "pay": {"confidence": 0.7, "evidence": "$20-25/hr"},
            },
        )
        self.citizenship = self.flag("citizenship", "US_CITIZEN", "US citizens only.")
        self.pay = self.flag("pay", {"min": 20, "max": 25, "period": "HOUR"})

    def flag(self, field, proposed=None, evidence=""):
        return FieldReview.objects.create(
            posting=self.posting,
            field_name=field,
            proposed_value=proposed,
            evidence=evidence,
        )

    def post(self, review, status="EDITED", **data):
        values = {"review": review.pk, "status": status, "next": "/postings/"}
        values.update(data)
        return self.client.post(URL, values)

    def fresh(self):
        self.posting.refresh_from_db()
        return self.posting

    def message(self, response):
        return [str(m) for m in get_messages(response.wsgi_request)]

    # ---- Looks right ----------------------------------------------------------------

    def test_looks_right_keeps_the_value_and_makes_it_a_user_fact(self):
        response = self.post(self.citizenship, status="ACCEPTED")
        self.assertRedirects(response, "/postings/", fetch_redirect_response=False)
        self.citizenship.refresh_from_db()
        self.assertEqual(self.citizenship.status, FieldReview.Status.ACCEPTED)
        self.assertEqual(self.citizenship.resolved_by, self.me)
        self.assertIsNotNone(self.citizenship.resolved_at)
        posting = self.fresh()
        self.assertEqual(posting.citizenship, "US_CITIZEN")
        self.assertEqual(posting.field_sources["citizenship"], "user")
        # A confirmed value keeps its quote.
        self.assertEqual(
            posting.field_details["citizenship"]["evidence"], "US citizens only."
        )

    def test_verified_once_no_tiled_fact_is_waiting(self):
        self.flag("deadline_type", "ROLLING")  # no tile: doesn't hold up verified
        self.post(self.citizenship, status="ACCEPTED")
        self.assertFalse(self.fresh().verified)  # pay still waiting
        self.post(self.pay, status="ACCEPTED")
        self.assertTrue(self.fresh().verified)
        page = self.client.get(self.posting.get_absolute_url())
        self.assertContains(page, "All facts checked")
        self.assertContains(page, "Checked by a student")

    # ---- Fix it ----------------------------------------------------------------------

    def test_fix_a_choice(self):
        self.post(self.citizenship, value="NONE_MENTIONED")
        posting = self.fresh()
        self.assertEqual(posting.citizenship, "NONE_MENTIONED")
        self.assertEqual(posting.field_sources["citizenship"], "user")
        # The AI's quote backed the wrong value, so it's gone; its guess stays on the review.
        self.assertNotIn("citizenship", posting.field_details)
        self.citizenship.refresh_from_db()
        self.assertEqual(self.citizenship.status, FieldReview.Status.EDITED)
        self.assertEqual(self.citizenship.proposed_value, "US_CITIZEN")

    def test_fix_pay_keeps_the_currency(self):
        self.post(self.pay, pay_min="22.50", pay_max="30", pay_period="HOUR")
        posting = self.fresh()
        self.assertEqual(
            (
                posting.pay_min,
                posting.pay_max,
                posting.pay_period,
                posting.pay_currency,
            ),
            (Decimal("22.50"), Decimal("30.00"), "HOUR", "USD"),
        )

    def test_fix_pay_to_nothing(self):
        self.post(self.pay, pay_min="", pay_max="", pay_period="UNKNOWN")
        posting = self.fresh()
        self.assertIsNone(posting.pay_max)
        self.assertEqual(posting.field_sources["pay"], "user")

    def test_fix_degree_levels_stores_them_in_order(self):
        review = self.flag("degree_levels", ["PHD"])
        self.client.post(
            URL,
            {"review": review.pk, "status": "EDITED", "value": ["MASTER", "BACHELOR"]},
        )
        self.assertEqual(self.fresh().degree_levels, ["BACHELOR", "MASTER"])

    def test_fix_degree_levels_to_none_means_any_degree(self):
        review = self.flag("degree_levels", ["PHD"])
        self.post(review)
        self.assertEqual(self.fresh().degree_levels, [])

    def test_fix_text(self):
        review = self.flag("location", "Austin, TX")
        self.post(review, value="  Dallas, TX ")
        self.assertEqual(self.fresh().location, "Dallas, TX")

    def test_fix_skills_one_per_line(self):
        review = self.flag("skills", ["Pyhton"])
        self.post(
            review,
            value=" Python\nSQL \npython\n\n  Machine   learning \nJavaScript, Go or Python",
        )
        posting = self.fresh()
        # Trimmed, repeats (any case) and blank lines dropped, order kept; a comma inside
        # a skill doesn't split it.
        self.assertEqual(
            posting.skills,
            ["Python", "SQL", "Machine learning", "JavaScript, Go or Python"],
        )
        self.assertEqual(posting.field_sources["skills"], "user")

    def test_skills_can_be_emptied_but_not_absurd(self):
        review = self.flag("skills", ["Excel"])
        response = self.post(review, value="x" * 61)
        self.assertIn("Keep each skill under 60 characters.", self.message(response))
        response = self.post(review, value="\n".join(f"s{n}" for n in range(41)))
        self.assertIn("That's more than 40 skills.", self.message(response))
        self.post(review, value="")
        self.assertEqual(self.fresh().skills, [])

    def test_fix_deadline_also_settles_deadline_type(self):
        deadline = self.flag("deadline", None)
        deadline_type = self.flag("deadline_type", "ROLLING")
        self.post(deadline, value="2027-01-15")
        posting = self.fresh()
        self.assertEqual(posting.deadline, date(2027, 1, 15))
        self.assertEqual(posting.deadline_type, "FIXED")
        self.assertEqual(posting.field_sources["deadline_type"], "user")
        deadline_type.refresh_from_db()
        self.assertEqual(deadline_type.status, FieldReview.Status.EDITED)
        self.assertEqual(deadline_type.resolved_by, self.me)

    def test_clearing_a_deadline_keeps_rolling(self):
        self.post(self.flag("deadline", "2027-01-15"), value="")
        posting = self.fresh()
        self.assertIsNone(posting.deadline)
        self.assertEqual(posting.deadline_type, "ROLLING")

    # ---- Bad input: nothing changes -------------------------------------------------

    def assert_unchanged(self, response, message):
        self.assertIn(message, self.message(response))
        self.citizenship.refresh_from_db()
        self.pay.refresh_from_db()
        self.assertEqual(self.citizenship.status, FieldReview.Status.PENDING)
        self.assertEqual(self.pay.status, FieldReview.Status.PENDING)
        posting = self.fresh()
        self.assertEqual(posting.citizenship, "US_CITIZEN")
        self.assertEqual(posting.pay_max, Decimal(25))

    def test_a_value_that_isnt_a_choice(self):
        response = self.post(self.citizenship, value="MARTIAN")
        self.assert_unchanged(response, "Choose a citizenship from the list.")

    def test_pay_that_isnt_a_number_or_is_backwards(self):
        response = self.post(self.pay, pay_min="lots", pay_max="", pay_period="HOUR")
        self.assert_unchanged(response, "Pay must be a number.")
        response = self.post(self.pay, pay_min="40", pay_max="30", pay_period="HOUR")
        self.assert_unchanged(response, "The lowest pay is higher than the highest.")

    def test_a_bad_date(self):
        response = self.post(self.flag("deadline"), value="next Tuesday")
        self.assertIn("Enter the deadline as a date.", self.message(response))

    def test_unknown_status(self):
        response = self.post(self.citizenship, status="DELETED")
        self.assert_unchanged(response, "Unknown action.")

    def test_a_review_without_a_tile_cant_be_resolved_here(self):
        response = self.post(self.flag("deadline_type", "ROLLING"), status="ACCEPTED")
        self.assertIn("That fact can't be checked here.", self.message(response))

    def test_checking_twice_changes_nothing(self):
        self.post(self.citizenship, value="NONE_MENTIONED")
        response = self.post(self.citizenship, value="US_PERSON")
        self.assertIn("Someone already checked this fact.", self.message(response))
        self.assertEqual(self.fresh().citizenship, "NONE_MENTIONED")

    def test_missing_or_unknown_review(self):
        self.assertEqual(self.client.post(URL, {"status": "ACCEPTED"}).status_code, 400)
        self.assertEqual(
            self.client.post(URL, {"review": 9999, "status": "ACCEPTED"}).status_code,
            404,
        )

    # ---- Who and where --------------------------------------------------------------

    def test_logged_out_is_sent_to_log_in_and_nothing_changes(self):
        self.client.logout()
        response = self.post(self.citizenship, status="ACCEPTED")
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])
        self.citizenship.refresh_from_db()
        self.assertEqual(self.citizenship.status, FieldReview.Status.PENDING)

    def test_get_is_not_allowed(self):
        self.assertEqual(self.client.get(URL).status_code, 405)

    def test_next_on_another_site_is_ignored(self):
        response = self.post(
            self.citizenship, status="ACCEPTED", next="https://evil.example.com/"
        )
        self.assertRedirects(
            response,
            self.citizenship.get_absolute_url(),
            fetch_redirect_response=False,
        )

    # ---- A fix survives the next sync and extraction --------------------------------

    def test_a_fix_survives_sync_and_extraction(self):
        self.post(self.pay, pay_min="30", pay_max="30", pay_period="HOUR")
        posting = self.fresh()
        # The job board later sends its own pay: the person's fix wins.
        apply_api_values(posting, {"pay": {"min": 10, "max": 10, "period": "HOUR"}})
        self.assertEqual(posting.pay_max, Decimal(30))
        # The employer edits the text: AI values are cleared, the fix stays.
        clear_ai_values(posting)
        self.assertEqual(posting.pay_max, Decimal(30))
        self.assertIsNone(posting.citizenship)  # still the AI's, so cleared
        # The next extraction doesn't even ask for it.
        self.assertNotIn("pay", fields_to_extract(posting))
        self.assertIn("citizenship", fields_to_extract(posting))

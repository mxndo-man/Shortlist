"""Tests for run_extraction and queue_pending_extractions, with a fake extractor."""

from datetime import date
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from apps.extraction_client.client import ExtractionError, ExtractionResult, FieldValue
from apps.ingestion.models import Source

from .models import FieldReview, Posting
from .tasks import queue_pending_extractions, run_extraction

ANSWERS = {
    "title": ("Data Intern", 0.99, "Data Intern", False),
    "organization": ("Acme", 0.99, None, False),
    "location": ("Austin, TX", 0.97, "Location: Austin, Texas", False),
    "start_term": ("Summer 2027", 0.95, "Summer 2027", False),
    "deadline": ("2026-12-05", 0.94, "Apply by Dec 5, 2026.", False),
    "deadline_type": ("FIXED", 0.93, "Apply by Dec 5, 2026.", False),
    "degree_levels": (["BACHELOR"], 0.9, "Pursuing a bachelor's", False),
    "citizenship": ("US_PERSON", 0.62, "Must be a U.S. person.", True),  # flagged
    "clearance": ("NONE_MENTIONED", 0.91, None, False),
    "work_mode": ("HYBRID", 0.88, "Hybrid", False),
    "pay": (
        {"min": 25, "max": 30, "period": "HOUR", "currency": "USD"},
        0.86,
        "$25-30/hr",
        False,
    ),
    "skills": (["Python", "SQL"], 0.8, "Python and SQL", False),
}


def fake_extract(calls=None, fail=False):
    """A stand-in for the client's extract(): answers only the requested fields."""

    def extract(*, text, fields, title=None, organization=None, location=None, **kw):
        if calls is not None:
            calls.append(
                {"fields": fields, "title": title, "location": location, "text": text}
            )
        if fail:
            raise ExtractionError("Couldn't reach the extractor")
        return ExtractionResult(
            backend="student",
            model_version="student-1@16c61de",
            fields={
                name: FieldValue(
                    value=ANSWERS[name][0],
                    confidence=ANSWERS[name][1],
                    evidence=ANSWERS[name][2],
                    needs_review=ANSWERS[name][3],
                    source="model",
                )
                for name in fields
            },
        )

    return extract


def make_posting(**overrides):
    source = Source.objects.get_or_create(
        provider="LEVER", token="acme", organization="Acme"
    )[0]
    values = {
        "source": source,
        "external_id": f"job-{Posting.objects.count() + 1}",
        "source_text": "Apply by Dec 5, 2026. Must be a U.S. person.",
        "title": "Data Intern",
        "organization": "Acme",
        "source_location": "Austin, Texas",
        "field_sources": {"title": "api", "organization": "api"},
    }
    values.update(overrides)
    return Posting.objects.create(**values)


class RunExtractionTests(TestCase):
    def run_with(self, posting, **fake):
        calls = []
        with mock.patch("apps.postings.tasks.extract", fake_extract(calls, **fake)):
            outcome = run_extraction.apply(args=(posting.pk,)).get()
        posting.refresh_from_db()
        return outcome, calls

    def test_fills_ai_fields_and_marks_done(self):
        posting = make_posting()
        outcome, _ = self.run_with(posting)
        self.assertEqual(outcome, "done")
        self.assertEqual(posting.extraction_status, Posting.ExtractionStatus.DONE)
        self.assertEqual(posting.extraction_model_version, "student-1@16c61de")
        self.assertEqual(posting.citizenship, "US_PERSON")
        self.assertEqual(posting.deadline, date(2026, 12, 5))
        self.assertEqual((posting.pay_min, posting.pay_period), (25, "HOUR"))
        self.assertEqual(posting.location, "Austin, TX")
        self.assertEqual(posting.field_sources["citizenship"], "model")
        self.assertEqual(
            posting.field_details["citizenship"],
            {"confidence": 0.62, "evidence": "Must be a U.S. person."},
        )

    def test_sends_the_header_and_only_unowned_fields(self):
        posting = make_posting(
            field_sources={"title": "api", "organization": "api", "work_mode": "user"}
        )
        _, calls = self.run_with(posting)
        sent = calls[0]
        self.assertEqual(sent["title"], "Data Intern")
        self.assertEqual(sent["location"], "Austin, Texas")  # the board's raw location
        self.assertNotIn("title", sent["fields"])
        self.assertNotIn(
            "work_mode", sent["fields"]
        )  # a person's fix is never re-asked
        self.assertIn("citizenship", sent["fields"])

    def test_flagged_fields_become_reviews(self):
        posting = make_posting()
        self.run_with(posting)
        review = FieldReview.objects.get(posting=posting)
        self.assertEqual(review.field_name, "citizenship")
        self.assertEqual(review.confidence, 0.62)
        self.assertEqual(review.evidence, "Must be a U.S. person.")

    def test_running_twice_changes_nothing(self):
        posting = make_posting()
        self.run_with(posting)
        outcome, calls = self.run_with(posting)
        self.assertEqual(outcome, "skipped")
        self.assertEqual(calls, [])  # DONE postings never reach the extractor
        self.assertEqual(FieldReview.objects.count(), 1)

    def test_skips_postings_filled_by_hand(self):
        posting = make_posting(extraction_status=Posting.ExtractionStatus.MANUAL)
        outcome, calls = self.run_with(posting)
        self.assertEqual((outcome, calls), ("skipped", []))

    def test_unreachable_extractor_retries_then_fails(self):
        posting = make_posting()
        _, calls = self.run_with(posting, fail=True)
        self.assertEqual(len(calls), 3)  # the first try + 2 retries
        self.assertEqual(posting.extraction_status, Posting.ExtractionStatus.FAILED)

    def test_answers_for_old_text_are_dropped(self):
        posting = make_posting()

        def text_changes_meanwhile(**kwargs):
            Posting.objects.filter(pk=posting.pk).update(
                content_hash="sha256:" + "0" * 64
            )
            return fake_extract()(**kwargs)

        with mock.patch("apps.postings.tasks.extract", text_changes_meanwhile):
            outcome = run_extraction.apply(args=(posting.pk,)).get()
        posting.refresh_from_db()
        self.assertEqual(outcome, "stale")
        self.assertIsNone(posting.citizenship)


class QueuePendingTests(TestCase):
    @mock.patch.dict("os.environ", {"EXTRACTOR_MODE": "live"})
    def test_queues_pending_and_frees_stuck_postings(self):
        waiting = make_posting()
        stuck = make_posting(extraction_status=Posting.ExtractionStatus.EXTRACTING)
        Posting.objects.filter(pk=stuck.pk).update(updated_at="2000-01-01T00:00:00Z")
        make_posting(extraction_status=Posting.ExtractionStatus.DONE)
        with mock.patch("apps.postings.tasks.run_extraction.delay") as delay:
            self.assertEqual(queue_pending_extractions(), 2)
        self.assertEqual(
            sorted(c.args[0] for c in delay.call_args_list), [waiting.pk, stuck.pk]
        )

    @mock.patch.dict("os.environ", {"EXTRACTOR_MODE": "stub"})
    def test_does_nothing_in_stub_mode(self):
        make_posting()
        with mock.patch("apps.postings.tasks.run_extraction.delay") as delay:
            self.assertEqual(queue_pending_extractions(), 0)
        delay.assert_not_called()


class ExtractPendingCommandTests(TestCase):
    @mock.patch.dict("os.environ", {"EXTRACTOR_MODE": "stub"})
    def test_refuses_in_stub_mode(self):
        with self.assertRaises(CommandError):
            call_command("extract_pending", stdout=StringIO())

    @mock.patch.dict("os.environ", {"EXTRACTOR_MODE": "live"})
    def test_now_runs_here_and_reports(self):
        make_posting()
        out = StringIO()
        with mock.patch("apps.postings.tasks.extract", fake_extract()):
            call_command("extract_pending", "--now", stdout=out)
        self.assertIn("'done': 1", out.getvalue())
        self.assertEqual(
            Posting.objects.get().extraction_status, Posting.ExtractionStatus.DONE
        )

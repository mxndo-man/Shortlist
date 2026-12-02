"""Tests for import_extractions, on a small export file written for each test."""

import gzip
import json
import tempfile
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from apps.extraction_client.client import FetchedPosting
from apps.postings.models import FieldReview, Posting

from .importer import import_extractions
from .models import Source
from .sync import sync_source

TEXT = "Data Intern. Must be a U.S. person. $25-$30 per hour. Python and SQL."
FIELDS = {
    "title": "Data Intern",
    "organization": "Acme Robotics",
    "location": "Austin, TX",
    "start_term": "Summer 2027",
    "deadline": None,
    "deadline_type": "ROLLING",
    "degree_levels": ["BACHELOR"],
    "citizenship": "US_PERSON",
    "clearance": "NONE_MENTIONED",
    "work_mode": "HYBRID",
    "pay": {"min": 25, "max": 30, "period": "HOUR", "currency": "USD"},
    "skills": ["Python", "SQL"],
}


def line(external_id="job-1", labels=True, **overrides):
    data = {
        "provider": "lever",
        "token": "acme",
        "external_id": external_id,
        "url": f"https://jobs.lever.co/acme/{external_id}",
        "title": "Data Intern",
        "organization": "acme",
        "location_raw": "Austin, TX",
        "updated_at": None,
        "text": TEXT,
        "content_hash": Posting.hash_text(TEXT),
        "structured": {},
        "fetched_at": "2026-11-16T00:42:14+00:00",
        "source_organization": "Acme Robotics",
        "labels": {
            "model_version": "teacher-2",
            "fields": FIELDS,
            "evidence": {
                "citizenship": "Must be a U.S. person.",
                "pay": "$25-$30 per hour.",
            },
            "needs_review": ["citizenship"],
        }
        if labels
        else None,
    }
    data.update(overrides)
    return data


class ImportTests(TestCase):
    def write(self, *lines, gz=True):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        path = Path(self.tmp.name) / ("export.jsonl.gz" if gz else "export.jsonl")
        opener = gzip.open if gz else open
        with opener(path, "wt", encoding="utf-8") as file:
            for item in lines:
                file.write(json.dumps(item) + "\n")
        return path

    def test_labeled_posting_is_done_with_teacher_values(self):
        result = import_extractions(self.write(line()))

        posting = Posting.objects.get()
        self.assertEqual((result.postings_created, result.labeled), (1, 1))
        self.assertEqual(posting.extraction_status, Posting.ExtractionStatus.DONE)
        self.assertEqual(posting.extraction_model_version, "teacher-2")
        self.assertEqual(posting.citizenship, "US_PERSON")
        self.assertEqual(posting.degree_levels, ["BACHELOR"])
        self.assertEqual(
            (posting.pay_min, posting.pay_max, posting.pay_period), (25, 30, "HOUR")
        )
        self.assertEqual(posting.start_term, "Summer 2027")
        self.assertEqual(posting.first_seen_at.date().isoformat(), "2026-11-16")
        # The board's fields are "api"; everything else came from the teacher
        self.assertEqual(posting.field_sources["title"], "api")
        self.assertEqual(
            posting.field_sources["location"], "model"
        )  # the teacher's format
        self.assertEqual(posting.location, "Austin, TX")
        self.assertEqual(posting.field_sources["citizenship"], "model")
        self.assertEqual(
            posting.field_details["citizenship"],
            {"confidence": None, "evidence": "Must be a U.S. person."},
        )

    def test_flagged_fields_become_reviews_without_a_score(self):
        import_extractions(self.write(line()))
        review = FieldReview.objects.get()
        self.assertEqual(review.field_name, "citizenship")
        self.assertEqual(review.proposed_value, "US_PERSON")
        self.assertIsNone(review.confidence)
        self.assertEqual(review.evidence, "Must be a U.S. person.")

    def test_board_values_win_over_the_teacher(self):
        # Lever said ONSITE; the teacher said HYBRID. "api" beats "model".
        import_extractions(self.write(line(structured={"work_mode": "ONSITE"})))
        posting = Posting.objects.get()
        self.assertEqual(posting.work_mode, "ONSITE")
        self.assertEqual(posting.field_sources["work_mode"], "api")

    def test_no_review_for_a_field_the_board_provided(self):
        flagged = line(structured={"work_mode": "ONSITE"})
        flagged["labels"]["needs_review"] = ["work_mode"]
        import_extractions(self.write(flagged))
        self.assertFalse(FieldReview.objects.exists())

    def test_unlabeled_posting_waits_for_extraction(self):
        result = import_extractions(self.write(line(labels=False)))
        posting = Posting.objects.get()
        self.assertEqual(result.pending, 1)
        self.assertEqual(posting.extraction_status, Posting.ExtractionStatus.PENDING)
        self.assertIsNone(posting.citizenship)
        self.assertNotIn("citizenship", posting.field_sources)

    def test_running_twice_changes_nothing(self):
        path = self.write(line(), line("job-2", labels=False))
        import_extractions(path)
        result = import_extractions(path)
        self.assertEqual((result.postings_created, result.postings_skipped), (0, 2))
        self.assertEqual(Posting.objects.count(), 2)
        self.assertEqual(FieldReview.objects.count(), 1)

    def test_creates_the_source_with_its_readable_name(self):
        import_extractions(self.write(line()))
        source = Source.objects.get()
        self.assertEqual((source.provider, source.token), ("LEVER", "acme"))
        self.assertEqual(source.organization, "Acme Robotics")

    def test_renames_a_slug_source_but_not_a_renamed_one(self):
        Source.objects.create(provider="LEVER", token="acme", organization="acme")
        Source.objects.create(
            provider="LEVER", token="beta", organization="Beta (fixed)"
        )
        result = import_extractions(
            self.write(
                line(), line("b-1", token="beta", source_organization="Beta Inc")
            )
        )
        self.assertEqual(result.sources_renamed, 1)
        self.assertEqual(Source.objects.get(token="acme").organization, "Acme Robotics")
        self.assertEqual(Source.objects.get(token="beta").organization, "Beta (fixed)")

    def test_reads_plain_jsonl_too(self):
        import_extractions(self.write(line(), gz=False))
        self.assertEqual(Posting.objects.count(), 1)

    def test_next_sync_leaves_imported_postings_alone(self):
        # The whole point: labels we paid for are never sent to the AI again
        import_extractions(self.write(line()))
        source = Source.objects.get()
        board_now = FetchedPosting(
            external_id="job-1",
            title="Data Intern",
            organization="acme",
            location_raw="Austin, TX",
            url="https://jobs.lever.co/acme/job-1",
            updated_at=None,
            text=TEXT,
            content_hash=Posting.hash_text(TEXT),
            structured={},
        )
        result = sync_source(source, fetch=lambda **kw: [board_now])
        posting = Posting.objects.get()
        self.assertEqual(result.unchanged, 1)
        self.assertEqual(result.pending_ids, [])
        self.assertEqual(posting.extraction_status, Posting.ExtractionStatus.DONE)
        self.assertEqual(posting.citizenship, "US_PERSON")

    def test_command_reports_and_rejects_a_missing_file(self):
        out = StringIO()
        call_command("import_extractions", str(self.write(line())), stdout=out)
        self.assertIn("1 postings created (1 labeled", out.getvalue())
        with self.assertRaises(CommandError):
            call_command(
                "import_extractions", "/no/such/file.jsonl.gz", stdout=StringIO()
            )

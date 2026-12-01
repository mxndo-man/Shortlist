"""Tests for the posting sync, with a fake job board instead of the network."""

from datetime import date, timedelta
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from apps.extraction_client.client import ExtractionError, FetchedPosting
from apps.postings.models import FieldReview, Posting

from .models import Source
from .sync import sync_source
from .tasks import sync_postings


def fetched(
    external_id="job-1", text="We review applications on a rolling basis.", **kw
):
    data = {
        "external_id": external_id,
        "title": "Data Intern",
        "organization": "acme",
        "location_raw": "Austin, TX",
        "url": f"https://jobs.lever.co/acme/{external_id}",
        "updated_at": None,
        "text": text,
        "content_hash": Posting.hash_text(text),
        "structured": {},
    }
    data.update(kw)
    return FetchedPosting(**data)


class FakeBoard:
    """Stands in for fetch_source: returns whatever postings the test puts on it."""

    def __init__(self, *postings):
        self.postings = list(postings)
        self.calls = 0

    def __call__(self, *, provider, token):
        self.calls += 1
        return list(self.postings)


class SyncSourceTests(TestCase):
    def setUp(self):
        self.source = Source.objects.create(
            provider=Source.Provider.LEVER, token="acme", organization="Acme"
        )

    def test_first_sync_creates_pending_postings_with_board_fields(self):
        board = FakeBoard(
            fetched(
                structured={
                    "work_mode": "HYBRID",
                    "pay": {"min": 25, "max": 30, "period": "HOUR", "currency": "USD"},
                    "deadline": "2026-12-05T23:59:00Z",
                }
            )
        )
        result = sync_source(self.source, fetch=board)

        self.assertEqual((result.created, result.unchanged), (1, 0))
        posting = Posting.objects.get()
        self.assertEqual(posting.title, "Data Intern")
        self.assertEqual(posting.organization, "Acme")  # our name, not the board slug
        self.assertEqual(posting.location, "")  # left for the AI to normalize
        self.assertNotIn("location", posting.field_sources)
        self.assertEqual(posting.work_mode, "HYBRID")
        self.assertEqual((posting.pay_min, posting.pay_period), (25, "HOUR"))
        self.assertEqual(posting.deadline, date(2026, 12, 5))
        self.assertEqual(posting.deadline_type, "FIXED")
        self.assertIsNone(posting.citizenship)  # left for the AI
        self.assertEqual(posting.extraction_status, Posting.ExtractionStatus.PENDING)
        self.assertEqual(posting.field_sources["title"], "api")
        self.assertNotIn("citizenship", posting.field_sources)
        self.assertEqual(result.pending_ids, [posting.pk])
        self.source.refresh_from_db()
        self.assertIsNotNone(self.source.last_synced_at)

    def test_unknown_work_mode_is_left_for_the_ai(self):
        sync_source(
            self.source,
            fetch=FakeBoard(fetched(structured={"work_mode": "UNSPECIFIED"})),
        )
        self.assertIsNone(Posting.objects.get().work_mode)

    def test_second_sync_of_same_text_changes_nothing_but_last_seen(self):
        board = FakeBoard(fetched())
        sync_source(self.source, fetch=board)
        before = Posting.objects.get()
        later = timezone.now() + timedelta(hours=6)

        result = sync_source(self.source, fetch=board, now=later)

        after = Posting.objects.get()
        self.assertEqual((result.created, result.unchanged, result.updated), (0, 1, 0))
        self.assertEqual(result.pending_ids, [])
        self.assertEqual(after.pk, before.pk)
        self.assertEqual(after.last_seen_at, later)

    def test_already_extracted_posting_is_not_sent_back_to_the_ai(self):
        # What the import of the teacher's labels will look like
        sync_source(self.source, fetch=FakeBoard(fetched()))
        Posting.objects.update(
            citizenship="US_PERSON",
            field_sources={"title": "api", "citizenship": "model"},
            extraction_status=Posting.ExtractionStatus.DONE,
        )
        result = sync_source(self.source, fetch=FakeBoard(fetched()))
        posting = Posting.objects.get()
        self.assertEqual(result.pending_ids, [])
        self.assertEqual(posting.extraction_status, Posting.ExtractionStatus.DONE)
        self.assertEqual(posting.citizenship, "US_PERSON")

    def test_edited_text_updates_same_row_and_resets_only_ai_fields(self):
        sync_source(self.source, fetch=FakeBoard(fetched()))
        posting = Posting.objects.get()
        posting.citizenship = "US_PERSON"
        posting.skills = ["Python"]
        posting.clearance = "REQUIRED"
        posting.field_sources.update(
            {"citizenship": "model", "skills": "model", "clearance": "user"}
        )
        posting.field_details = {"citizenship": {"confidence": 0.9}}
        posting.extraction_status = Posting.ExtractionStatus.DONE
        posting.save()
        FieldReview.objects.create(
            posting=posting, field_name="skills", proposed_value=["Python"]
        )

        result = sync_source(
            self.source, fetch=FakeBoard(fetched(text="New text, new rules."))
        )

        edited = Posting.objects.get()
        self.assertEqual(edited.pk, posting.pk)  # the same row, not a new listing
        self.assertEqual(result.updated, 1)
        self.assertEqual(result.pending_ids, [posting.pk])
        self.assertEqual(edited.source_text, "New text, new rules.")
        self.assertIsNone(edited.citizenship)  # AI answer cleared
        self.assertEqual(edited.skills, [])
        self.assertEqual(edited.clearance, "REQUIRED")  # a person's fix survives
        self.assertNotIn("citizenship", edited.field_sources)
        self.assertEqual(edited.field_details, {})
        self.assertEqual(edited.extraction_status, Posting.ExtractionStatus.PENDING)
        self.assertFalse(FieldReview.objects.exists())

    def test_board_never_overwrites_a_user_fix(self):
        sync_source(self.source, fetch=FakeBoard(fetched()))
        posting = Posting.objects.get()
        posting.title = "Data Science Intern (fixed)"
        posting.field_sources["title"] = "user"
        posting.save()
        sync_source(self.source, fetch=FakeBoard(fetched()))
        self.assertEqual(Posting.objects.get().title, "Data Science Intern (fixed)")

    def test_posting_missing_from_board_is_closed_then_reopened(self):
        sync_source(self.source, fetch=FakeBoard(fetched("job-1"), fetched("job-2")))

        result = sync_source(self.source, fetch=FakeBoard(fetched("job-1")))
        self.assertEqual(result.closed, 1)
        gone = Posting.objects.get(external_id="job-2")
        self.assertEqual(gone.status, Posting.Status.CLOSED)
        self.assertIsNotNone(gone.closed_at)

        result = sync_source(
            self.source, fetch=FakeBoard(fetched("job-1"), fetched("job-2"))
        )
        self.assertEqual(result.reopened, 1)
        back = Posting.objects.get(external_id="job-2")
        self.assertEqual((back.status, back.closed_at), (Posting.Status.OPEN, None))

    def test_failed_fetch_closes_nothing_and_records_the_error(self):
        sync_source(self.source, fetch=FakeBoard(fetched()))

        def broken(**kwargs):
            raise ExtractionError("Couldn't reach the extractor")

        with self.assertRaises(ExtractionError):
            sync_source(self.source, fetch=broken)
        self.assertEqual(Posting.objects.get().status, Posting.Status.OPEN)
        self.source.refresh_from_db()
        self.assertIn("Couldn't reach", self.source.last_error)

    def test_a_board_listing_a_job_twice_creates_one_posting(self):
        sync_source(self.source, fetch=FakeBoard(fetched(), fetched()))
        self.assertEqual(Posting.objects.count(), 1)

    def test_same_job_id_at_two_employers_are_two_postings(self):
        other = Source.objects.create(
            provider=Source.Provider.ASHBY, token="beta", organization="Beta"
        )
        sync_source(self.source, fetch=FakeBoard(fetched("job-1")))
        sync_source(other, fetch=FakeBoard(fetched("job-1")))
        self.assertEqual(Posting.objects.count(), 2)


class SyncTasksTests(TestCase):
    def test_scheduled_sync_does_nothing_in_stub_mode(self):
        Source.objects.create(provider="LEVER", token="a", organization="A")
        with (
            mock.patch.dict("os.environ", {"EXTRACTOR_MODE": "stub"}),
            mock.patch("apps.ingestion.tasks.sync_source_postings.delay") as delay,
        ):
            self.assertEqual(sync_postings(), 0)
        delay.assert_not_called()

    @mock.patch.dict("os.environ", {"EXTRACTOR_MODE": "live"})
    def test_sync_postings_queues_one_job_per_enabled_source(self):
        a = Source.objects.create(provider="LEVER", token="a", organization="A")
        Source.objects.create(
            provider="LEVER", token="b", organization="B", enabled=False
        )
        c = Source.objects.create(provider="ASHBY", token="c", organization="C")
        with mock.patch("apps.ingestion.tasks.sync_source_postings.delay") as delay:
            self.assertEqual(sync_postings(), 2)
        self.assertEqual([call.args[0] for call in delay.call_args_list], [a.pk, c.pk])


class SyncPostingsCommandTests(TestCase):
    def test_runs_every_enabled_source_in_stub_mode(self):
        # EXTRACTOR_MODE defaults to stub: two fake postings per employer, no network
        Source.objects.create(provider="GREENHOUSE", token="a", organization="A")
        Source.objects.create(provider="LEVER", token="b", organization="B")
        out = StringIO()
        with mock.patch.dict("os.environ", {"EXTRACTOR_MODE": "stub"}):
            call_command("sync_postings", stdout=out, stderr=StringIO())
        self.assertEqual(Posting.objects.count(), 4)
        self.assertIn("0 employer(s) failed", out.getvalue())

    def test_one_failing_employer_does_not_stop_the_rest(self):
        Source.objects.create(provider="GREENHOUSE", token="a", organization="A")
        Source.objects.create(provider="LEVER", token="b", organization="B")
        calls = []

        def flaky_sync(source, **kwargs):
            calls.append(source.token)
            if source.token == "a":
                raise ExtractionError("board down")
            return "ok"

        err, out = StringIO(), StringIO()
        with mock.patch(
            "apps.ingestion.management.commands.sync_postings.sync_source", flaky_sync
        ):
            call_command("sync_postings", stdout=out, stderr=err)
        self.assertEqual(calls, ["a", "b"])
        self.assertIn("board down", err.getvalue())
        self.assertIn("1 employer(s) failed", out.getvalue())

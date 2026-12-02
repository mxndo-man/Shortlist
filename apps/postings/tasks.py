"""Background jobs for postings: filling in a posting's fields with the extractor (#22).

run_extraction(posting_id) reads one PENDING posting:
1. Claim it (PENDING -> EXTRACTING) inside a row lock, so two workers never extract the same
   posting. Anything not PENDING (already DONE, filled by hand, or being extracted) is skipped:
   running the job twice changes nothing the second time.
2. Ask the extractor only for the fields nobody else owns. A field the job board gave
   ("api") or a person fixed ("user") is never requested and never overwritten.
3. Call the extractor OUTSIDE any transaction: the CPU student takes ~40 s, and a database
   lock must not be held that long. The posting's title, organization and the board's raw
   location go along as the header, the same input shape the model was trained on.
4. Save the answers as "model" (or "rules"), with confidence and quote in field_details, and
   a FieldReview for every field the extractor flagged. Then DONE.
   If the posting's text changed while the extractor was working (a sync ran), the answers
   are for old text: they're dropped, and the sync has already queued a fresh job.

If the extractor can't be reached, the job retries (after 1, then 2 minutes) and then marks
the posting FAILED, which the app shows as "fill in by hand".

queue_pending_extractions (hourly, by beat) re-queues anything left PENDING (for example
the 175 imported postings without teacher labels, or postings from a sync while the extractor
was down) and frees postings stuck in EXTRACTING after a worker crash.

Both run on the "bulk" queue (config/celery.py): the student handles one posting at a time,
so a few workers at most should be calling it.
"""

import logging
import os
from datetime import timedelta

from celery import shared_task
from django.db import transaction
from django.utils import timezone

from apps.extraction_client.client import ExtractionError, extract

from .fields import EXTRACT_FIELDS, field_columns
from .models import FieldReview, Posting

logger = logging.getLogger(__name__)

STUCK_AFTER = timedelta(minutes=15)  # EXTRACTING this long means the worker died
OWNED = (Posting.SOURCE_USER, Posting.SOURCE_API)  # fields the AI never touches


def fields_to_extract(posting):
    """The fields the AI may fill: everything not owned by the job board or a person."""
    return [
        name for name in EXTRACT_FIELDS if posting.field_sources.get(name) not in OWNED
    ]


def claim(posting_id):
    """PENDING -> EXTRACTING. Returns (request kwargs, fields, content_hash) or None to skip."""
    with transaction.atomic():
        posting = Posting.objects.select_for_update().filter(pk=posting_id).first()
        if (
            posting is None
            or posting.extraction_status != Posting.ExtractionStatus.PENDING
        ):
            return None
        fields = fields_to_extract(posting)
        if not fields:  # the board and people filled everything
            posting.extraction_status = Posting.ExtractionStatus.DONE
            posting.save(update_fields=["extraction_status", "updated_at"])
            return None
        posting.extraction_status = Posting.ExtractionStatus.EXTRACTING
        posting.save(update_fields=["extraction_status", "updated_at"])
        request = {
            "text": posting.source_text,
            "title": posting.title or None,
            "organization": posting.organization or None,
            "location": posting.source_location or None,
        }
        return request, fields, posting.content_hash


def save_result(posting_id, content_hash, fields, result):
    """Store the extractor's answers. Returns "done", or "stale" if the text changed."""
    with transaction.atomic():
        posting = Posting.objects.select_for_update().get(pk=posting_id)
        if posting.content_hash != content_hash:
            return "stale"  # a sync replaced the text meanwhile and re-queued it
        # Reviews from an earlier extraction of these fields are replaced, not duplicated
        FieldReview.objects.filter(
            posting=posting, field_name__in=fields, status=FieldReview.Status.PENDING
        ).delete()
        flagged = []
        for name in fields:
            value = result.fields.get(name)
            if value is None or posting.field_sources.get(name) in OWNED:
                continue  # not answered, or a person fixed it while we waited
            for column, column_value in field_columns(name, value.value).items():
                setattr(posting, column, column_value)
            posting.field_sources[name] = value.source  # "model" or "rules"
            posting.field_details[name] = {
                "confidence": value.confidence,
                "evidence": value.evidence,
            }
            if value.needs_review:
                flagged.append(
                    FieldReview(
                        posting=posting,
                        field_name=name,
                        proposed_value=value.value,
                        confidence=value.confidence,
                        evidence=value.evidence or "",
                    )
                )
        FieldReview.objects.bulk_create(flagged)
        posting.extraction_status = Posting.ExtractionStatus.DONE
        posting.extraction_model_version = result.model_version[:50]
        if flagged:
            posting.verified = False
        posting.save()
        return "done"


def set_status(posting_id, status):
    Posting.objects.filter(pk=posting_id).update(
        extraction_status=status, updated_at=timezone.now()
    )


@shared_task(bind=True, max_retries=2, default_retry_delay=60)
def run_extraction(self, posting_id):
    """Fill in one posting's fields with the extractor. Safe to run more than once."""
    claimed = claim(posting_id)
    if claimed is None:
        return "skipped"
    request, fields, content_hash = claimed
    try:
        result = extract(fields=fields, **request)
    except ExtractionError as error:
        if self.request.retries < self.max_retries:
            set_status(
                posting_id, Posting.ExtractionStatus.PENDING
            )  # so the retry can claim it
            raise self.retry(
                exc=error, countdown=60 * (self.request.retries + 1)
            ) from error
        set_status(posting_id, Posting.ExtractionStatus.FAILED)
        logger.warning("Extraction failed for posting %s: %s", posting_id, error)
        return "failed"
    except BaseException:
        set_status(
            posting_id, Posting.ExtractionStatus.PENDING
        )  # unexpected: let a retry claim it
        raise
    return save_result(posting_id, content_hash, fields, result)


def stub_mode():
    return os.environ.get("EXTRACTOR_MODE", "stub") == "stub"


@shared_task
def queue_pending_extractions(limit=None):
    """Queue run_extraction for every PENDING posting; free stuck ones first. Returns the count.

    Does nothing in stub mode: stub answers are fake, and writing them into real postings
    would replace real data with "Example Corp".
    """
    if stub_mode():
        logger.warning("queue_pending_extractions skipped: EXTRACTOR_MODE is stub")
        return 0
    Posting.objects.filter(
        extraction_status=Posting.ExtractionStatus.EXTRACTING,
        updated_at__lt=timezone.now() - STUCK_AFTER,
    ).update(extraction_status=Posting.ExtractionStatus.PENDING)
    ids = (
        Posting.objects.filter(extraction_status=Posting.ExtractionStatus.PENDING)
        .order_by("id")
        .values_list("id", flat=True)
    )
    if limit:
        ids = ids[:limit]
    ids = list(ids)
    for posting_id in ids:
        run_extraction.delay(posting_id)
    return len(ids)

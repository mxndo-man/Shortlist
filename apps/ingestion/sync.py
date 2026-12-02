"""Keep each employer's postings in the database in step with its job board.

The extractor service answers "what does this job board list right now?". It has no
database, so it can't answer "what changed since last time?". That comparison lives here,
because only the app knows what it already stored.

sync_source(source) does one employer:

1. Fetch the board's current internships through the extractor. If the fetch fails, record
   the error and stop WITHOUT touching any postings: a network blip must never look like
   "the employer took everything down".
2. Match each fetched posting to a stored one by (source, external_id), the job board's
   permanent ID for that posting. Then:
   - new ID: create a Posting, waiting for extraction (PENDING);
   - same ID, same content_hash: unchanged, just mark it seen (no AI call);
   - same ID, new content_hash: the employer edited it. Update the SAME row (its board
     saves, comments and applications stay attached), clear the AI's answers, and send it
     back to PENDING so the AI reads the new text.
3. Close stored postings whose ID the board no longer lists.

Steps 2 and 3 run in one transaction: either all of an employer's changes are saved or none.

Who owns a field (Posting.field_sources, contracts section 3): "user" beats "api" beats
"model"/"rules". The job board's own values are saved as "api", never over a person's fix.
"""

from dataclasses import dataclass, field
from datetime import date

from django.db import transaction
from django.utils import timezone

from apps.extraction_client.client import ExtractionError, fetch_source
from apps.postings.models import FieldReview, Posting

from .models import Source


@dataclass
class SyncResult:
    """What one employer's sync did, for logs and the management command."""

    created: int = 0
    unchanged: int = 0
    updated: int = 0
    closed: int = 0
    reopened: int = 0
    # Postings waiting for the AI after this sync (new or edited)
    pending_ids: list[int] = field(default_factory=list)

    def __str__(self):
        return (
            f"{self.created} new, {self.updated} changed, {self.unchanged} unchanged, "
            f"{self.closed} closed, {self.reopened} reopened"
        )


def _parse_date(value):
    """'2026-12-05' or '2026-12-05T23:59:00Z' -> date; anything else -> None."""
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


def api_values(fetched, source):
    """The fields the job board gives us directly, as {field: value}.

    Only fields the board actually provided are included; the rest are left for the AI.
    """
    values = {
        "title": fetched.title,
        # The board's own name is often just its URL slug; ours can be tidied in the admin
        "organization": source.organization or fetched.organization,
    }
    # Not location: boards write it many ways ("New York City, New York, United States",
    # "Remote - US"). The AI turns it into one format ("New York, NY", "Remote (US)"), and the
    # board's version still reaches the AI in the posting's header.
    structured = fetched.structured or {}
    if structured.get("work_mode") in Posting.WorkMode.values:
        values["work_mode"] = structured[
            "work_mode"
        ]  # Lever's "UNSPECIFIED" is skipped
    pay = structured.get("pay")
    if pay and (pay.get("min") is not None or pay.get("max") is not None):
        period = pay.get("period")
        values["pay"] = {
            "min": pay.get("min"),
            "max": pay.get("max"),
            "period": period if period in Posting.PayPeriod.values else "UNKNOWN",
            "currency": (pay.get("currency") or "")[:3],
        }
    deadline = _parse_date(structured.get("deadline"))
    if deadline:
        values["deadline"] = deadline
        values["deadline_type"] = Posting.DeadlineType.FIXED
    return values


def set_pay(posting, pay):
    """Pay arrives as one value but is stored in four columns."""
    posting.pay_min = pay["min"]
    posting.pay_max = pay["max"]
    posting.pay_period = pay["period"]
    posting.pay_currency = pay["currency"]


def apply_api_values(posting, values):
    """Save the board's values as "api", except where a person has corrected the field."""
    for name, value in values.items():
        if posting.field_sources.get(name) == Posting.SOURCE_USER:
            continue  # a person's fix always wins
        if name == "pay":
            set_pay(posting, value)
        else:
            setattr(posting, name, value)  # same as posting.<name> = value
        posting.field_sources[name] = Posting.SOURCE_API


def clear_ai_values(posting):
    """Empty every field the AI filled, so it reads the new text from scratch."""
    ai_fields = [
        name
        for name, filled_by in posting.field_sources.items()
        if filled_by in (Posting.SOURCE_MODEL, Posting.SOURCE_RULES)
    ]
    for name in ai_fields:
        if name == "pay":
            set_pay(posting, {"min": None, "max": None, "period": None, "currency": ""})
        elif name in ("degree_levels", "skills"):
            setattr(posting, name, [])  # list fields
        elif name in ("location", "start_term"):
            setattr(posting, name, "")  # text fields that can be blank
        else:
            setattr(posting, name, None)  # deadline and the choice fields
        del posting.field_sources[name]
        posting.field_details.pop(name, None)


def _new_posting(fetched, source, now):
    posting = Posting(
        source=source,
        external_id=fetched.external_id,
        source_url=fetched.url,
        source_text=fetched.text,
        source_location=(fetched.location_raw or "")[:400],
        content_hash=fetched.content_hash,
        first_seen_at=now,
        last_seen_at=now,
    )
    apply_api_values(posting, api_values(fetched, source))
    return posting


def sync_source(source, *, fetch=fetch_source, now=None):
    """Sync one employer. Raises ExtractionError if its board couldn't be fetched.

    `fetch` is a parameter so tests can pass a fake job board.
    """
    now = now or timezone.now()

    # 1. Fetch first, outside the transaction: it's a slow network call
    try:
        fetched_list = fetch(provider=source.extractor_name, token=source.token)
    except ExtractionError as error:
        source.last_error = str(error)[:2000]
        source.save(update_fields=["last_error"])
        raise

    result = SyncResult()
    with transaction.atomic():
        # 2. Everything we already store for this employer, by the board's ID (one query)
        stored = {p.external_id: p for p in Posting.objects.filter(source=source)}
        seen = set()

        for fetched in fetched_list:
            if fetched.external_id in seen:  # a board listing the same job twice
                continue
            seen.add(fetched.external_id)
            posting = stored.get(fetched.external_id)

            if posting is None:
                posting = _new_posting(fetched, source, now)
                posting.save()
                result.created += 1
                result.pending_ids.append(posting.pk)
                continue

            if posting.status == Posting.Status.CLOSED:  # back on the board
                posting.status = Posting.Status.OPEN
                posting.closed_at = None
                result.reopened += 1
            posting.last_seen_at = now
            posting.source_url = fetched.url
            posting.source_location = (fetched.location_raw or "")[:400]
            apply_api_values(posting, api_values(fetched, source))

            if posting.content_hash == fetched.content_hash:
                result.unchanged += 1
            else:
                # The employer edited the text: same row, fresh AI answers
                posting.source_text = fetched.text
                posting.content_hash = fetched.content_hash
                clear_ai_values(posting)
                posting.extraction_status = Posting.ExtractionStatus.PENDING
                posting.extraction_model_version = ""
                posting.verified = False
                # Reviews were about the old text
                FieldReview.objects.filter(
                    posting=posting, status=FieldReview.Status.PENDING
                ).delete()
                result.updated += 1
                result.pending_ids.append(posting.pk)
            posting.save()

        # 3. Close what the board stopped listing
        for external_id, posting in stored.items():
            if external_id not in seen and posting.status == Posting.Status.OPEN:
                posting.status = Posting.Status.CLOSED
                posting.closed_at = now
                posting.save(update_fields=["status", "closed_at", "updated_at"])
                result.closed += 1

        source.last_synced_at = now
        source.last_error = ""
        source.save(update_fields=["last_synced_at", "last_error"])
    return result


def enabled_sources():
    return Source.objects.filter(enabled=True).order_by("id")

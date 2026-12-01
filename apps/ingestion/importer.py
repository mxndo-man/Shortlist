"""Load the extractor's export (postings + the teacher's labels) into the database.

The export file is the thing we keep; the database is a local copy that can be rebuilt from
it at any time. So importing is safe to run again and again:
- A posting already in the database (same source + external_id) is skipped, never changed.
- A Source is created if missing. Its name is only replaced while it is still the job
  board's URL slug (what load_sources stores), never after someone renamed it.

For each new posting:
1. The job board's own fields (title, and work mode / pay / deadline when the board
   gives them) are saved as "api", exactly like sync_postings does. Same code: api_values.
2. If the teacher labeled it, every other field gets the teacher's value as "model", with
   its evidence quote in field_details, and the posting is DONE. A FieldReview is created
   for each field the teacher's checks flagged, with confidence left empty (the teacher
   gave no score). The posting is never sent to the AI again unless its text changes.
3. If the teacher never labeled it (the test and calibration postings), it is PENDING and
   waits for run_extraction.

Order on a fresh database: load_sources -> import_extractions -> then sync_postings.
"""

import gzip
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from django.db import transaction

from apps.extraction_client.client import FetchedPosting
from apps.postings.fields import EXTRACT_FIELDS, field_columns
from apps.postings.models import FieldReview, Posting

from .models import Source
from .sync import api_values, apply_api_values


@dataclass
class ImportResult:
    postings_created: int = 0
    postings_skipped: int = 0  # already in the database
    labeled: int = 0
    pending: int = 0
    reviews: int = 0
    sources_created: int = 0
    sources_renamed: int = 0

    def __str__(self):
        return (
            f"{self.postings_created} postings created ({self.labeled} labeled, "
            f"{self.pending} waiting for extraction), {self.postings_skipped} already there; "
            f"{self.reviews} reviews; {self.sources_created} sources created, "
            f"{self.sources_renamed} renamed"
        )


def read_lines(path):
    """Each JSON line of the export. Reads .gz or plain .jsonl."""
    path = Path(path)
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as file:
        for line in file:
            if line.strip():
                yield json.loads(line)


def _datetime(value):
    try:
        return datetime.fromisoformat(value) if value else None
    except ValueError:
        return None


def apply_labels(posting, labels):
    """Fill every field the board didn't provide with the teacher's value, as "model"."""
    evidence = labels.get("evidence") or {}
    for name in EXTRACT_FIELDS:
        if name in posting.field_sources:  # the board ("api") already provided it
            continue
        for column, value in field_columns(name, labels["fields"].get(name)).items():
            setattr(posting, column, value)
        posting.field_sources[name] = Posting.SOURCE_MODEL
        posting.field_details[name] = {
            "confidence": None,
            "evidence": evidence.get(name),
        }
    posting.extraction_status = Posting.ExtractionStatus.DONE
    posting.extraction_model_version = labels.get("model_version", "")


def get_source(line, cache, result):
    """The Source for this line, created or renamed as needed (cached per run)."""
    provider = Source.Provider.from_extractor(line["provider"])
    key = (provider, line["token"])
    if key in cache:
        return cache[key]
    name = (line.get("source_organization") or line["token"])[:200]
    source, created = Source.objects.get_or_create(
        provider=provider, token=line["token"], defaults={"organization": name}
    )
    if created:
        result.sources_created += 1
    elif source.organization == source.token and name != source.token:
        # Still the slug load_sources stored, so nobody has named it yet
        source.organization = name
        source.save(update_fields=["organization"])
        result.sources_renamed += 1
    cache[key] = source
    return source


def import_extractions(path):
    """Import the export file. Returns an ImportResult. All-or-nothing."""
    result, sources = ImportResult(), {}
    with transaction.atomic():
        existing = set(
            Posting.objects.filter(source__isnull=False).values_list(
                "source__provider", "source__token", "external_id"
            )
        )
        for line in read_lines(path):
            source = get_source(line, sources, result)
            if (source.provider, source.token, line["external_id"]) in existing:
                result.postings_skipped += 1
                continue

            fetched = FetchedPosting(
                external_id=line["external_id"],
                title=line["title"],
                organization=line["organization"],
                location_raw=line.get("location_raw"),
                url=line["url"],
                updated_at=line.get("updated_at"),
                text=line["text"],
                content_hash=line["content_hash"],
                structured=line.get("structured") or {},
            )
            seen_at = _datetime(line.get("fetched_at"))
            posting = Posting(
                source=source,
                external_id=fetched.external_id,
                source_url=fetched.url,
                source_text=fetched.text,
                source_location=(fetched.location_raw or "")[:400],
                content_hash=fetched.content_hash,
                last_seen_at=seen_at,
            )
            if seen_at:
                posting.first_seen_at = seen_at
            apply_api_values(
                posting, api_values(fetched, source)
            )  # same as sync_postings

            labels = line.get("labels")
            if labels:
                apply_labels(posting, labels)
                result.labeled += 1
            else:
                result.pending += 1
            posting.save()
            result.postings_created += 1

            if labels:
                evidence = labels.get("evidence") or {}
                for name in labels.get("needs_review") or []:
                    if posting.field_sources.get(name) != Posting.SOURCE_MODEL:
                        continue  # the board's value wins; nothing to review
                    FieldReview.objects.create(
                        posting=posting,
                        field_name=name,
                        proposed_value=labels["fields"].get(name),
                        confidence=None,
                        evidence=evidence.get(name) or "",
                    )
                    result.reviews += 1
            existing.add((source.provider, source.token, fetched.external_id))
    return result

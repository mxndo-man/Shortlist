"""Background jobs for ingestion. Celery runs them on the "bulk" queue (config/celery.py).

beat (every 6 h) -> sync_postings -> one sync_source_postings job per enabled employer.
One job per employer means a broken job board only fails (and retries) its own job.
"""

import logging
import os

from celery import shared_task

from apps.extraction_client.client import ExtractionError
from apps.postings.tasks import run_extraction

from .models import Source
from .sync import enabled_sources, sync_source

logger = logging.getLogger(__name__)


@shared_task
def sync_postings():
    """Queue one sync job per enabled employer. Returns how many were queued."""
    if os.environ.get("EXTRACTOR_MODE", "stub") == "stub":
        # Stub mode returns two fake postings per employer. A scheduled sync on fake data
        # would add 2,000 fake postings and close every real one, so it does nothing.
        # (manage.py sync_postings still works in stub mode, for development.)
        logger.warning("sync_postings skipped: EXTRACTOR_MODE is stub")
        return 0
    source_ids = list(enabled_sources().values_list("id", flat=True))
    for source_id in source_ids:
        sync_source_postings.delay(source_id)
    return len(source_ids)


@shared_task(
    autoretry_for=(ExtractionError,),  # the board or the extractor was unreachable
    retry_backoff=60,  # wait 1 min, then 2, then 4
    max_retries=3,  # after that, the next 6-hour sync tries again
)
def sync_source_postings(source_id):
    """Sync one employer's postings. Retries itself if the fetch fails."""
    source = Source.objects.filter(pk=source_id, enabled=True).first()
    if source is None:  # deleted or switched off since it was queued
        return None
    result = sync_source(source)
    logger.info("Synced %s: %s", source, result)
    for posting_id in result.pending_ids:  # new or edited: the AI reads them next
        run_extraction.delay(posting_id)
    return str(result)

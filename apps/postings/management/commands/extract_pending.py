"""manage.py extract_pending: fill in PENDING postings with the extractor.

    docker compose exec app python manage.py extract_pending            # queue them all
    docker compose exec app python manage.py extract_pending --limit 5  # just 5
    uv run python manage.py extract_pending --now --limit 3             # run here, no Celery

By default each posting is queued as a run_extraction job for the bulk worker. --now runs
them one after another in this process instead (handy without Celery; slow on CPU: ~40 s each).
--retry-failed puts FAILED postings back to PENDING first.

Refuses in stub mode (EXTRACTOR_MODE=stub): stub answers are fake and would overwrite nothing
useful with "Example Corp". Pass --allow-stub to do it anyway on throwaway data.
"""

from django.core.management.base import BaseCommand, CommandError

from apps.postings.models import Posting
from apps.postings.tasks import queue_pending_extractions, run_extraction, stub_mode


class Command(BaseCommand):
    help = "Queue (or run) extraction for postings waiting in PENDING."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, help="at most this many postings")
        parser.add_argument(
            "--now", action="store_true", help="run here instead of queuing"
        )
        parser.add_argument(
            "--retry-failed", action="store_true", help="FAILED -> PENDING first"
        )
        parser.add_argument(
            "--allow-stub", action="store_true", help="run even in stub mode"
        )

    def handle(self, *args, limit, now, retry_failed, allow_stub, **options):
        if stub_mode() and not allow_stub:
            raise CommandError(
                "EXTRACTOR_MODE is stub: the answers would be fake. Use --allow-stub to force."
            )
        if retry_failed:
            count = Posting.objects.filter(
                extraction_status=Posting.ExtractionStatus.FAILED
            ).update(extraction_status=Posting.ExtractionStatus.PENDING)
            self.stdout.write(f"{count} failed postings set back to PENDING.")

        if not now:
            if stub_mode():  # the scheduled path refuses stub; queue directly instead
                ids = self._pending_ids(limit)
                for posting_id in ids:
                    run_extraction.delay(posting_id)
                queued = len(ids)
            else:
                queued = queue_pending_extractions(limit=limit)
            self.stdout.write(
                self.style.SUCCESS(f"Queued {queued} postings for the bulk worker.")
            )
            return

        counts = {}
        for posting_id in self._pending_ids(limit):
            outcome = run_extraction.apply(args=(posting_id,)).get()
            counts[outcome] = counts.get(outcome, 0) + 1
            self.stdout.write(f"posting {posting_id}: {outcome}")
        self.stdout.write(self.style.SUCCESS(f"Done: {counts or 'nothing PENDING'}"))

    @staticmethod
    def _pending_ids(limit):
        ids = (
            Posting.objects.filter(extraction_status=Posting.ExtractionStatus.PENDING)
            .order_by("id")
            .values_list("id", flat=True)
        )
        return list(ids[:limit] if limit else ids)

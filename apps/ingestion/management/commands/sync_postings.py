"""manage.py sync_postings: run the posting sync right now, without Celery or Redis.

Same code as the background job, run in this process, one employer after another. For
development and for checking a single employer:

    uv run python manage.py sync_postings                  # every enabled employer
    uv run python manage.py sync_postings --source 12      # one employer, by Source id
    uv run python manage.py sync_postings --limit 5        # the first 5, to try it out

EXTRACTOR_MODE=stub (the default in .env) returns 2 fake postings per employer without any
network. EXTRACTOR_MODE=live calls the extractor at EXTRACTOR_URL.
"""

from django.core.management.base import BaseCommand, CommandError

from apps.extraction_client.client import ExtractionError
from apps.ingestion.models import Source
from apps.ingestion.sync import enabled_sources, sync_source


class Command(BaseCommand):
    help = "Fetch each enabled employer's postings now and update the database."

    def add_arguments(self, parser):
        parser.add_argument("--source", type=int, help="only this Source id")
        parser.add_argument(
            "--limit", type=int, help="only the first N enabled employers"
        )

    def handle(self, *args, source, limit, **options):
        if source is not None:
            sources = Source.objects.filter(pk=source)
            if not sources.exists():
                raise CommandError(f"No Source with id {source}")
        else:
            sources = enabled_sources()
            if limit:
                sources = sources[:limit]

        failed = 0
        for item in sources:
            try:
                result = sync_source(item)
            except ExtractionError as error:  # one broken board doesn't stop the rest
                failed += 1
                self.stderr.write(self.style.WARNING(f"{item}: fetch failed: {error}"))
                continue
            self.stdout.write(f"{item}: {result}")
        self.stdout.write(self.style.SUCCESS(f"Done. {failed} employer(s) failed."))

"""manage.py import_extractions <file>: load the extractor's export into the database.

The export (extractions.jsonl.gz) comes from the extractor repo's pipeline/export_for_app.py.
It's shared directly, not committed. Safe to run again: postings already here are skipped.

    uv run python manage.py load_sources
    uv run python manage.py import_extractions ~/Downloads/extractions.jsonl.gz
    docker compose exec app python manage.py import_extractions /data/extractions.jsonl.gz

See apps/ingestion/importer.py for what happens to each posting.
"""

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.ingestion.importer import import_extractions


class Command(BaseCommand):
    help = "Import postings and the teacher's labels from the extractor's export file."

    def add_arguments(self, parser):
        parser.add_argument("file", type=Path, help="extractions.jsonl.gz (or .jsonl)")

    def handle(self, *args, file, **options):
        if not file.exists():
            raise CommandError(f"No export file at {file}")
        result = import_extractions(file)
        self.stdout.write(self.style.SUCCESS(str(result)))

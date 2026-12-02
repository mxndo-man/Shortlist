"""manage.py load_sources: add the starting list of employers to the database.

Reads apps/ingestion/sources.yaml (one entry per employer job board) and creates a
Source row for each one that isn't in the database yet.

Safe to run again and again (Compose runs it on every start):
- It only ADDS missing sources. It never changes a source that already exists, so an
  employer someone switched off in the admin stays off, and a name fixed later stays fixed.
- A source is "the same" when provider and token match, the same rule as the model's
  unique constraint.

Usage:
    uv run python manage.py load_sources
    uv run python manage.py load_sources --dry-run
    uv run python manage.py load_sources --file path/to/other.yaml
"""

from pathlib import Path

import yaml
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.ingestion.models import Source

DEFAULT_FILE = Path(__file__).resolve().parents[2] / "sources.yaml"


def read_entries(path):
    """The list under `sources:` in the YAML file."""
    if not path.exists():
        raise CommandError(f"No sources file at {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    entries = data.get("sources")
    if not isinstance(entries, list):
        raise CommandError(f"{path} needs a top-level 'sources:' list")
    return entries


def to_source(entry):
    """One YAML entry as an unsaved Source, or a reason it can't be one."""
    if not isinstance(entry, dict):
        return None, f"not a mapping: {entry!r}"
    token = str(entry.get("token") or "").strip()
    if not token:
        return None, f"no token: {entry!r}"
    try:
        # The YAML uses the extractor's lowercase names ("greenhouse")
        provider = Source.Provider.from_extractor(str(entry.get("provider") or ""))
    except ValueError:
        return None, f"unknown provider {entry.get('provider')!r} for {token}"
    source = Source(
        provider=provider,
        token=token,
        organization=str(entry.get("organization") or token).strip(),
        enabled=bool(entry.get("enabled", True)),
    )
    return source, None


class Command(BaseCommand):
    help = "Add the employers in sources.yaml that aren't in the database yet."

    def add_arguments(self, parser):
        parser.add_argument(
            "--file", type=Path, default=DEFAULT_FILE, help="YAML file to read"
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="report what would change, save nothing",
        )

    def handle(self, *args, file, dry_run, **options):
        entries = read_entries(file)

        # One query for every (provider, token) we already have, instead of one per entry
        existing = set(Source.objects.values_list("provider", "token"))

        to_create, seen, skipped = [], set(), []
        for entry in entries:
            source, problem = to_source(entry)
            if problem or source is None:
                skipped.append(problem or "unreadable entry")
                continue
            key = (source.provider, source.token)
            if key in existing or key in seen:  # in the database, or twice in the file
                continue
            seen.add(key)
            to_create.append(source)

        if not dry_run:
            # All-or-nothing: an error halfway through leaves the table as it was
            with transaction.atomic():
                Source.objects.bulk_create(to_create)

        for problem in skipped:
            self.stderr.write(self.style.WARNING(f"Skipped: {problem}"))
        already = len(entries) - len(to_create) - len(skipped)
        verb = "Would create" if dry_run else "Created"
        self.stdout.write(
            self.style.SUCCESS(
                f"{verb} {len(to_create)} sources; {already} already existed; "
                f"{len(skipped)} skipped."
            )
        )

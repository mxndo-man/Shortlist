import tempfile
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, transaction
from django.test import TestCase

from .models import Source


class SourceModelTests(TestCase):
    def make_source(self, **kwargs):
        values = {
            "provider": Source.Provider.GREENHOUSE,
            "token": "examplecorp",
            "organization": "Example Corp",
        }
        values.update(kwargs)
        return Source.objects.create(**values)

    def test_str_shows_organization_and_provider(self):
        source = self.make_source()
        self.assertEqual(str(source), "Example Corp (Greenhouse)")

    def test_defaults(self):
        source = self.make_source()
        self.assertTrue(source.enabled)
        self.assertIsNone(source.last_synced_at)
        self.assertEqual(source.last_error, "")

    def test_same_provider_and_token_is_rejected(self):
        self.make_source()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make_source(organization="Duplicate")

    def test_same_token_on_another_provider_is_allowed(self):
        self.make_source()
        self.make_source(provider=Source.Provider.LEVER)
        self.assertEqual(Source.objects.count(), 2)


class ProviderMappingTests(TestCase):
    def test_from_extractor_maps_lowercase_names(self):
        self.assertEqual(
            Source.Provider.from_extractor("greenhouse"), Source.Provider.GREENHOUSE
        )
        self.assertEqual(Source.Provider.from_extractor("lever"), Source.Provider.LEVER)
        self.assertEqual(Source.Provider.from_extractor("ashby"), Source.Provider.ASHBY)

    def test_from_extractor_rejects_unknown_provider(self):
        with self.assertRaises(ValueError):
            Source.Provider.from_extractor("workday")

    def test_extractor_name_is_lowercase(self):
        source = Source(provider=Source.Provider.ASHBY, token="x", organization="X")
        self.assertEqual(source.extractor_name, "ashby")


class LoadSourcesCommandTests(TestCase):
    """manage.py load_sources, run on a small YAML file written for each test."""

    YAML = """\
sources:
- provider: greenhouse
  token: examplecorp
  organization: Example Corp
  enabled: true
- provider: lever
  token: leverco
  organization: leverco
- provider: ashby
  token: ashbyco
  organization: Ashby Co
  enabled: false
"""

    def run_command(self, text, *args):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sources.yaml"
            path.write_text(text, encoding="utf-8")
            out, err = StringIO(), StringIO()
            call_command(
                "load_sources", "--file", str(path), *args, stdout=out, stderr=err
            )
            return out.getvalue(), err.getvalue()

    def test_creates_one_source_per_entry(self):
        out, _ = self.run_command(self.YAML)
        self.assertEqual(Source.objects.count(), 3)
        source = Source.objects.get(token="examplecorp")
        self.assertEqual(source.provider, Source.Provider.GREENHOUSE)
        self.assertEqual(source.organization, "Example Corp")
        self.assertFalse(Source.objects.get(token="ashbyco").enabled)
        self.assertIn("Created 3 sources", out)

    def test_running_twice_adds_nothing(self):
        self.run_command(self.YAML)
        out, _ = self.run_command(self.YAML)
        self.assertEqual(Source.objects.count(), 3)
        self.assertIn("Created 0 sources; 3 already existed", out)

    def test_never_changes_an_existing_source(self):
        # Someone switched this employer off and renamed it in the admin
        Source.objects.create(
            provider=Source.Provider.GREENHOUSE,
            token="examplecorp",
            organization="Renamed",
            enabled=False,
        )
        self.run_command(self.YAML)
        source = Source.objects.get(token="examplecorp")
        self.assertFalse(source.enabled)
        self.assertEqual(source.organization, "Renamed")

    def test_skips_bad_entries_and_duplicates(self):
        text = """\
sources:
- provider: greenhouse
  token: examplecorp
- provider: greenhouse
  token: examplecorp
- provider: workday
  token: nope
- provider: lever
"""
        out, err = self.run_command(text)
        self.assertEqual(Source.objects.count(), 1)
        self.assertIn("unknown provider 'workday'", err)
        self.assertIn("no token", err)
        self.assertIn("2 skipped", out)

    def test_missing_organization_falls_back_to_token(self):
        self.run_command("sources:\n- provider: lever\n  token: leverco\n")
        self.assertEqual(Source.objects.get().organization, "leverco")

    def test_dry_run_saves_nothing(self):
        out, _ = self.run_command(self.YAML, "--dry-run")
        self.assertEqual(Source.objects.count(), 0)
        self.assertIn("Would create 3 sources", out)

    def test_missing_file_is_an_error(self):
        with self.assertRaises(CommandError):
            call_command(
                "load_sources", "--file", "/no/such/file.yaml", stdout=StringIO()
            )

    def test_the_real_file_loads(self):
        # The sources.yaml that ships with the app parses and has no bad entries
        err = StringIO()
        out = StringIO()
        call_command("load_sources", "--dry-run", stdout=out, stderr=err)
        self.assertEqual(err.getvalue(), "")
        self.assertIn("Would create", out.getvalue())


class SourceNameTests(TestCase):
    def test_a_provider_outside_the_choices_shows_as_itself(self):
        self.assertEqual(
            str(Source(provider="GREENHOUSE", organization="X")), "X (Greenhouse)"
        )
        self.assertEqual(
            str(Source(provider="greenhouse", organization="X")), "X (greenhouse)"
        )

from typing import ClassVar

from django.conf import settings
from django.db import models


class Source(models.Model):
    """One employer we sync postings from (one board on one job-board site).

    Attributes:
        provider: which job board API (Greenhouse, Lever or Ashby).
        token: the employer's name on that job board, taken from its board URL,
            for example "examplecorp" in boards.greenhouse.io/examplecorp.
        organization: display name, for example "Example Corp".
        enabled: turn syncing off without deleting the source.
        added_by: the user who pasted the board link (empty for seeded sources).
        last_synced_at: when the last sync finished.
        last_error: the last sync error, for debugging.
    """

    class Provider(models.TextChoices):
        # Our choice values are UPPERCASE (shared convention), but the extractor
        # service sends and expects lowercase names ("greenhouse"). Use
        # from_extractor() / extractor_name to convert, so the mapping lives here.
        GREENHOUSE = "GREENHOUSE", "Greenhouse"
        LEVER = "LEVER", "Lever"
        ASHBY = "ASHBY", "Ashby"

        @classmethod
        def from_extractor(cls, name):
            """Turn the extractor's lowercase name into our choice.

            from_extractor("greenhouse") -> Provider.GREENHOUSE.
            Raises ValueError for a provider we don't know.
            """
            return cls(name.strip().upper())

    provider = models.CharField(max_length=20, choices=Provider.choices)
    token = models.CharField(max_length=100)
    organization = models.CharField(max_length=200)
    enabled = models.BooleanField(default=True)
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )
    last_synced_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)

    class Meta:
        ordering = ("organization",)
        constraints: ClassVar[list] = [
            # A sync should never create the same employer twice.
            models.UniqueConstraint(
                fields=["provider", "token"], name="one_source_per_provider_token"
            ),
        ]

    def __str__(self):
        # A value outside the choices shows as itself instead of crashing.
        labels = {str(value): label for value, label in self.Provider.choices}
        provider = labels.get(self.provider, self.provider)
        return f"{self.organization} ({provider})"

    @property
    def extractor_name(self):
        """The provider name the extractor expects, for example "greenhouse"."""
        return self.provider.lower()

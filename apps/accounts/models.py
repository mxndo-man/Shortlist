import zoneinfo
from typing import TYPE_CHECKING

from django.contrib.auth.models import AbstractUser
from django.db import models

if TYPE_CHECKING:
    from django.db.models.manager import RelatedManager

    from apps.notifications.models import NotificationPreference, SavedSearch


def get_timezone_choices():
    return [(tz, tz) for tz in sorted(zoneinfo.available_timezones())]


class CustomUser(AbstractUser):
    # Make emails unique and required
    email = models.EmailField(
        unique=True, verbose_name="Email Address"
    )  # Email for admins, eye

    Grad_Terms = (
        ("Spring 2027", "Spring 2027"),
        ("Summer 2027", "Summer 2027"),
        ("Fall 2027", "Fall 2027"),
        ("Spring 2028", "Spring 2028"),
        ("Summer 2028", "Summer 2028"),
        ("Fall 2028", "Fall 2028"),
    )

    display_name = models.CharField(max_length=100, blank=True)
    graduation_term = models.CharField(max_length=20, choices=Grad_Terms, blank=True)

    time_zone = models.CharField(
        max_length=100,
        default="America/Chicago",
        help_text="Select your local timezone.",
        # Django 5+ accepts a callable here; django-types' stubs don't know that yet.
        choices=get_timezone_choices,  # pyright: ignore[reportArgumentType]
    )
    # Applied on every request by apps/accounts/middleware.py (UserTimeZoneMiddleware).

    # Reverse relations Django adds at runtime; the annotations tell pyright about them.
    notification_preference: NotificationPreference
    saved_searches: RelatedManager[SavedSearch]

    USERNAME_FIELD = "username"
    REQUIRED_FIELDS = ["email"]  # noqa: RUF012
    # me:1 , ruff:0

    def __str__(self):
        return self.username

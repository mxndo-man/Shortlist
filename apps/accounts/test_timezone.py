"""The profile's time zone is applied to every request (UserTimeZoneMiddleware)."""

from datetime import UTC, datetime

from django.conf import settings
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import CustomUser
from apps.tracker.models import Task


def user(name, zone):
    return CustomUser.objects.create_user(
        username=name, email=f"{name}@example.com", password="pass12345", time_zone=zone
    )


class UserTimeZoneTests(TestCase):
    def test_a_typed_time_is_read_and_shown_in_my_zone(self):
        self.client.force_login(user("tokyo", "Asia/Tokyo"))
        self.client.post(
            reverse("tracker:add_task"), {"title": "Call", "due_at": "2026-12-04T09:00"}
        )
        task = Task.objects.get()
        # 09:00 in Tokyo is 00:00 UTC (Tokyo is UTC+9, no daylight saving).
        self.assertEqual(task.due_at, datetime(2026, 12, 4, 0, 0, tzinfo=UTC))
        page = self.client.get(task.get_absolute_url())
        self.assertContains(page, 'value="2026-12-04T09:00"')

    def test_the_same_moment_shows_differently_for_someone_in_chicago(self):
        tokyo = user("tokyo", "Asia/Tokyo")
        Task.objects.create(
            user=tokyo, title="Call", due_at=datetime(2026, 12, 4, 0, 0, tzinfo=UTC)
        )
        chicago = user("chicago", "America/Chicago")
        task = Task.objects.create(
            user=chicago, title="Call", due_at=datetime(2026, 12, 4, 0, 0, tzinfo=UTC)
        )
        self.client.force_login(chicago)
        # 00:00 UTC on Dec 4 is 18:00 on Dec 3 in Chicago (UTC-6 in December).
        page = self.client.get(task.get_absolute_url())
        self.assertContains(page, 'value="2026-12-03T18:00"')

    def test_logged_out_and_unknown_zones_use_the_site_default(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        odd = user("odd", "America/Chicago")
        CustomUser.objects.filter(pk=odd.pk).update(time_zone="Not/AZone")
        self.client.force_login(odd)
        self.assertEqual(self.client.get(reverse("tracker:tasks")).status_code, 200)

    def test_the_zone_does_not_leak_into_the_next_request(self):
        self.client.force_login(user("tokyo", "Asia/Tokyo"))
        self.client.get(reverse("tracker:tasks"))
        self.assertEqual(timezone.get_current_timezone_name(), settings.TIME_ZONE)

    def test_a_time_in_the_repeated_hour_can_be_saved_again(self):
        # Nov 1 2026, 1:30 AM happens twice in Chicago (clocks go back at 2:00).
        chicago = user("chicago", "America/Chicago")
        self.client.force_login(chicago)
        task = Task.objects.create(
            user=chicago, title="Call", due_at=datetime(2026, 11, 1, 6, 30, tzinfo=UTC)
        )
        response = self.client.post(
            task.get_absolute_url(),
            {"title": "Call back", "due_at": "2026-11-01T01:30"},
        )
        self.assertEqual(response.status_code, 302)  # saved, not refused
        task.refresh_from_db()
        self.assertEqual(task.title, "Call back")
        # The first 1:30 AM (still daylight time, UTC-5) is 06:30 UTC.
        self.assertEqual(task.due_at, datetime(2026, 11, 1, 6, 30, tzinfo=UTC))

import zoneinfo

from django.utils import timezone


class UserTimeZoneMiddleware:
    """Show and read times in the logged-in user's time zone (their profile setting).

    Django stores every time in UTC. timezone.activate() tells it which zone to use while
    handling this one request: templates show "Interview Thu, Dec 3 · 2:30 PM" in the
    user's zone, and a date-time typed into a form (a task's due time) is read in that
    zone too. Logged-out visitors, or a zone name Python doesn't know, get TIME_ZONE.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        zone = None
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            try:
                zone = zoneinfo.ZoneInfo(user.time_zone)
            except zoneinfo.ZoneInfoNotFoundError, ValueError, TypeError:
                zone = None
        if zone is None:
            timezone.deactivate()  # back to settings.TIME_ZONE
        else:
            timezone.activate(zone)
        try:
            return self.get_response(request)
        finally:
            # Each worker thread handles many requests; don't leak this user's zone.
            timezone.deactivate()

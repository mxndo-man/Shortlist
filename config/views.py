"""Project-level pages: the public landing page and the logged-in home page."""

from datetime import timedelta

from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.staticfiles import finders
from django.db.models import Q
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.generic import TemplateView

from apps.notifications.models import SavedSearch
from apps.postings.filters import filter_postings, sort_postings
from apps.postings.models import Comment, Posting
from apps.tracker.models import Application, Task
from apps.ui import landing_samples

# Rejected and withdrawn applications are over: their deadlines don't need a reminder.
CLOSED_APPLICATION_STATUSES = (
    Application.Status.REJECTED,
    Application.Status.WITHDRAWN,
)

# The landing page's hero art. Until this file exists, the page shows a flat stand-in.
HERO_IMAGE = "img/landing/hero-valley.webp"


def landing(request):
    """The public front page at /. Logged-in visitors go straight to their home page."""
    if request.user.is_authenticated:
        return redirect("home")
    context = landing_samples.samples()  # made-up: see apps/ui/landing_samples.py
    context["hero_image"] = HERO_IMAGE if finders.find(HERO_IMAGE) else ""
    return render(request, "pages/landing.html", context)


CLOSING_DAYS = 14  # user story 13: "deadlines in the next two weeks"


class HomeView(LoginRequiredMixin, TemplateView):
    """The home dashboard (#27, user story 13): this week at a glance.

    Everything on it is the user's own: their boards, their applications, their tasks,
    their saved search. Every card has an empty state, so a brand-new user sees what to
    do first instead of a blank page.
    """

    template_name = "pages/home.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        today = timezone.localdate()

        # Closing soon: postings I have on a board or am still applying to, with a
        # deadline in the next 14 days. filter_postings already drops closed postings
        # and past deadlines.
        mine = Q(boardposting__board__membership__user=user) | (
            Q(application__user=user)
            & ~Q(application__status__in=CLOSED_APPLICATION_STATUSES)
        )
        closing = list(
            filter_postings(Posting.objects.filter(mine), {}, today)
            .filter(deadline__lte=today + timedelta(days=CLOSING_DAYS))
            .distinct()
            .order_by("deadline", "id")
        )

        # New matches: up to 3 postings from my newest saved search with alerts on,
        # newest first, leaving out ones already in "Closing soon".
        saved_search = SavedSearch.objects.filter(
            user=user, alerts_enabled=True
        ).first()
        new_matches = []
        if saved_search:
            new_matches = list(
                sort_postings(
                    filter_postings(Posting.objects.all(), saved_search.filters, today),
                    "newest",
                ).exclude(pk__in=[p.pk for p in closing])[:3]
            )

        # Activity: the latest comments by other people on boards I'm on.
        activity = list(
            Comment.objects.filter(board_posting__board__membership__user=user)
            .exclude(author=user)
            .select_related("author", "board_posting__board", "board_posting__posting")
            .order_by("-created_at", "-id")[:3]
        )

        context.update(
            closing=closing,
            saved_search=saved_search,
            new_matches=new_matches,
            applications=list(
                Application.objects.filter(user=user).select_related("posting")
            ),
            tasks=list(
                Task.objects.filter(user=user).select_related("application__posting")
            ),
            activity=activity,
        )
        return context

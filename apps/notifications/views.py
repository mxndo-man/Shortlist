import json

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.views import (
    RedirectURLMixin,  # pyright: ignore[reportAttributeAccessIssue]
)
from django.http import Http404, HttpRequest
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views import View
from django.views.generic import ListView

from apps.postings.filters import LIST_KEYS, parse_filters

from .models import Notification, SavedSearch


class NotificationListView(LoginRequiredMixin, ListView):
    model = Notification
    template_name = "notifications/list.html"
    context_object_name = "notifications"

    def get_queryset(self):
        return Notification.objects.filter(user_id=self.request.user.pk)


class MarkAllReadView(LoginRequiredMixin, RedirectURLMixin, View):
    def post(self, request: HttpRequest):
        Notification.objects.filter(
            user_id=request.user.pk,
            read=False,
        ).update(read=True)
        return redirect(self.get_redirect_url() or reverse("notifications:list"))


class OpenNotificationView(LoginRequiredMixin, RedirectURLMixin, View):
    def post(self, request: HttpRequest):
        notification_id = request.POST.get("notification", "")
        if not notification_id.isdigit():
            raise Http404

        notification = get_object_or_404(
            Notification,
            pk=notification_id,
            user_id=request.user.pk,
        )
        notification.read = True
        notification.save(update_fields=["read"])
        return redirect(self.get_redirect_url() or reverse("notifications:list"))


# ---- Saved searches ---------------------------------------------------------------------


def clean_filters(raw):
    """A saved search's filters from the JSON Discover posts, in Discover's exact shape.

    The JSON is turned back into query-string values and read by parse_filters, the same
    function Discover uses, so unknown keys are dropped, values are checked, and a saved
    search compares equal to the Discover page it came from ("Search saved").
    Returns None if it isn't a JSON object.
    """
    try:
        data = json.loads(raw or "")
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    params = {}
    for key, value in data.items():
        if key in LIST_KEYS and isinstance(value, list):
            params[key] = ",".join(str(v) for v in value)
        elif value is True:
            params[key] = "1"
        elif isinstance(value, (str, int)) and not isinstance(value, bool):
            params[key] = str(value)
    return parse_filters(params)


def _own_search(request):
    search_id = request.POST.get("search", "")
    if not search_id.isdigit():
        raise Http404
    return get_object_or_404(SavedSearch, pk=search_id, user_id=request.user.pk)


class SavedSearchListView(LoginRequiredMixin, ListView):
    """Settings > Saved searches: my saved searches, newest first. Private to me."""

    template_name = "notifications/saved_searches.html"
    context_object_name = "saved_searches"

    def get_queryset(self):
        return SavedSearch.objects.filter(user_id=self.request.user.pk)


class SaveSearchView(LoginRequiredMixin, RedirectURLMixin, View):
    """ "Save this search" on Discover (form action save_search): name, filters, next."""

    def post(self, request: HttpRequest):
        back = self.get_redirect_url() or reverse("notifications:saved_searches")
        filters = clean_filters(request.POST.get("filters"))
        if filters is None:
            messages.error(request, "That search couldn't be saved.")
            return redirect(back)
        name = request.POST.get("name", "").strip()[:100] or "All internships"
        mine = SavedSearch.objects.filter(user_id=request.user.pk)
        # Saving the same filters twice (two tabs, a double click) keeps one.
        if any(saved == filters for saved in mine.values_list("filters", flat=True)):
            messages.info(request, "You already saved this search.")
        else:
            SavedSearch.objects.create(user=request.user, name=name, filters=filters)
            messages.success(
                request, "Search saved. New matches will be in your digest."
            )
        return redirect(back)


class ToggleAlertsView(LoginRequiredMixin, RedirectURLMixin, View):
    """The Alerts switch (form action toggle_alerts). alerts_enabled is the new value."""

    def post(self, request: HttpRequest):
        search = _own_search(request)
        search.alerts_enabled = request.POST.get("alerts_enabled") == "true"
        search.save(update_fields=["alerts_enabled"])
        return redirect(
            self.get_redirect_url() or reverse("notifications:saved_searches")
        )


class DeleteSavedSearchView(LoginRequiredMixin, RedirectURLMixin, View):
    """Delete a saved search (form action delete_saved_search)."""

    def post(self, request: HttpRequest):
        search = _own_search(request)
        search.delete()
        messages.success(request, f"Deleted “{search.name}”.")
        return redirect(
            self.get_redirect_url() or reverse("notifications:saved_searches")
        )

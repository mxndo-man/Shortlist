"""The tracker's pages: applications and tasks. Every view only ever touches the
logged-in user's own rows: each lookup filters by user=request.user, so someone else's
id is a 404, the same as an id that doesn't exist."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.postings.models import Posting
from apps.ui.redirects import next_or

from .forms import ApplicationForm, TaskForm
from .models import Application, Task


def _own_application(request, pk):
    return get_object_or_404(
        Application.objects.select_related("posting"), pk=pk, user=request.user
    )


def _posted_id(request, name):
    try:
        return int(request.POST.get(name, ""))
    except ValueError:
        return None


@login_required
def applications_view(request):
    """The Tracker board: my applications in five columns, closed ones underneath."""
    applications = (
        Application.objects.filter(user=request.user)
        .select_related("posting")
        .prefetch_related("task_set")  # each card's next task, in one query
    )
    tasks = Task.objects.filter(user=request.user).select_related(
        "application__posting"
    )
    return render(
        request,
        "tracker/applications.html",
        {"applications": applications, "tasks": tasks},
    )


@login_required
@require_POST
def track_view(request):
    """ "Track this application" on a posting page (form action track).

    One application per posting per person (a database rule): pressing it again finds
    the one you already have.
    """
    posting_id = _posted_id(request, "posting")
    if posting_id is None:
        return HttpResponseBadRequest("Missing posting.")
    posting = get_object_or_404(Posting, pk=posting_id)
    application, created = Application.objects.get_or_create(
        user=request.user, posting=posting
    )
    if created:
        messages.success(request, "Added to your tracker.")
    return redirect(next_or(request, application.get_absolute_url()))


@login_required
@require_POST
def move_application_view(request):
    """The "Move to" menu on a card, and Reopen in the Closed list."""
    application_id = _posted_id(request, "application")
    if application_id is None:
        return HttpResponseBadRequest("Missing application.")
    application = _own_application(request, application_id)
    status = request.POST.get("status")
    if status not in Application.Status.values:
        return HttpResponseBadRequest("Unknown status.")
    application.status = status
    # Moving to Applied fills in the date if you hadn't; the card then says "Applied Nov 3".
    if status == Application.Status.APPLIED and application.applied_on is None:
        application.applied_on = timezone.localdate()
    application.save()
    return redirect(next_or(request, application.get_absolute_url()))


@login_required
def application_detail_view(request, pk):
    """One application: edit its status, dates and notes; see its tasks; delete it."""
    application = _own_application(request, pk)
    if request.method == "POST":
        form = ApplicationForm(request.POST, instance=application)
        if form.is_valid():
            form.save()
            messages.success(request, "Saved.")
            return redirect(application.get_absolute_url())
    else:
        form = ApplicationForm(instance=application)
    return render(
        request,
        "tracker/application_detail.html",
        {
            "application": application,
            "form": form,
            "tasks": application.task_set.order_by("done", "due_at"),
        },
    )


@login_required
@require_POST
def delete_application_view(request, pk):
    """Remove an application from the tracker (the card's Remove, the Closed list's
    Remove, or Delete on its own page). Its notes go with it; its tasks stay, unlinked
    (Task.application is SET_NULL). The posting itself is untouched."""
    application = _own_application(request, pk)
    title = application.posting.title
    application.delete()
    messages.success(request, f"Removed {title} from your tracker.")
    return redirect(next_or(request, reverse("tracker:applications")))


# ---- Tasks ------------------------------------------------------------------------------


def _own_task(request, pk):
    return get_object_or_404(
        Task.objects.select_related("application__posting"), pk=pk, user=request.user
    )


def _first_error(form):
    """One readable message for a form that isn't re-rendered (the inline add forms)."""
    for field, errors in form.errors.items():
        label = form.fields[field].label if field in form.fields else ""
        return f"{label}: {errors[0]}" if label else str(errors[0])
    return "Check the form."


@login_required
def tasks_view(request):
    """The Tasks tab: open tasks soonest first, done ones underneath."""
    tasks = Task.objects.filter(user=request.user).select_related(
        "application__posting"
    )
    return render(request, "tracker/tasks.html", {"tasks": tasks})


@login_required
@require_POST
def add_task_view(request):
    """The add forms on the Tasks tab and on an application's page (form action add_task).

    title and due_at are required; application is optional and must be one of mine
    (TaskForm only offers those).
    """
    form = TaskForm(request.POST, user=request.user)
    back = next_or(request, reverse("tracker:tasks"))
    if not form.is_valid():
        messages.error(request, _first_error(form))
        return redirect(back)
    task = form.save(commit=False)
    task.user = request.user
    task.done = False
    task.save()
    messages.success(request, "Task added.")
    return redirect(back)


@login_required
@require_POST
def toggle_task_view(request):
    """A task's checkbox (form action toggle_task). done is the new value: 1 or 0."""
    task_id = _posted_id(request, "task")
    if task_id is None:
        return HttpResponseBadRequest("Missing task.")
    task = _own_task(request, task_id)
    task.done = request.POST.get("done") == "1"
    task.save(update_fields=["done"])
    return redirect(next_or(request, reverse("tracker:tasks")))


@login_required
def task_detail_view(request, pk):
    """Edit one task (title, due, linked application, done) or delete it."""
    task = _own_task(request, pk)
    if request.method == "POST":
        form = TaskForm(request.POST, instance=task, user=request.user)
        if form.is_valid():
            form.save()
            messages.success(request, "Saved.")
            return redirect(task.get_absolute_url())
    else:
        form = TaskForm(instance=task, user=request.user)
    return render(request, "tracker/task_detail.html", {"task": task, "form": form})


@login_required
@require_POST
def delete_task_view(request, pk):
    task = _own_task(request, pk)
    task.delete()
    messages.success(request, f"Deleted “{task.title}”.")
    return redirect("tracker:tasks")

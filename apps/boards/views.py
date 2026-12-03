# Create your views here.


import json
from functools import wraps
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count, prefetch_related_objects
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.accounts.models import CustomUser
from apps.notifications.models import Notification
from apps.postings.models import BoardPosting, Comment, Posting
from apps.postings.views import my_boards
from apps.ui.redirects import next_or

from .forms import BoardForm, JoinBoardForm
from .models import Board, Membership
from .permissions import get_board, is_owner
from .services import create_user_board, join_by_code, leave_board, remove_member


@login_required
def create_board_view(request):
    if request.method == "POST":
        form = BoardForm(request.POST)
        if form.is_valid():
            board = create_user_board(
                request.user,
                form.cleaned_data["name"],
                form.cleaned_data["description"],
            )
            return redirect("boards:detail", pk=board.pk)
    else:
        form = BoardForm()

    return render(request, "boards/create.html", {"form": form})


@login_required
def join_board_view(request):
    if request.method == "POST":
        form = JoinBoardForm(request.POST)
        if form.is_valid():
            try:
                board = join_by_code(request.user, form.cleaned_data["join_code"])
            except Board.DoesNotExist:
                form.add_error("join_code", "Invalid join code.")
            else:
                return redirect("boards:detail", pk=board.pk)
    else:
        form = JoinBoardForm()

    return render(request, "boards/join.html", {"form": form})


@login_required
@require_POST
def leave_board_view(request, board_id: int):
    board = get_board(request.user, board_id)
    try:
        leave_board(request.user, board)
    except ValueError as e:
        messages.error(request, f"An Error occured {e}")
        return redirect("boards:detail", pk=board.pk)
    messages.success(request, f"You left {board.name}.")
    return redirect("boards:list")


@login_required
@require_POST
def remove_member_view(request, board_id, user_id):
    board = get_board(request.user, board_id=board_id)
    target = get_object_or_404(CustomUser, pk=user_id)
    try:
        remove_member(request.user, target, board)
    except (ValueError, Membership.DoesNotExist) as e:
        messages.error(request, f"An Error {e}")
        return redirect("boards:detail", pk=board.pk)
    messages.success(request, f"Removed {target.username} from the board.")
    return redirect("boards:detail", pk=board.pk)


@login_required
def board_list_view(request):
    boards = (
        Board.objects.filter(membership__user=request.user)
        # The cards read each board's members and saved postings; one query each.
        .prefetch_related("membership_set__user", "boardposting_set__posting")
        .order_by("-created_at")
    )
    return render(request, "boards/list.html", {"boards": boards})


@login_required
def board_detail_view(request, pk: int):
    """One board: its saved postings, and the discussion on the selected one.

    Only members get here (get_board raises 404 for everyone else), and comments are
    only ever shown on this page, so a board's comments never reach another board.
    """
    board = get_board(request.user, pk)
    # The members dialog and avatars read board.membership_set; load it in one query.
    prefetch_related_objects([board], "membership_set__user")
    members = board.membership_set.select_related("user").order_by("joined_at")
    board_postings = list(
        board.boardposting_set.select_related("posting", "saved_by")
        .annotate(comment_count=Count("comment"))
        .order_by("-saved_at", "-id")
    )
    # ?item=<id> picks the posting under discussion; only this board's count.
    item_id = request.GET.get("item", "")
    selected = next(
        (bp for bp in board_postings if str(bp.pk) == item_id),
        board_postings[0] if board_postings else None,
    )
    comments = (
        selected.comment_set.select_related("author").order_by("created_at", "id")
        if selected
        else []
    )
    return render(
        request,
        "boards/detail.html",
        {
            "board": board,
            "members": members,
            "is_owner": is_owner(request.user, board),
            "board_postings": board_postings,
            "selected": selected,
            "comments": comments,
        },
    )


@login_required
@require_POST
def edit_board_view(request, board_id: int):
    """Rename a board or change its description (the board page's Rename dialog).

    Owners only: members get a message, and non-members a 404 (get_board).
    """
    board = get_board(request.user, board_id)
    if not is_owner(request.user, board):
        messages.error(request, "Only the board's owner can rename it.")
        return redirect(board.get_absolute_url())
    form = BoardForm(request.POST, instance=board)
    if form.is_valid():
        form.save()
        messages.success(request, "Board updated.")
    else:
        field, errors = next(iter(form.errors.items()))
        label = form.fields[field].label if field in form.fields else ""
        messages.error(request, f"{label}: {errors[0]}" if label else str(errors[0]))
    return redirect(board.get_absolute_url())


@login_required
@require_POST
def delete_board_view(request, board_id: int):
    """Delete a board (owner only). Its memberships, saved postings and their comments go
    with it (CASCADE); the postings themselves and everyone's own tracker are untouched."""
    board = get_board(request.user, board_id)
    if not is_owner(request.user, board):
        messages.error(request, "Only the board's owner can delete it.")
        return redirect(board.get_absolute_url())
    name = board.name
    # Notifications about this board ("new board", "member joined") would link to a page
    # that no longer exists, for every member. They go with it.
    Notification.objects.filter(link_url=board.get_absolute_url()).delete()
    board.delete()
    messages.success(request, f"Deleted the board “{name}”.")
    return redirect("boards:list")


def _touch(board):
    """Bump the board's "Updated ... ago" line on the boards page."""
    board.save(update_fields=["updated_at"])


def _posted_ids(request):
    """The board and posting ids the save menu posts, or None if they're missing."""
    try:
        return int(request.POST["board"]), int(request.POST["posting"])
    except KeyError, ValueError:
        return None


def _is_htmx(request):
    return request.headers.get("HX-Request") == "true"


def login_required_htmx(view):
    """login_required, but an htmx request from a logged-out page (logged out in another
    tab) gets HX-Redirect to the log-in page, so htmx loads it as a page instead of
    swapping the whole log-in page into the card."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated and _is_htmx(request):
            back = (
                request.POST.get("next") or request.headers.get("HX-Current-URL") or "/"
            )
            response = HttpResponse(status=204)
            response["HX-Redirect"] = f"{reverse('login')}?{urlencode({'next': back})}"
            return response
        return login_required(view)(request, *args, **kwargs)

    return wrapper


def _save_menu(request, posting, message):
    """The posting's save menu, re-rendered, with a toast: the htmx answer to a save or
    remove, so the page around it (e.g. Discover's "Show more" cards) stays as it is.

    The toast travels in the HX-Trigger header: htmx fires a "toast" event with this
    message, and base.html's toast area (@toast.window) shows it.
    """
    html = render_to_string(
        "postings/partials/save_menu.html",
        {
            "posting": posting,
            "my_boards": my_boards(request.user),
            "variant": request.POST.get("variant", ""),
            "return_url": request.POST.get("next", ""),
        },
        request=request,
    )
    response = HttpResponse(html)
    response["HX-Trigger"] = json.dumps({"toast": {"message": message}})
    return response


@login_required_htmx
@require_POST
def save_to_board_view(request):
    """Save a posting to one of my boards (form action save_to_board).

    Saving twice is harmless: get_or_create finds the existing BoardPosting, and the
    database's unique (board, posting) rule backs that up.
    """
    ids = _posted_ids(request)
    if ids is None:
        return HttpResponseBadRequest("Missing board or posting.")
    board = get_board(request.user, ids[0])  # 404 unless I'm a member
    posting = get_object_or_404(Posting, pk=ids[1])
    _, created = BoardPosting.objects.get_or_create(
        board=board, posting=posting, defaults={"saved_by": request.user}
    )
    if created:
        _touch(board)
        message = f"Saved to {board.name}."
    else:
        message = f"Already on {board.name}."
    if _is_htmx(request):
        return _save_menu(request, posting, message)
    messages.success(request, message)
    return redirect(next_or(request, posting.get_absolute_url()))


@login_required_htmx
@require_POST
def remove_from_board_view(request):
    """Take a posting off a board (form action remove_from_board).

    Removing it also deletes its comments (they belong to the board's link), so only
    the person who saved it or a board owner can, never another member's discussion
    by accident.
    """
    ids = _posted_ids(request)
    if ids is None:
        return HttpResponseBadRequest("Missing board or posting.")
    board = get_board(request.user, ids[0])
    posting = get_object_or_404(Posting, pk=ids[1])
    item = BoardPosting.objects.filter(board=board, posting=posting).first()
    if item is None:
        level, message = messages.INFO, f"It wasn't on {board.name}."
    elif item.saved_by_id == request.user.pk or is_owner(request.user, board):
        item.delete()
        _touch(board)
        level, message = messages.SUCCESS, f"Removed from {board.name}."
    else:
        level = messages.ERROR
        message = "Only the person who saved it or the board's owner can remove it."
    if _is_htmx(request):
        return _save_menu(request, posting, message)
    messages.add_message(request, level, message)
    return redirect(next_or(request, posting.get_absolute_url()))


COMMENT_MAX_LENGTH = 2000


@login_required
@require_POST
def comment_view(request):
    """Add a comment to a saved posting (form action comment). Board members only."""
    try:
        item_id = int(request.POST.get("board_posting", ""))
    except ValueError:
        return HttpResponseBadRequest("Missing posting.")
    item = get_object_or_404(BoardPosting.objects.select_related("board"), pk=item_id)
    get_board(
        request.user, item.board_id
    )  # 404 for non-members: don't reveal it exists
    back = next_or(request, item.get_absolute_url())
    body = request.POST.get("body", "").strip()
    if not body:
        messages.error(request, "Write something first.")
        return redirect(back)
    if len(body) > COMMENT_MAX_LENGTH:
        messages.error(request, f"Keep it under {COMMENT_MAX_LENGTH:,} characters.")
        return redirect(back)
    comment = Comment.objects.create(board_posting=item, author=request.user, body=body)
    _touch(item.board)
    # Land on the new comment in this posting's discussion.
    return redirect(f"{item.get_absolute_url()}#comment-{comment.pk}")


@login_required
@require_POST
def delete_comment_view(request, comment_id: int):
    """Delete one comment (form action delete_comment). Board owner only."""
    comment = get_object_or_404(
        Comment.objects.select_related("board_posting"), pk=comment_id
    )
    board = get_board(request.user, comment.board_posting.board_id)  # 404 non-members
    if not is_owner(request.user, board):
        raise PermissionDenied()
    comment.delete()
    messages.success(request, "Comment deleted.")
    return redirect(next_or(request, comment.board_posting.get_absolute_url()))

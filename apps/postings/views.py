from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Max
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.boards.models import Board
from apps.ingestion.models import Source
from apps.notifications.models import SavedSearch
from apps.tracker.models import Application
from apps.ui.redirects import next_or

from .filters import (
    SORTS,
    discover_filters,
    filter_postings,
    normalize_start_term,
    sort_postings,
    start_term_key,
    start_term_range,
)
from .models import FieldReview, Posting
from .reviews import FACT_KEYS, AlreadyResolved, ReviewError, resolve_review

PAGE_SIZE = 6  # the template's grid is two columns; 6 cards = 3 rows


# Start terms in calendar order, so the menu reads Spring, Summer, Fall, Winter 2027.
def my_boards(user):
    """The user's boards for the save menu, with their saved postings prefetched.

    The save menu ticks the boards that already hold a posting by reading
    board.boardposting_set, so one prefetch query covers every card on the page.
    """
    if not user.is_authenticated:
        return []
    return list(
        Board.objects.filter(membership__user=user)
        .prefetch_related("boardposting_set")
        .order_by("name")
    )


def _without_page(request):
    """This page's URL without ?page=, e.g. "/postings/?applied=1&q=data"."""
    params = request.GET.copy()
    params.pop("page", None)
    query = params.urlencode()
    return f"{request.path}?{query}" if query else request.path


def discover(request):
    """The Discover feed: every open posting, filtered, sorted, 6 to a page.

    Public: logged-out visitors can browse; saving needs an account.
    """
    appending = request.headers.get("HX-Request") == "true"
    filters = discover_filters(request.GET)
    # A start term Discover can't use is left out of the filters; say why, keep the text.
    raw_term = request.GET.get("start_term", "").strip()
    start_term_error = ""
    if raw_term and "start_term" not in filters:
        first, last = start_term_range()
        start_term_error = (
            f"“{raw_term[:40]}” isn't a start term we can search. Use a season and year "
            f"that hasn't started yet, from {first} to {last} (like “{first}”)."
        )
    sort = request.GET.get("sort", "closing")
    if sort not in SORTS:
        sort = "closing"

    # What Discover can show at all: not closed and the deadline hasn't passed.
    showable = filter_postings(Posting.objects.all(), {})
    results = sort_postings(filter_postings(Posting.objects.all(), filters), sort)
    page_obj = Paginator(results, PAGE_SIZE).get_page(request.GET.get("page"))

    terms = showable.exclude(start_term="").values_list("start_term", flat=True)
    search_saved = request.user.is_authenticated and any(
        saved == filters
        for saved in SavedSearch.objects.filter(user=request.user).values_list(
            "filters", flat=True
        )
    )
    context = {
        "page_obj": page_obj,
        "filters": filters,
        "sort": sort,
        # Suggestions for the Start term box: the valid terms that open postings have.
        "start_terms": sorted(
            {t for t in (normalize_start_term(term) for term in terms) if t},
            key=start_term_key,
        ),
        "start_term_input": raw_term,
        "start_term_error": start_term_error,
        "total_count": showable.count(),
        "employer_count": showable.values("organization").distinct().count(),
        "last_synced_at": Source.objects.aggregate(last=Max("last_synced_at"))["last"],
        "search_saved": search_saved,
        "my_boards": my_boards(request.user),
        # htmx sends HX-Request on "Show more": the page is appended, so no Back link.
        "appending": appending,
        # Cards added by Show more were rendered for "?…&page=3"; saving one should come
        # back to the list (its first page, like a refresh), not to page 3 on its own.
        "return_url": _without_page(request) if appending else None,
    }
    return render(request, "postings/discover.html", context)


def posting_detail(request, pk):
    """One posting: its key facts (each with where it came from and the quote it was
    read from), the facts waiting for a check, the description, and the actions
    (apply on the employer's site, save to a board, track the application).

    Public, like Discover. Closed postings still open (boards link to them); the
    template swaps the actions for "This posting has closed".
    """
    # select_related: the "Source: Greenhouse" line reads posting.source.
    posting = get_object_or_404(Posting.objects.select_related("source"), pk=pk)

    # Only reviews for facts that have a tile. The extractor can also flag skills
    # and deadline_type, which have no tile to check them on; counting those would
    # make the banner say "2 facts need a second look" above one flagged tile.
    reviews = list(
        posting.fieldreview_set.filter(
            status=FieldReview.Status.PENDING, field_name__in=FACT_KEYS
        ).order_by("id")
    )
    application = None
    if request.user.is_authenticated:
        application = Application.objects.filter(
            user=request.user, posting=posting
        ).first()
    context = {
        "posting": posting,
        "reviews": reviews,
        "application": application,
        "my_boards": my_boards(request.user),
    }
    return render(request, "postings/detail.html", context)


@login_required
@require_POST
def review_field(request):
    """ "Looks right" or "Fix it" on a flagged fact (form action review_field).

    Any logged-in student can check a fact: postings are shared, and the page says
    "Your check shows for everyone". The work is in reviews.resolve_review().
    """
    try:
        review_id = int(request.POST.get("review", ""))
    except ValueError:
        return HttpResponseBadRequest("Missing review.")
    review = get_object_or_404(
        FieldReview.objects.select_related("posting"), pk=review_id
    )
    back = next_or(request, review.get_absolute_url())
    try:
        resolve_review(
            review_id, request.user, request.POST.get("status"), request.POST
        )
    except AlreadyResolved as error:
        messages.info(request, str(error))
    except ReviewError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, "Thanks! Your check shows for everyone.")
    return redirect(back)

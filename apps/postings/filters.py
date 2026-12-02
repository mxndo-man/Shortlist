"""Discover's filters, as a queryset filter.

Discover and saved searches (notifications.SavedSearch.filters) both call
filter_postings(), so a saved search always matches what Discover would show.

The keys are the ones Discover's form sends:

    q                     text in the title, organization, location or skills
    paid                  True: only postings with pay above zero
    min_pay               a number: only postings paying at least this much an hour
                          (yearly pay is compared as min_pay * 2080 hours). Only
                          USD (or no currency) with an HOUR or YEAR period can match
    deadline_within_days  only postings whose deadline is in the next N days
    citizenship           list of Posting.Citizenship values
    clearance             list of Posting.Clearance values
    work_mode             list of Posting.WorkMode values
    degree_levels         the level(s) the user is working toward (see _degree_filter)
    start_term            exact start term, e.g. "Summer 2027"

A null choice field means "not read yet", so it never matches a choice filter. To see
postings that don't state a requirement, filter for NONE_MENTIONED.
"""

import copy
import re
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.db.models import Case, DecimalField, F, Q, When
from django.db.models.functions import Coalesce
from django.utils import timezone

from .models import Posting

LIST_KEYS = ("citizenship", "clearance", "degree_levels", "work_mode")
SORTS = ("closing", "newest", "pay")
HOURS_PER_YEAR = 2080  # 40 hours x 52 weeks

# Lowest to highest, for the degree filter.
DEGREE_RANK = {
    Posting.DegreeLevel.HIGH_SCHOOL: 0,
    Posting.DegreeLevel.ASSOCIATE: 1,
    Posting.DegreeLevel.BACHELOR: 2,
    Posting.DegreeLevel.MASTER: 3,
    Posting.DegreeLevel.PHD: 4,
}
# Older UI code says "HS"; treat it as HIGH_SCHOOL.
DEGREE_ALIASES = {"HS": Posting.DegreeLevel.HIGH_SCHOOL}


# A start term is a season and a year. "Autumn" is read as Fall.
SEASONS = {"spring": "Spring", "summer": "Summer", "fall": "Fall", "autumn": "Fall",
           "winter": "Winter"}  # fmt: skip
START_TERM_YEARS_AHEAD = 3  # internships are posted at most a few years ahead
# When each season's internships roughly start, so "has this term started?" has an answer.
# Winter = January (winter/co-op terms), Spring = March, Summer = June, Fall = September.
SEASON_START_MONTH = {"Winter": 1, "Spring": 3, "Summer": 6, "Fall": 9}
_START_TERM = re.compile(r"^\s*([a-z]+)\s+(\d{4})\s*$", re.IGNORECASE)


def start_term_key(term):
    """ "Summer 2027" -> (2027, 6): when the term starts, for sorting and comparing.
    Anything that isn't a season and a year sorts last."""
    match = _START_TERM.match(term or "")
    season = SEASONS.get(match.group(1).lower()) if match else None
    if not match or season is None:
        return (9999, 99)
    return (int(match.group(2)), SEASON_START_MONTH[season])


def start_term_range(today=None):
    """(first, last): the earliest term that hasn't started yet, and the last year allowed."""
    today = today or timezone.localdate()
    for year in (today.year, today.year + 1):
        for season, month in sorted(SEASON_START_MONTH.items(), key=lambda s: s[1]):
            if (year, month) > (today.year, today.month):
                return f"{season} {year}", today.year + START_TERM_YEARS_AHEAD
    raise AssertionError("unreachable: next year always has a term")


def normalize_start_term(text, today=None):
    """ "summer   2027" -> "Summer 2027"; None unless it's a season and a year for a term
    that **hasn't started yet** and is at most 3 years ahead.

    A term counts as started from its season's month (SEASON_START_MONTH): on Nov 29, 2026,
    Fall 2026 (September) has started and Winter 2027 (January) hasn't. Past terms are
    refused because nobody can apply to them; a typo or "2019" is refused rather than
    silently matching nothing.
    """
    match = _START_TERM.match(text or "")
    if not match or match.group(1).lower() not in SEASONS:
        return None
    term = f"{SEASONS[match.group(1).lower()]} {int(match.group(2))}"
    today = today or timezone.localdate()
    year, month = start_term_key(term)
    if (year, month) <= (today.year, today.month):
        return None  # already started
    if year > today.year + START_TERM_YEARS_AHEAD:
        return None  # too far ahead
    return term


def parse_filters(params, today=None):
    """Read the filters from request.GET (lists arrive comma-separated).

    Returns only the keys that are set, which is also what a SavedSearch stores. A start
    term that isn't valid is left out (Discover says why; see the discover view).
    """
    filters = {}
    for key in ("q", "min_pay"):
        value = params.get(key, "").strip()
        if value:
            filters[key] = value
    start_term = normalize_start_term(params.get("start_term", ""), today)
    if start_term:
        filters["start_term"] = start_term
    if params.get("paid") == "1":
        filters["paid"] = True
    days = params.get("deadline_within_days", "")
    if days.isdigit():
        filters["deadline_within_days"] = int(days)
    for key in LIST_KEYS:
        values = [value for value in params.get(key, "").split(",") if value]
        if values:
            filters[key] = values
    return filters


# What Discover shows when you arrive without choosing anything: no filters, every open
# posting. (It used to start with "Paid" and "No clearance" on; you turned that off, Nov 29.
# Put keys back here to bring defaults back; first visits are still detected below.)
DEFAULT_FILTERS: dict = {}
FILTER_KEYS = ("q", "start_term", "min_pay", "paid", "deadline_within_days", *LIST_KEYS)


def discover_filters(params):
    """Discover's filters: parse_filters, or DEFAULT_FILTERS on a first visit.

    A first visit is a URL with no filter keys and no applied=1. Discover's form always
    sends applied=1, so unticking every chip really shows everything instead of
    jumping back to the defaults.
    """
    if "applied" not in params and not any(key in params for key in FILTER_KEYS):
        return copy.deepcopy(DEFAULT_FILTERS)  # a copy, so callers can't change it
    return parse_filters(params)


def filter_postings(queryset, filters, today=None):
    """The postings in queryset that pass the filters. Closed postings never do.

    filters is a dict with the keys above; missing or empty keys are ignored.
    today is for tests; it defaults to the current local date.
    """
    filters = filters or {}
    today = today or timezone.localdate()

    # Closed, or the deadline already passed.
    queryset = queryset.exclude(status=Posting.Status.CLOSED).exclude(
        deadline__lt=today
    )

    days = filters.get("deadline_within_days")
    if days not in (None, ""):
        queryset = queryset.filter(deadline__lte=today + timedelta(days=int(days)))

    # Choice filters. __in never matches null, so unread postings drop out.
    for key in ("citizenship", "clearance", "work_mode"):
        wanted = filters.get(key)
        if wanted:
            queryset = queryset.filter(**{f"{key}__in": wanted})

    queryset = _pay_filter(queryset, filters)
    queryset = _degree_filter(queryset, filters.get("degree_levels"))

    start_term = (filters.get("start_term") or "").strip()
    if start_term:
        queryset = queryset.filter(start_term__iexact=start_term)

    text = (filters.get("q") or "").strip()
    if text:
        queryset = queryset.filter(
            Q(title__icontains=text)
            | Q(organization__icontains=text)
            | Q(location__icontains=text)
            # skills is a JSON list; searching its text works on SQLite and Postgres
            # (like the degree filter), so "python" finds ["Python", "SQL"].
            | Q(skills__icontains=text)
        )
    return queryset


def _yearly_usd_pay():
    """A posting's pay as a yearly USD figure, or null when we can't compare it.

    Pay is pay_max, or pay_min when there's no max. Hourly pay is times 2080 hours.
    Other currencies and UNKNOWN or null periods give null, so they never pass
    min_pay and sort after every posting we can compare.
    """
    top = Coalesce("pay_max", "pay_min")
    usd = Q(pay_currency__in=("", "USD"))
    return Case(
        When(usd & Q(pay_period=Posting.PayPeriod.YEAR), then=top),
        When(usd & Q(pay_period=Posting.PayPeriod.HOUR), then=top * HOURS_PER_YEAR),
        default=None,
        output_field=DecimalField(max_digits=14, decimal_places=2),
    )


def _pay_filter(queryset, filters):
    """paid and min_pay. A posting's pay is pay_max, or pay_min when there's no max."""
    min_pay = _to_decimal(filters.get("min_pay"))
    if filters.get("paid"):
        queryset = queryset.annotate(_top_pay=Coalesce("pay_max", "pay_min"))
        queryset = queryset.filter(_top_pay__gt=0)
    if min_pay is not None:
        queryset = queryset.annotate(_yearly_pay=_yearly_usd_pay()).filter(
            _yearly_pay__gte=min_pay * HOURS_PER_YEAR
        )
    return queryset


def _degree_filter(queryset, mine):
    """Postings that accept the level the user is working toward.

    A posting passes if its degree_levels lists one of the chosen levels, or was read and
    lists none (no degree stated, shown as "Any degree"). So "I'm working toward a PhD" finds the
    postings open to PhD students, and a master's student doesn't see postings that
    only take bachelor's students.
    """
    levels = {DEGREE_ALIASES.get(level, level) for level in mine or ()}
    levels &= set(DEGREE_RANK)  # ignore anything that isn't a degree level
    if not levels:
        return queryset
    # Searching the JSON text for '"BACHELOR"' works on both SQLite and PostgreSQL
    # (the __contains lookup for JSON lists doesn't work on SQLite).
    # An empty list only counts as "any degree" once the degree was read: a posting still
    # waiting for extraction also has [] (the default), and it can't match a choice.
    allowed = Q(degree_levels=[], field_sources__has_key="degree_levels")
    for level in levels:
        allowed |= Q(degree_levels__icontains=f'"{level}"')
    return queryset.filter(allowed)


def sort_postings(queryset, sort="closing"):
    """closing: soonest deadline first, no deadline last. newest: first seen first.
    pay: highest pay first (yearly and hourly compared the same way), and pay we
    can't compare (other currencies, unknown period) last."""
    if sort == "newest":
        return queryset.order_by("-first_seen_at", "id")
    if sort == "pay":
        return queryset.annotate(_sort_pay=_yearly_usd_pay()).order_by(
            F("_sort_pay").desc(nulls_last=True), "id"
        )
    return queryset.order_by(F("deadline").asc(nulls_last=True), "id")


def _to_decimal(value):
    if value in (None, ""):
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None

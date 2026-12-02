"""Checking a fact the extractor flagged: "Looks right" or "Fix it" on the posting page.

Either way a person has now vouched for the value, so the field becomes a "user" field:
the page says "Checked by a student", and neither the next sync nor run_extraction can
change it (both skip "user" fields). The FieldReview keeps the AI's guess in
proposed_value, so the history shows what was fixed.

A posting is verified once none of its tiled facts (deadline, pay, citizenship... skills)
has a pending review. deadline_type has no tile of its own: it rides along with the
deadline tile.
"""

from datetime import date
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone

from apps.ui.templatetags.ui import FACTS

from .fields import field_columns
from .models import FieldReview, Posting

FACT_KEYS = [key for key, _ in FACTS]
TEXT_LIMITS = {"start_term": 50, "location": 400}  # the columns' max_length
MAX_SKILLS, MAX_SKILL_LENGTH = 40, 60  # real postings: up to 28 skills, 25 characters
CHOICE_FIELDS = {
    "citizenship": Posting.Citizenship.values,
    "clearance": Posting.Clearance.values,
    "work_mode": Posting.WorkMode.values,
}


class ReviewError(Exception):
    """The fix can't be saved; the message is shown to the person."""


class AlreadyResolved(ReviewError):
    pass


def _choice(value, choices, label):
    if value not in choices:
        raise ReviewError(f"Choose a {label} from the list.")
    return value


def _money(raw):
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        amount = Decimal(raw)
    except InvalidOperation:
        raise ReviewError("Pay must be a number.") from None
    if amount < 0 or amount >= Decimal("1e8"):  # DecimalField(10, 2)
        raise ReviewError("Pay must be between 0 and 99,999,999.")
    return amount.quantize(Decimal("0.01"))


def corrected_value(field, data, posting):
    """The fixed value from the tile's form (request.POST), in the extractor's shape, so
    fields.field_columns() can store it exactly like an extracted answer.

    The fix form sends `value` (one per ticked box for degree levels), or pay_min,
    pay_max and pay_period for pay. Raises ReviewError if it isn't valid.
    """
    if field == "pay":
        low, high = _money(data.get("pay_min")), _money(data.get("pay_max"))
        if low is not None and high is not None and low > high:
            raise ReviewError("The lowest pay is higher than the highest.")
        period = _choice(data.get("pay_period"), Posting.PayPeriod.values, "pay period")
        return {
            "min": low,
            "max": high,
            "period": period,
            "currency": posting.pay_currency or "USD",
        }
    if field == "degree_levels":
        levels = data.getlist("value")
        for level in levels:
            _choice(level, Posting.DegreeLevel.values, "degree level")
        # Stored in the order of the choices, not the order the boxes were ticked.
        return [level for level in Posting.DegreeLevel.values if level in levels]
    raw = (data.get("value") or "").strip()
    if field == "skills":
        return _skills(raw)
    if field == "deadline":
        if not raw:
            return None
        try:
            return date.fromisoformat(raw).isoformat()
        except ValueError:
            raise ReviewError("Enter the deadline as a date.") from None
    if field in CHOICE_FIELDS:
        return _choice(raw, CHOICE_FIELDS[field], field.replace("_", " "))
    if field in TEXT_LIMITS:
        if len(raw) > TEXT_LIMITS[field]:
            raise ReviewError(f"Keep it under {TEXT_LIMITS[field]} characters.")
        return raw
    raise ReviewError("That fact can't be fixed here.")


def _skills(raw):
    """One skill per line -> a list: trimmed, blank lines and repeats (any case) dropped,
    order kept. Lines, not commas, so "JavaScript, Go or Python" stays one skill. Empty
    means the posting lists none."""
    skills, seen = [], set()
    for part in raw.splitlines():
        skill = " ".join(part.split())  # trim and squeeze inner spaces
        if not skill or skill.lower() in seen:
            continue
        if len(skill) > MAX_SKILL_LENGTH:
            raise ReviewError(f"Keep each skill under {MAX_SKILL_LENGTH} characters.")
        seen.add(skill.lower())
        skills.append(skill)
    if len(skills) > MAX_SKILLS:
        raise ReviewError(f"That's more than {MAX_SKILLS} skills.")
    return skills


def _deadline_type_for(value, posting):
    """A fixed deadline means FIXED. Clearing it keeps ROLLING, otherwise NONE_MENTIONED."""
    if value:
        return Posting.DeadlineType.FIXED
    if posting.deadline_type == Posting.DeadlineType.ROLLING:
        return Posting.DeadlineType.ROLLING
    return Posting.DeadlineType.NONE_MENTIONED


def resolve_review(review_id, user, status, data):
    """Accept or fix one pending FieldReview. Returns the review.

    status is FieldReview.Status.ACCEPTED (keep the value) or EDITED (data holds the
    new value). Raises FieldReview.DoesNotExist, AlreadyResolved or ReviewError.
    """
    if status not in (FieldReview.Status.ACCEPTED, FieldReview.Status.EDITED):
        raise ReviewError("Unknown action.")
    with transaction.atomic():
        # Lock the posting first, then its review: the same order run_extraction uses
        # (it locks the posting), so two people checking at once queue up instead of
        # both saving, and an extraction finishing meanwhile can't interleave.
        posting_id = FieldReview.objects.values_list("posting_id", flat=True).get(
            pk=review_id
        )
        posting = Posting.objects.select_for_update().get(pk=posting_id)
        review = FieldReview.objects.select_for_update().get(pk=review_id)
        if review.status != FieldReview.Status.PENDING:
            raise AlreadyResolved("Someone already checked this fact.")
        field = review.field_name
        if field not in FACT_KEYS:
            raise ReviewError("That fact can't be checked here.")

        if status == FieldReview.Status.EDITED:
            value = corrected_value(field, data, posting)
            for column, column_value in field_columns(field, value).items():
                setattr(posting, column, column_value)
            # The AI's quote backed the wrong value, so it no longer belongs on the tile.
            posting.field_details.pop(field, None)
        else:
            value = review.proposed_value  # the column already holds it
        posting.field_sources[field] = Posting.SOURCE_USER

        now = timezone.now()
        resolved = {"status": status, "resolved_by": user, "resolved_at": now}
        for name, attr in resolved.items():
            setattr(review, name, attr)
        review.save(update_fields=[*resolved])

        if field == "deadline":
            # deadline_type has no tile of its own; the deadline tile decides it.
            if status == FieldReview.Status.EDITED:
                posting.deadline_type = _deadline_type_for(value, posting)
            posting.field_sources["deadline_type"] = Posting.SOURCE_USER
            FieldReview.objects.filter(
                posting=posting,
                field_name="deadline_type",
                status=FieldReview.Status.PENDING,
            ).update(**resolved)

        posting.verified = not FieldReview.objects.filter(
            posting=posting,
            status=FieldReview.Status.PENDING,
            field_name__in=FACT_KEYS,
        ).exists()
        posting.save()
        return review

"""The 12 extracted fields and how a value from the extractor fits into Posting's columns.

Shared by the import (apps/ingestion/importer.py) and run_extraction (apps/postings/tasks.py),
so a value is stored the same way whether the teacher or the live extractor produced it.
"""

from datetime import date

from .models import Posting

# The fields the extractor fills, in contract order (extract(..., fields=[...]) uses these names)
EXTRACT_FIELDS = (
    "title",
    "organization",
    "location",
    "start_term",
    "deadline",
    "deadline_type",
    "degree_levels",
    "citizenship",
    "clearance",
    "work_mode",
    "pay",
    "skills",
)

# Choice fields: a value outside these is treated as "not read" instead of crashing
CHOICES = {
    "deadline_type": Posting.DeadlineType.values,
    "citizenship": Posting.Citizenship.values,
    "clearance": Posting.Clearance.values,
    "work_mode": Posting.WorkMode.values,
}


def _date(value):
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


def field_columns(name, value):
    """One extracted value as {Posting column: value}, using the model's empty values.

    Pay arrives as one value ({min, max, period, currency}) but is stored in four columns.
    """
    if name == "pay":
        pay = value or {}
        has_pay = pay.get("min") is not None or pay.get("max") is not None
        return {
            "pay_min": pay.get("min") if has_pay else None,
            "pay_max": pay.get("max") if has_pay else None,
            "pay_period": pay.get("period") if has_pay else None,
            "pay_currency": (pay.get("currency") or "")[:3] if has_pay else "",
        }
    if name == "deadline":
        return {"deadline": _date(value)}
    if name in ("degree_levels", "skills"):
        return {name: list(value or [])}
    if name in CHOICES:
        return {name: value if value in CHOICES[name] else None}
    return {
        name: value or ""
    }  # title, organization, location, start_term: text, "" if none

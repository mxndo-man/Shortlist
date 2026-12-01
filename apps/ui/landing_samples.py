"""Made-up postings and boards for the public landing page's small copies of the app.

The landing page shows a Discover card, one posting's key facts and two board cards. Its
"Extracted from the posting" demo is written prose with these quotes spliced in, so the
data must be made up: real employers would get invented sentences, and real boards are
private. Everything here is fictional (Example Corp, a made-up lab, made-up students).

The objects only have the attributes the templates read (postings/partials/card.html,
the facts_for tag, boards/partials/board_card.html and member_stack.html).
"""

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from django.utils import timezone


@dataclass
class Person:
    id: int
    username: str
    display_name: str
    first_name: str = ""


@dataclass
class Rows:
    """Stands in for a reverse relation (board.membership_set): just .all()."""

    rows: list = field(default_factory=list)

    def all(self) -> list:
        return list(self.rows)


@dataclass
class SamplePosting:
    id: int
    title: str
    organization: str
    location: str
    work_mode: str
    deadline: date
    start_term: str
    degree_levels: list[str]
    citizenship: str
    clearance: str
    pay_min: Decimal
    pay_max: Decimal
    skills: list[str]
    field_sources: dict[str, str]
    field_details: dict[str, dict[str, Any]]
    pay_period: str = "HOUR"
    deadline_type: str = "FIXED"
    status: str = "OPEN"
    extraction_status: str = "DONE"
    verified: bool = False
    source: None = None


@dataclass
class SampleReview:
    id: int
    field_name: str
    proposed_value: Any
    confidence: float
    evidence: str
    status: str = "PENDING"


@dataclass
class SampleMembership:
    user: Person
    role: str
    joined_at: datetime

    @property
    def user_id(self) -> int:
        return self.user.id


@dataclass
class SampleSaved:
    posting: SamplePosting
    saved_at: datetime

    @property
    def posting_id(self) -> int:
        return self.posting.id


@dataclass
class SampleBoard:
    id: int
    name: str
    updated_at: datetime
    membership_set: Rows
    boardposting_set: Rows


AI = "model"  # field_sources value: read by the extractor


def _posting(id, title, organization, **facts) -> SamplePosting:
    return SamplePosting(id=id, title=title, organization=organization, **facts)


def samples() -> dict[str, Any]:
    """The landing page's context: sample_postings, sample_reviews, sample_boards.

    Dates are relative to today, so the countdowns always read "12 days left".
    """
    today = timezone.localdate()
    now = timezone.now()
    first = _posting(
        1,
        "Software Engineering Intern",
        "Example Corp",
        location="Austin, TX",
        work_mode="HYBRID",
        deadline=today + timedelta(days=12),
        start_term="Summer 2027",
        degree_levels=["BACHELOR"],
        citizenship="US_CITIZEN",
        clearance="NONE_MENTIONED",
        pay_min=Decimal(25),
        pay_max=Decimal(32),
        skills=["Data structures", "JavaScript, Go or Python", "Written communication"],
        field_sources=dict.fromkeys(
            (
                "citizenship",
                "clearance",
                "deadline",
                "degree_levels",
                "location",
                "pay",
                "skills",
                "start_term",
                "work_mode",
            ),
            AI,
        ),
        field_details={
            "citizenship": {
                "confidence": 0.62,
                "evidence": "Candidates must be eligible to work in the U.S.",
            },
            "deadline": {
                "confidence": 0.94,
                "evidence": f"Applications close {_long(today + timedelta(days=12))}.",
            },
            "degree_levels": {
                "confidence": 0.9,
                "evidence": "Pursuing a bachelor's degree in computer science",
            },
            "location": {"confidence": 0.97, "evidence": "Location: Austin, TX"},
            "pay": {"confidence": 0.86, "evidence": "$25 to $32 per hour"},
            "start_term": {"confidence": 0.95, "evidence": "Summer 2027 internship"},
            "work_mode": {"confidence": 0.88, "evidence": "Hybrid, 3 days in office"},
        },
    )
    second = _posting(
        3,
        "Cybersecurity Research Intern",
        "Mesa Ridge National Lab",
        location="Albuquerque, NM",
        work_mode="ONSITE",
        deadline=today + timedelta(days=17),
        start_term="Summer 2027",
        degree_levels=["BACHELOR"],
        citizenship="US_CITIZEN",
        clearance="ABLE_TO_OBTAIN",
        pay_min=Decimal(28),
        pay_max=Decimal(28),
        skills=["Networking fundamentals", "C or Python"],
        field_sources={},
        field_details={},
    )
    # The one fact the extractor wasn't sure about, so the facts copy shows "Needs a check".
    reviews = [
        SampleReview(
            id=1,
            field_name="citizenship",
            proposed_value="US_CITIZEN",
            confidence=0.62,
            evidence="Candidates must be eligible to work in the U.S.",
        )
    ]

    you = Person(1, "student", "Sam T.")
    friends = [
        Person(2, "mayak", "Maya K."),
        Person(3, "arjunp", "Arjun P."),
        Person(4, "jordans", "Jordan S."),
    ]

    def board(id, name, updated_hours, people, titles):
        members = [SampleMembership(you, "OWNER", now - timedelta(days=40))]
        members += [
            SampleMembership(p, "MEMBER", now - timedelta(days=39)) for p in people
        ]
        saved = [
            SampleSaved(
                _posting(100 + n, title, org, **_blank()),
                now - timedelta(hours=updated_hours + 5 * n),
            )
            for n, (title, org) in enumerate(titles)
        ]
        return SampleBoard(
            id=id,
            name=name,
            updated_at=now - timedelta(hours=updated_hours),
            membership_set=Rows(members),
            boardposting_set=Rows(saved),
        )

    boards = [
        board(
            1,
            "Summer 2027 hunt",
            2,
            friends[:2],
            [
                ("Software Engineering Intern", "Example Corp"),
                ("Data Science Intern", "Northwind Labs"),
                ("Machine Learning Intern", "Brightwater Health"),
                ("Product Design Intern", "Fernwood Studio"),
                ("Robotics Software Intern", "Tallgrass Robotics"),
            ],
        ),
        board(
            2,
            "Lab internships",
            26,
            friends[2:],
            [
                ("Cybersecurity Research Intern", "Mesa Ridge National Lab"),
                ("Grid Software Intern", "Sable Point Energy"),
                ("Machine Learning Intern", "Brightwater Health"),
            ],
        ),
    ]
    return {
        "sample_postings": [first, second],
        "sample_reviews": reviews,
        "sample_boards": boards,
    }


def _long(day: date) -> str:
    return f"{day:%B} {day.day}, {day.year}"


def _blank() -> dict[str, Any]:
    """The facts of a saved posting on a board card (the card shows only its title)."""
    return {
        "location": "",
        "work_mode": "",
        "deadline": timezone.localdate(),
        "start_term": "",
        "degree_levels": [],
        "citizenship": "",
        "clearance": "",
        "pay_min": Decimal(0),
        "pay_max": Decimal(0),
        "skills": [],
        "field_sources": {},
        "field_details": {},
    }

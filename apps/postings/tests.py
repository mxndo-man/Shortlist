from datetime import date, timedelta
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.test import TestCase

from apps.accounts.models import CustomUser
from apps.boards.models import Board
from apps.ingestion.models import Source

from .filters import filter_postings, parse_filters, sort_postings
from .models import BoardPosting, Comment, FieldReview, Posting

TODAY = date(2026, 11, 1)


def make_posting(**fields):
    """A posting with just enough filled in; pass fields to override."""
    values = {"title": "Software Intern", "organization": "Example Corp"}
    values["source_text"] = fields.pop("source_text", f"Text {Posting.objects.count()}")
    values.update(fields)
    return Posting.objects.create(**values)


class PostingConstraintTests(TestCase):
    def setUp(self):
        self.source = Source.objects.create(
            provider=Source.Provider.GREENHOUSE, token="examplecorp", organization="Ex"
        )

    def test_same_job_twice_from_one_source_is_rejected(self):
        make_posting(source=self.source, external_id="4012345")
        with self.assertRaises(IntegrityError), transaction.atomic():
            make_posting(source=self.source, external_id="4012345")

    def test_same_external_id_on_two_sources_is_fine(self):
        other = Source.objects.create(
            provider=Source.Provider.LEVER, token="examplecorp", organization="Ex"
        )
        make_posting(source=self.source, external_id="1")
        make_posting(source=other, external_id="1")
        self.assertEqual(Posting.objects.count(), 2)

    def test_many_hand_added_postings_are_allowed(self):
        # No source and a blank external_id: the unique rule doesn't apply.
        make_posting()
        make_posting()
        self.assertEqual(Posting.objects.filter(source=None).count(), 2)

    def test_content_hash_is_filled_for_hand_added_text(self):
        posting = make_posting(source_text="Apply by Nov 15.")
        self.assertTrue(posting.content_hash.startswith("sha256:"))
        self.assertEqual(len(posting.content_hash), 71)
        self.assertEqual(posting.content_hash, Posting.hash_text("Apply by Nov 15."))

    def test_content_hash_from_the_extractor_is_kept(self):
        given = "sha256:" + "a" * 64
        self.assertEqual(make_posting(content_hash=given).content_hash, given)

    def test_defaults(self):
        posting = make_posting()
        self.assertEqual(posting.status, Posting.Status.OPEN)
        self.assertEqual(posting.extraction_status, Posting.ExtractionStatus.PENDING)
        self.assertEqual(posting.degree_levels, [])
        self.assertEqual(posting.field_sources, {})
        self.assertIsNone(posting.citizenship)  # not read yet


class BoardPostingTests(TestCase):
    def setUp(self):
        self.user = CustomUser.objects.create_user(
            username="sam", email="sam@example.com", password="pass12345"
        )
        self.board = Board.objects.create(name="Friends", created_by=self.user)
        self.posting = make_posting()

    def test_a_board_saves_a_posting_once(self):
        BoardPosting.objects.create(board=self.board, posting=self.posting)
        with self.assertRaises(IntegrityError), transaction.atomic():
            BoardPosting.objects.create(board=self.board, posting=self.posting)

    def test_templates_reach_board_postings_and_comments(self):
        saved = BoardPosting.objects.create(
            board=self.board, posting=self.posting, saved_by=self.user
        )
        Comment.objects.create(board_posting=saved, author=self.user, body="Apply!")
        self.assertEqual(list(self.board.boardposting_set.all()), [saved])
        self.assertEqual(saved.comment_set.count(), 1)

    def test_comment_survives_its_author(self):
        saved = BoardPosting.objects.create(board=self.board, posting=self.posting)
        comment = Comment.objects.create(
            board_posting=saved, author=self.user, body="Hi"
        )
        self.user.delete()
        comment.refresh_from_db()
        self.assertIsNone(comment.author)

    def test_field_review_confidence_can_be_empty(self):
        review = FieldReview.objects.create(
            posting=self.posting, field_name="citizenship", proposed_value="US_CITIZEN"
        )
        self.assertIsNone(review.confidence)
        self.assertEqual(review.status, FieldReview.Status.PENDING)


class FilterPostingsTests(TestCase):
    def find(self, filters):
        found = filter_postings(Posting.objects.all(), filters, today=TODAY)
        return set(found.values_list("title", flat=True))

    def test_closed_and_past_deadline_postings_never_show(self):
        make_posting(title="open")
        make_posting(title="closed", status=Posting.Status.CLOSED)
        make_posting(title="past", deadline=TODAY - timedelta(days=1))
        self.assertEqual(self.find({}), {"open"})

    def test_deadline_window(self):
        make_posting(title="soon", deadline=TODAY + timedelta(days=10))
        make_posting(title="later", deadline=TODAY + timedelta(days=40))
        make_posting(title="none")
        self.assertEqual(self.find({"deadline_within_days": 30}), {"soon"})

    def test_none_mentioned_is_not_the_same_as_unread(self):
        make_posting(title="unread", citizenship=None)
        make_posting(title="silent", citizenship=Posting.Citizenship.NONE_MENTIONED)
        make_posting(title="citizens", citizenship=Posting.Citizenship.US_CITIZEN)
        self.assertEqual(self.find({"citizenship": ["NONE_MENTIONED"]}), {"silent"})
        self.assertEqual(
            self.find({"citizenship": ["NONE_MENTIONED", "US_CITIZEN"]}),
            {"silent", "citizens"},
        )
        # No filter at all keeps the unread ones.
        self.assertEqual(self.find({}), {"unread", "silent", "citizens"})

    def test_clearance_and_work_mode(self):
        make_posting(title="a", clearance="NONE_MENTIONED", work_mode="REMOTE")
        make_posting(title="b", clearance="REQUIRED", work_mode="REMOTE")
        make_posting(title="c", clearance="NONE_MENTIONED", work_mode="ONSITE")
        filters = {"clearance": ["NONE_MENTIONED"], "work_mode": ["REMOTE", "HYBRID"]}
        self.assertEqual(self.find(filters), {"a"})

    def test_paid(self):
        make_posting(title="paid", pay_min=Decimal(25), pay_max=Decimal(30))
        make_posting(title="min only", pay_min=Decimal(20))
        make_posting(title="unpaid", pay_max=Decimal(0))
        make_posting(title="unknown")
        self.assertEqual(self.find({"paid": True}), {"paid", "min only"})

    def test_minimum_pay_compares_yearly_pay_by_the_hour(self):
        make_posting(title="hourly 30", pay_max=Decimal(30), pay_period="HOUR")
        make_posting(title="hourly 20", pay_max=Decimal(20), pay_period="HOUR")
        make_posting(title="yearly 80k", pay_max=Decimal(80000), pay_period="YEAR")
        make_posting(title="yearly 40k", pay_max=Decimal(40000), pay_period="YEAR")
        self.assertEqual(self.find({"min_pay": "25"}), {"hourly 30", "yearly 80k"})

    def test_minimum_pay_skips_other_currencies_and_unknown_periods(self):
        make_posting(title="usd", pay_max=Decimal(30), pay_period="HOUR")
        make_posting(title="blank currency", pay_max=Decimal(60000), pay_period="YEAR")
        make_posting(
            title="inr",
            pay_max=Decimal(2800000),
            pay_period="YEAR",
            pay_currency="INR",
        )
        make_posting(
            title="unknown period", pay_max=Decimal(60000), pay_period="UNKNOWN"
        )
        make_posting(title="no period", pay_max=Decimal(60000))
        make_posting(
            title="usd tagged",
            pay_max=Decimal(26),
            pay_period="HOUR",
            pay_currency="USD",
        )
        self.assertEqual(
            self.find({"min_pay": "25"}), {"usd", "blank currency", "usd tagged"}
        )

    def test_sort_pay_compares_hourly_and_yearly_and_puts_unknown_last(self):
        make_posting(title="hourly 40", pay_max=Decimal(40), pay_period="HOUR")
        make_posting(title="yearly 60k", pay_max=Decimal(60000), pay_period="YEAR")
        make_posting(
            title="inr",
            pay_max=Decimal(2800000),
            pay_period="YEAR",
            pay_currency="INR",
        )
        make_posting(title="none")
        titles = list(
            sort_postings(Posting.objects.all(), "pay").values_list("title", flat=True)
        )
        # 40 an hour is 83,200 a year, so it beats 60k.
        self.assertEqual(titles[:2], ["hourly 40", "yearly 60k"])
        self.assertEqual(set(titles[2:]), {"inr", "none"})

    def test_degree_levels(self):
        # "Accepts my level": the posting lists it, or was read and lists no degree at all.
        make_posting(
            title="any", degree_levels=[], field_sources={"degree_levels": "model"}
        )
        make_posting(title="unread", degree_levels=[])  # waiting for extraction
        make_posting(title="bachelor", degree_levels=["BACHELOR", "MASTER"])
        make_posting(title="grad", degree_levels=["MASTER", "PHD"])
        make_posting(title="phd", degree_levels=["PHD"])
        make_posting(title="hs", degree_levels=["HIGH_SCHOOL"])
        self.assertEqual(
            self.find({"degree_levels": ["BACHELOR"]}), {"any", "bachelor"}
        )
        # A master's student doesn't see bachelor's-only or PhD-only postings.
        self.assertEqual(
            self.find({"degree_levels": ["MASTER"]}), {"any", "bachelor", "grad"}
        )
        self.assertEqual(self.find({"degree_levels": ["PHD"]}), {"any", "grad", "phd"})
        self.assertEqual(self.find({"degree_levels": ["HS"]}), {"any", "hs"})
        self.assertEqual(
            self.find({"degree_levels": ["NOT_A_LEVEL"]}),  # no degree filter at all
            {"any", "unread", "bachelor", "grad", "phd", "hs"},
        )

    def test_keyword_and_start_term(self):
        make_posting(
            title="Data Intern", location="Austin, TX", start_term="Summer 2027"
        )
        make_posting(title="Design Intern", organization="Austin Labs")
        make_posting(title="Other", start_term="Fall 2027")
        self.assertEqual(self.find({"q": "austin"}), {"Data Intern", "Design Intern"})
        self.assertEqual(self.find({"start_term": "summer 2027"}), {"Data Intern"})

    def test_keyword_also_searches_skills(self):
        make_posting(title="Backend Intern", skills=["Python", "PostgreSQL"])
        make_posting(title="Design Intern", skills=["Figma"])
        make_posting(title="Python Developer Intern")  # matches by title
        self.assertEqual(
            self.find({"q": "python"}), {"Backend Intern", "Python Developer Intern"}
        )
        self.assertEqual(self.find({"q": "postgres"}), {"Backend Intern"})

    def test_sort_closing_puts_no_deadline_last(self):
        make_posting(title="none")
        make_posting(title="later", deadline=TODAY + timedelta(days=9))
        make_posting(title="soon", deadline=TODAY + timedelta(days=2))
        titles = list(
            sort_postings(Posting.objects.all()).values_list("title", flat=True)
        )
        self.assertEqual(titles, ["soon", "later", "none"])

    def test_normalize_start_term(self):
        from .filters import normalize_start_term, start_term_range

        today = date(2026, 11, 29)
        cases = {
            "Summer 2027": "Summer 2027",
            "  summer   2027 ": "Summer 2027",
            "AUTUMN 2027": "Fall 2027",
            "Winter 2027": "Winter 2027",  # starts in January: still ahead
            "Fall 2026": None,  # started in September
            "Winter 2026": None,
            "Spring 2026": None,
            "Summer 2026": None,
            "Winter 2029": "Winter 2029",  # 3 years ahead: the last allowed year
            "Winter 2030": None,
            "Sumer 2027": None,
            "Summer": None,
            "2027": None,
            "": None,
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(normalize_start_term(text, today), expected)
        self.assertEqual(start_term_range(today), ("Winter 2027", 2029))
        # In February the winter term has started; spring hasn't.
        self.assertEqual(start_term_range(date(2027, 2, 10)), ("Spring 2027", 2030))
        self.assertIsNone(normalize_start_term("Winter 2027", date(2027, 2, 10)))

    def test_parse_filters_reads_the_query_string(self):
        params = {
            "applied": "1",
            "q": " intern ",
            "paid": "1",
            "deadline_within_days": "30",
            "citizenship": "NONE_MENTIONED,US_PERSON",
        }
        self.assertEqual(
            parse_filters(params),
            {
                "q": "intern",
                "paid": True,
                "deadline_within_days": 30,
                "citizenship": ["NONE_MENTIONED", "US_PERSON"],
            },
        )

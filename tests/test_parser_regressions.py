import unittest

from lxml import html

from src.informs_program.parser import parse_sample, read_item
from src.informs_program.snapshot import DEFAULT_MANIFEST, read_snapshot


class SavedProgramRegressions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _, source = read_snapshot(DEFAULT_MANIFEST)
        selected = {
            ("SA01", "Auctions and Market Design in the age of AI"),
            ("SA04", "Information Design in Markets and Supply Chains"),
            ("SB66", "wORms Panel 2 - The Art of Failure: What Went Wrong and What We Learned"),
            ("ME12", "AI with Electronic Health Records"),
            ("ME51", "Markov Lecture"),
            ("MA14", "Empirical Healthcare: Hospital Operations"),
            ("ME35", "Reinforcement Learning for Transportation and Logistics Operations"),
            ("ME64", "Location Science for Social Good: Humanitarian and Societal Applications"),
            ("SC18", "**CANCELED**A Tutorial on Reinforcement Learning for LLMs: RLHF and Beyond"),
            ("MB28", "***CANCELLED***Market Estimation, Revenue, and Competition"),
        }
        cls.sessions = {s.label: s for s in parse_sample(source, selected)}
        cls.items = {(s.label, i.order): i for s in cls.sessions.values() for i in s.items}

    def test_paragraphs_and_line_breaks_in_the_source_separate_abstract_words(self):
        self.assertIn("rejections.\n\nWe then", self.items["SA01", 1].abstract)
        self.assertIn("classic\nsequential", self.items["SA04", 1].abstract)

    def test_inline_markup_keeps_words_and_scientific_notation_intact(self):
        root = html.fragment_fromstring(
            '<div class="SubmissionTitle">1 - Example</div><div class="AuthorBlock"><b>A, U</b></div>'
            '<div><p>CO<sub>2</sub> and ca<i>pac</i><!-- formatting -->ity</p><p>A<br>B</p></div>', create_parent=True)
        self.assertEqual(read_item(root[0], "Invited Session").abstract, "CO2 and capacity\n\nA\nB")

    def test_status_is_normalized_and_the_original_marker_is_preserved(self):
        for key, status, marker in [
            (("MA14", 4), "no_show", "***No Show**"),
            (("ME64", 4), "no_show", "**No Show***"),
            (("SB66", 4), "cancelled", "***Late Cancellation**"),
            (("ME35", 5), "cancelled", "**Late Cancelation***"),
            (("SC18", 1), "cancelled", "**Canceled**"),
        ]:
            with self.subTest(item=key):
                item = self.items[key]
                self.assertEqual((item.status, item.status_marker), (status, marker))
                self.assertFalse(item.title.startswith("*"))

    def test_session_cancellation_preserves_the_printed_heading_and_marker(self):
        for code, marker in [("SC18", "**CANCELED**"), ("MB28", "***CANCELLED***")]:
            with self.subTest(session=code):
                session = self.sessions[code]
                self.assertTrue(session.title.startswith(marker))
                self.assertEqual((session.status, session.status_marker), ("cancelled", marker))
        self.assertEqual((self.sessions["SA01"].status, self.sessions["SA01"].status_marker), ("unmarked", None))

    def test_discussant_and_cancelled_panelist_have_distinct_roles(self):
        for key, kind, title in [(("ME51", 2), "discussant", "Discussant"),
                                 (("SB66", 4), "panel_role", "Panelist")]:
            with self.subTest(item=key):
                self.assertEqual((self.items[key].kind, self.items[key].title), (kind, title))

    def test_degrees_stay_with_the_named_author_in_source_order(self):
        item = self.items["ME12", 1]
        self.assertEqual([a.name for a in item.authors], [
            "Shahd Tarman", "Sreenath Chalil Madathil PhD", "Mohammad T. Khasawneh, Ph.D",
            "Harvir Singh Gambhir, MD", "Amy Tucker, MD"])
        self.assertIn("Ph.D, Harvir Singh Gambhir, MD, Amy Tucker, MD", item.raw_authors)
        self.assertIn("Binghamton University", item.authors[0].affiliation)

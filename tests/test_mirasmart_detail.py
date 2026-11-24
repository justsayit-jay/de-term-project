import unittest
from types import SimpleNamespace

from scripts.reconcile_mirasmart import choose_presentation, comparable_detail_title
from src.informs_program.mirasmart_detail import apply_verified_affiliations, match_affiliations, read_detail
from src.informs_program.parser import Author


class MiraSmartDetail(unittest.TestCase):
    def test_registration_markers_are_separate_from_the_presentation_title(self):
        self.assertEqual(comparable_detail_title("(NOT REGISTERED) ***Late Cancellation***Example"), "Example")

    def test_replay_applies_only_affiliations_for_the_same_snapshot_and_author_row(self):
        item = SimpleNamespace(order=4, title="Example", authors=[Author("Original Name", None)])
        session = SimpleNamespace(ordinal=3, items=[item])
        row = dict(program_sha256="source-hash", session_ordinal="3", presentation_order="4",
                   title="Example", author_order="1", author_name="Original Name", affiliation="New University")

        apply_verified_affiliations("other-hash", [session], [row])
        self.assertIsNone(item.authors[0].affiliation)
        with self.assertRaisesRegex(ValueError, "author"):
            apply_verified_affiliations("source-hash", [session], [row | {"author_name": "Other Name"}])

        apply_verified_affiliations("source-hash", [session], [row])
        self.assertEqual(item.authors[0].affiliation, "New University")

    def test_shifted_program_number_can_match_only_with_the_same_authors(self):
        item = SimpleNamespace(order=3, authors=[Author("First Person", None)])
        match = SimpleNamespace(order=4, authors=[Author("First Person", "First University")])
        unrelated = SimpleNamespace(order=4, authors=[Author("Other Person", "Other University")])

        self.assertEqual(choose_presentation([("18", match)], item), ("18", match))
        self.assertIsNone(choose_presentation([("19", unrelated)], item))

    def test_same_panel_role_title_is_disambiguated_by_the_person(self):
        item = SimpleNamespace(order=3, authors=[Author("Second Panelist", None)])
        first = SimpleNamespace(order=None, authors=[Author("First Panelist", "First University")])
        second = SimpleNamespace(order=None, authors=[Author("Second Panelist", "Second University")])

        self.assertEqual(choose_presentation([("20", first), ("21", second)], item), ("21", second))

    def test_utf8_names_are_read_even_without_a_charset_meta_tag(self):
        page = '''<main><div><a href="EventDetail.aspx?evt=74">Example</a></div>
            <h3>Example</h3><div id="ctl00_BodyContent_divAuthorSection"><span>
            <a>José Ng</a>, <span class="PersonAffiliation">Universität Bern</span>.
            </span></div></main>'''

        author, = read_detail(page.encode("utf-8")).authors

        self.assertEqual((author.name, author.affiliation), ("José Ng", "Universität Bern"))

    def test_detail_exposes_affiliations_roles_and_item_metadata(self):
        detail = read_detail(b'''<main>
            <div><span class="FieldLabel">Session Title</span><br>
                 <a href="EventDetail.aspx?evt=74">Example Session</a></div>
            <div><span class="FieldLabel">Co-Topic 1</span><br><span>Analytics</span></div>
            <h3>Example presentation</h3>
            <div class="sectionRow">8:00 AM - 8:18 AM</div>
            <div class="sectionRow"><span class="FieldLabel">Program Number:</span> 1</div>
            <div id="ctl00_BodyContent_divAuthorSection"><span>
                <a>First Person</a>, <span class="PersonAffiliation">First University</span>;
                <a>Second Person</a>;
                <a><b>Lead Person</b></a>, <span class="PersonAffiliation">Lead University</span>.
            </span></div>
            <div style="margin-bottom:20px"><h3>Abstract heading</h3><p>Example abstract</p></div>
            <div id="ctl00_BodyContent_divFileLinks"><a href="javascript:ViewHTML(484)">Print Abstract</a></div>
        </main>''')

        self.assertEqual((detail.session_id, detail.order, detail.times), ("74", 1, "8:00 AM - 8:18 AM"))
        self.assertEqual(detail.fields["Co-Topic 1"], "Analytics")
        self.assertEqual(detail.title, "Example presentation")
        self.assertIn("Example abstract", detail.abstract)
        self.assertEqual(detail.file_labels, ("Print Abstract",))
        self.assertEqual([(author.name, author.affiliation, author.highlighted) for author in detail.authors],
                         [("First Person", "First University", False), ("Second Person", None, False),
                          ("Lead Person", "Lead University", True)])

    def test_affiliations_match_unique_names_instead_of_author_position(self):
        source = [Author("Lead Person", "Original"), Author("First Person", None),
                  Author("Ambiguous Name", None), Author("Ambiguous Name", None)]
        detail = [Author("First Person", "New"), Author("Lead Person", "Different"),
                  Author("Ambiguous Name", "Unknown")]

        self.assertEqual(list(match_affiliations(source, detail)), [(2, "First Person", "New")])

    def test_repeated_name_is_filled_when_the_detail_rows_agree(self):
        source = [Author("First Person", None), Author("First Person", None)]
        detail = [Author("First Person", "New"), Author("First Person", "New")]

        self.assertEqual(list(match_affiliations(source, detail)), [(1, "First Person", "New"), (2, "First Person", "New")])

    def test_existing_affiliation_can_identify_one_of_two_same_name_rows(self):
        source = [Author("First Person", "Department, Original School, City"), Author("First Person", None)]
        detail = [Author("First Person", "New University"), Author("First Person", "Original School")]

        self.assertEqual(list(match_affiliations(source, detail)), [(2, "First Person", "New University")])
        self.assertEqual(list(match_affiliations([Author("First Person", None)] * 2, detail)), [])

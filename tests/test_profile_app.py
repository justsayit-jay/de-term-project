import os
import unittest
from contextlib import nullcontext
from hashlib import sha256
from unittest.mock import patch

import psycopg
from streamlit.testing.v1 import AppTest

from src.informs_program.__main__ import database_url
from src.informs_program.program_authors import search_program_authors
from src.informs_program.profiles import ProfileData, UnknownProfile, load_profile, new_return_code, save_profile
from src.informs_program.recommendations import recommend
from src.informs_program.snapshot import ROOT


def open_profile():
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=20).run()
    return app.radio(key="workspace_view").set_value("My profile").run()


def field(widgets, label):
    return next(widget for widget in widgets if widget.label == label)


def contact_rows(app, *, saved=False):
    action = "Remove researcher" if saved else "Add to known researchers"
    return [p for p in app.get("popover") if any(b.label == action for b in p.button)]


@unittest.skipUnless(os.getenv("INFORMS_TEST_DB") == "1", "requires the migrated INFORMS database")
class ProfileScreen(unittest.TestCase):
    def setUp(self):
        db = psycopg.connect(database_url(), connect_timeout=5)
        self.db = db
        self.addCleanup(db.close)
        self.addCleanup(db.rollback)
        db.execute("SELECT 1")
        self.enterContext(patch("src.informs_program.profile_ui.open_database", lambda: nullcontext(db)))

    def test_a_new_profile_offers_one_main_and_at_most_three_additional_program_topics(self):
        app = open_profile()
        self.assertNotIn("Nickname", [w.label for w in app.text_input])
        self.assertEqual([w.label for w in app.text_area], ["My research"])
        main = field(app.selectbox, "Main interest")
        self.assertIsNone(main.value)
        self.assertTrue(main.proto.required)
        self.assertEqual(len(main.options), 131)
        main.set_value("Manufacturing").run()
        more = field(app.multiselect, "Also interested in")
        self.assertEqual(more.proto.max_selections, 3)
        self.assertNotIn("Manufacturing", more.options)
        more.set_value(["Supply Chain", "Machine Learning", "Simulation"]).run()
        field(app.selectbox, "Main interest").set_value("Machine Learning").run()
        self.assertEqual(set(field(app.multiselect, "Also interested in").value), {"Supply Chain", "Simulation"})
        field(app.button, "Save profile").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(field(app.selectbox, "Main interest").value, "Machine Learning")

    def test_researchers_with_the_same_name_and_affiliation_can_be_saved_and_removed_independently(self):
        app = open_profile()
        field(app.text_input, "Name or affiliation").set_value("Fred Gardi").run()
        people = search_program_authors(self.db, "Fred Gardi")
        self.assertEqual(len(people), 2)
        self.assertEqual(people[0].label, people[1].label)
        self.assertEqual(people[0].label, f"{people[0].name} · {people[0].affiliation}")
        for p in people:
            app.button(key="profile_0_add_" + p.author_key).click().run()
        app.button(key="profile_0_remove_" + people[0].author_key).click().run()
        field(app.selectbox, "Main interest").set_value("Optimization").run()
        field(app.button, "Save profile").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["profile_saved"].data.known_author_keys, (people[1].author_key,))

    def test_a_draft_can_search_for_a_namesake_and_save_the_selected_presentation_credit(self):
        app = open_profile()
        self.assertFalse(contact_rows(app, saved=True))
        field(app.selectbox, "Main interest").set_value("Simulation").run()
        field(app.text_input, "Name or affiliation").set_value("Yang Li").run()
        results = contact_rows(app)
        choice = next(p for p in search_program_authors(self.db, "Yang Li") if "Montclair" in p.affiliation)
        self.assertTrue(any("Ivey" in p.proto.popover.label for p in results))
        row = next(p for p in results if p.proto.popover.label == f"{choice.name} · {choice.affiliation}")
        self.assertIn(choice.title, row.text[0].value)
        field(row.button, "Add to known researchers").click().run()
        self.assertEqual(field(app.selectbox, "Main interest").value, "Simulation")
        field(app.button, "Save profile").click().run()
        self.assertFalse(app.exception)
        field(app.button, "Reload saved profile").click().run()
        self.assertEqual([p.proto.popover.label for p in contact_rows(app, saved=True)], [choice.label])

    def test_an_attendee_can_close_the_profile_even_if_the_database_goes_offline(self):
        app = open_profile()
        field(app.selectbox, "Main interest").set_value("Simulation")
        field(app.button, "Save profile").click().run()
        with patch("src.informs_program.profile_ui.open_database", side_effect=psycopg.OperationalError("private detail")):
            app.run()
            self.assertNotIn("private detail", app.error[0].value)
            field(app.button, "Close profile").click().run()
        app.run()
        self.assertFalse(app.exception)
        self.assertIsNone(field(app.selectbox, "Main interest").value)
        self.assertFalse(app.code)

    def test_a_new_name_or_affiliation_search_starts_on_the_first_page(self):
        app = open_profile()
        field(app.text_input, "Name or affiliation").set_value("University").run()
        first = [p.proto.popover.label for p in contact_rows(app)]
        self.assertIn("Results 1–5", [c.value for c in app.caption])
        field(app.button, "Next results").click().run()
        self.assertIn("Results 6–10", [c.value for c in app.caption])
        self.assertTrue(set(first).isdisjoint(p.proto.popover.label for p in contact_rows(app)))
        field(app.text_input, "Name or affiliation").set_value("Yang Li").run()
        self.assertIn("Results 1–5", [c.value for c in app.caption])
        self.assertIn("Ivey", contact_rows(app)[0].proto.popover.label)

    def test_reloading_an_unavailable_saved_profile_returns_to_the_entry_screen(self):
        app = open_profile()
        field(app.selectbox, "Main interest").set_value("Auctions and Market Design")
        field(app.button, "Save profile").click().run()
        with patch("src.informs_program.profile_ui.load_profile", side_effect=UnknownProfile):
            field(app.button, "Reload saved profile").click().run()
        self.assertFalse(app.exception)
        self.assertIn("unavailable", app.warning[0].value)
        self.assertIsNone(field(app.selectbox, "Main interest").value)

    def test_a_returning_attendee_can_reopen_edit_and_close_a_profile(self):
        first = open_profile()
        self.assertFalse(first.exception)
        field(first.button, "Save profile").click().run()
        self.assertIn("one main interest", first.error[0].value)
        field(first.text_area, "My research").set_value("I study production planning.")
        field(first.selectbox, "Main interest").set_value("Manufacturing").run()
        field(first.multiselect, "Also interested in").set_value(["Machine Learning"])
        field(first.button, "Save profile").click().run()
        self.assertFalse(first.exception)
        code = first.code[0].value
        self.assertEqual(field(first.selectbox, "Main interest").value, "Manufacturing")

        returning = open_profile()
        self.assertIsNone(field(returning.selectbox, "Main interest").value)
        field(returning.text_input, "Private return code").set_value("wrong")
        field(returning.button, "Open saved profile").click().run()
        self.assertIn("return code", returning.error[0].value)
        field(returning.text_input, "Private return code").set_value(code)
        field(returning.button, "Open saved profile").click().run()
        self.assertFalse(returning.exception)
        self.assertFalse(returning.code)
        self.assertEqual(field(returning.text_area, "My research").value, "I study production planning.")
        self.assertEqual(field(returning.multiselect, "Also interested in").value, ["Machine Learning"])
        field(returning.selectbox, "Main interest").set_value("Simulation")
        field(returning.button, "Save changes").click().run()
        field(first.selectbox, "Main interest").set_value("Optimization")
        field(first.button, "Save changes").click().run()
        self.assertIn("another session", first.error[0].value)
        field(first.button, "Reload saved profile").click().run()
        self.assertEqual(field(first.selectbox, "Main interest").value, "Simulation")
        field(first.button, "Close profile").click().run()
        self.assertIsNone(field(first.selectbox, "Main interest").value)
        self.assertEqual(field(first.text_area, "My research").value, "")
        self.assertFalse(first.code)

    def test_a_guest_can_confirm_a_card_after_opening_a_profile_and_return_to_the_same_search(self):
        app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=20).run()
        app.text_input(key="interests").set_value("scheduling")
        app.button(key="find").click().run()
        person = recommend("scheduling").researchers[0]
        button_key = "known_" + person.author_key
        self.assertEqual(app.button(key=button_key).label, "I know this researcher")
        app.button(key=button_key).click().run()
        self.assertEqual(app.radio(key="workspace_view").value, "My profile")
        self.assertIn(person.name, " ".join(x.value for x in app.info))
        field(app.selectbox, "Main interest").set_value("Manufacturing")
        field(app.button, "Save profile").click().run()
        self.assertFalse(contact_rows(app, saved=True))
        app.button(key="confirm_card_contact").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.radio(key="workspace_view").value, "Search")
        self.assertEqual(app.text_input(key="interests").value, "scheduling")
        self.assertTrue(app.button(key=button_key).disabled)
        self.assertIn(person.name, " ".join(x.value for x in app.success))
        app.radio(key="workspace_view").set_value("My profile").run()
        self.assertEqual(len(contact_rows(app, saved=True)), 1)
        self.assertEqual(app.session_state["profile_saved"].data.known_author_keys, (person.author_key,))

    def test_a_collaborator_card_is_replaced_immediately_and_returns_after_removal_from_the_profile(self):
        app = open_profile()
        field(app.selectbox, "Main interest").set_value("Manufacturing")
        field(app.radio, "Goal for this meeting").set_value("collaborators")
        field(app.button, "Save profile").click().run()
        app.radio(key="workspace_view").set_value("Search").run()
        original_people = [p.value for p in app.tabs[1].subheader]
        original_sessions = [s.value for s in app.tabs[0].subheader]
        person = recommend("manufacturing").researchers[0]
        app.button(key="known_" + person.author_key).click().run()
        self.assertFalse(app.exception)
        replacements = [p.value for p in app.tabs[1].subheader]
        self.assertEqual(len(replacements), 5)
        self.assertNotIn(person.name, replacements)
        self.assertEqual(replacements[:4], original_people[1:])
        self.assertEqual([s.value for s in app.tabs[0].subheader], original_sessions)
        app.radio(key="workspace_view").set_value("My profile").run()
        known, = contact_rows(app, saved=True)
        self.assertEqual(app.session_state["profile_saved"].data.known_author_keys, (person.author_key,))
        field(known.button, "Remove researcher").click().run()
        field(app.button, "Save changes").click().run()
        app.radio(key="workspace_view").set_value("Search").run()
        self.assertEqual([p.value for p in app.tabs[1].subheader], original_people)

    def test_a_legacy_profile_can_review_and_replace_free_text_without_losing_its_nickname(self):
        code = new_return_code()
        draft = ProfileData(main_interest="Manufacturing", supporting_interests=("Machine Learning",),
                            nickname="Legacy attendee", research_statement="My research description.")
        original = save_profile(self.db, code, draft)
        self.db.execute("INSERT INTO informs.topic(label) VALUES ('predictive maintenance') ON CONFLICT DO NOTHING")
        self.db.execute("""
            UPDATE informs.user_interest i SET topic_id=t.topic_id FROM informs.app_user u, informs.topic t
            WHERE i.user_id=u.user_id AND u.return_code_digest=%s AND i.priority='main' AND t.label='predictive maintenance'
        """, (sha256(code.encode()).digest(),))
        app = open_profile()
        field(app.text_input, "Private return code").set_value(code)
        field(app.button, "Open saved profile").click().run()
        self.assertIsNone(field(app.selectbox, "Main interest").value)
        self.assertTrue(any("predictive maintenance" in t.value for t in app.text))
        self.assertEqual(field(app.multiselect, "Also interested in").value, ["Machine Learning"])
        field(app.button, "Save changes").click().run()
        self.assertEqual(load_profile(self.db, code).revision, original.revision)
        self.assertEqual(load_profile(self.db, code).data.main_interest, "predictive maintenance")
        field(app.selectbox, "Main interest").set_value("Manufacturing").run()
        field(app.button, "Save changes").click().run()
        self.assertEqual(load_profile(self.db, code).data, draft)

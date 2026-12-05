import os
import unittest
from unittest.mock import patch

import psycopg
from streamlit.testing.v1 import AppTest

from src.informs_program.recommendations import recommend
from src.informs_program.snapshot import ROOT


def open_app():
    return AppTest.from_file(str(ROOT / "app.py"), default_timeout=15).run()


class AppFeedback(unittest.TestCase):
    def test_the_initial_search_and_its_controls_are_in_english(self):
        with patch("src.informs_program.recommendations.recommend", return_value=recommend("")) as search:
            app = open_app()
        search.assert_called_once_with("manufacturing")
        self.assertEqual(app.text_input(key="interests").label, "Research interests")
        self.assertEqual(app.button(key="find").label, "Search")
        self.assertEqual(app.title[0].value, "Find sessions and researchers")

    def test_connected_database_without_a_program_shows_the_missing_snapshot(self):
        from src.informs_program.recommendations import ProgramNotLoaded

        with patch("src.informs_program.recommendations.recommend", side_effect=ProgramNotLoaded()):
            app = open_app()
        self.assertFalse(app.exception)
        self.assertIn("program snapshot", app.error[0].value)

    def test_unavailable_database_shows_a_recoverable_message_without_connection_details(self):
        with patch("src.informs_program.recommendations.recommend",
                   side_effect=psycopg.OperationalError("private connection detail")):
            app = open_app()
        self.assertFalse(app.exception)
        self.assertIn("Check the PostgreSQL connection", app.error[0].value)
        self.assertNotIn("private connection detail", app.error[0].value)
        self.assertTrue(app.button(key="find"))


@unittest.skipUnless(os.getenv("INFORMS_TEST_DB") == "1", "requires the restored INFORMS demo DB")
class AppWithPostgres(unittest.TestCase):
    def test_submitting_a_new_interest_refreshes_both_ranked_lists_and_their_links(self):
        app = open_app()
        for query in ("manufacturing", "scheduling"):
            with self.subTest(query=query):
                app.text_input(key="interests").set_value(query)
                app.button(key="find").click().run()
                self.assertFalse(app.exception)
                self.assertEqual([tab.label for tab in app.tabs], ["Sessions (5)", "Researchers (5)"])
                result = recommend(query)
                for tab, picks in zip(app.tabs, (result.sessions, result.researchers)):
                    self.assertEqual(len(tab.subheader), 5)
                    links = " ".join(m.value for m in tab.markdown)
                    for pick in picks:
                        for proof in pick.evidence:
                            self.assertIn(proof.url, links)

    def test_no_match_and_blank_input_clear_the_previous_results(self):
        app = open_app()
        app.text_input(key="interests").set_value("zzznomatchxyz")
        app.button(key="find").click().run()
        self.assertEqual([tab.label for tab in app.tabs], ["Sessions (0)", "Researchers (0)"])
        self.assertIn("No presentations matched", app.tabs[0].info[0].value)
        self.assertIn("No program authors matched", app.tabs[1].info[0].value)
        self.assertFalse(app.subheader)
        app.text_input(key="interests").set_value("  ")
        app.button(key="find").click().run()
        self.assertFalse(app.tabs)
        self.assertEqual(app.info[0].value, "Enter at least one research interest.")

    def test_cards_show_the_session_denominator_and_the_matched_source_words(self):
        app = open_app()
        top = recommend("manufacturing").sessions[0]
        captions = " ".join(item.value for item in app.tabs[0].caption)
        self.assertIn(f"{top.matching_presentations}/{top.eligible_presentations} presentations match", captions)
        self.assertIn("Presentation title", captions)
        self.assertIn("eligible program author entries", " ".join(item.value for item in app.tabs[1].caption))
        links = " ".join(item.value for item in app.tabs[0].markdown)
        self.assertIn("**" + top.evidence[0].matched_text + "**", links)

    def test_sparse_results_explain_the_shortage_and_show_only_the_real_researcher(self):
        app = open_app()
        app.text_input(key="interests").set_value("Teaching Business Students to Build AI Applications")
        app.button(key="find").click().run()
        self.assertEqual(len(app.tabs[0].subheader), recommend("Teaching Business Students to Build AI Applications").session_candidates)
        self.assertEqual(app.tabs[1].label, "Researchers (1)")
        self.assertEqual(len(app.tabs[1].subheader), 1)
        self.assertIn("broader interest", app.tabs[1].info[0].value)

    def test_a_talk_supporting_two_topics_is_shown_once_with_both_reasons(self):
        result = recommend("manufacturing, scheduling")
        source = next(p.evidence for p in result.sessions
                      if len(p.evidence) == 2 and p.evidence[0].url == p.evidence[1].url)
        app = open_app()
        app.text_input(key="interests").set_value("manufacturing, scheduling")
        app.button(key="find").click().run()
        rendered = " ".join(item.value for item in app.tabs[0].markdown)
        self.assertEqual(rendered.count(source[0].url), 1)
        for proof in source:
            self.assertIn(proof.topic, " ".join(item.value for item in app.tabs[0].caption))

import os
import unittest
from dataclasses import replace
from hashlib import sha256

import psycopg

from src.informs_program.__main__ import database_url
from src.informs_program.profiles import InvalidProfile, ProfileData, load_profile, new_return_code, save_profile
from src.informs_program.program_topics import PROGRAM_TOPICS, canonical_program_topic


class ProgramTopicCatalog(unittest.TestCase):
    def test_the_official_filter_supplies_unique_selectable_labels(self):
        self.assertEqual(len(PROGRAM_TOPICS), 131)
        self.assertEqual(len(set(PROGRAM_TOPICS)), len(PROGRAM_TOPICS))
        self.assertNotIn("All Topics", PROGRAM_TOPICS)
        self.assertNotIn("Award", PROGRAM_TOPICS)
        self.assertIn("Machine Learning", PROGRAM_TOPICS)
        self.assertEqual(canonical_program_topic(" machine  learning "), "Machine Learning")
        self.assertIsNone(canonical_program_topic("predictive maintenance"))


@unittest.skipUnless(os.getenv("INFORMS_TEST_DB") == "1", "requires the INFORMS profile database")
class StoredProgramTopics(unittest.TestCase):
    def setUp(self):
        self.db = psycopg.connect(database_url())
        self.addCleanup(self.db.close)
        self.addCleanup(self.db.rollback)
        self.db.execute("SELECT 1")

    def test_official_selections_reuse_existing_vocabulary_keys_without_splitting_a_label(self):
        code = new_return_code()
        self.db.execute("INSERT INTO informs.topic(label) VALUES ('machine learning') ON CONFLICT DO NOTHING")
        label = "Quality, Statistics and Reliability"
        saved = save_profile(self.db, code, ProfileData(main_interest=label, supporting_interests=("Machine Learning",)))
        rows = self.db.execute("""
            SELECT t.label, i.priority FROM informs.app_user u JOIN informs.user_interest i USING (user_id)
            JOIN informs.topic t USING (topic_id) WHERE u.return_code_digest=%s ORDER BY i.priority
        """, (sha256(code.encode()).digest(),)).fetchall()
        self.assertEqual(rows, [(label.casefold(), "main"), ("machine learning", "supporting")])
        self.assertEqual(load_profile(self.db, code), saved)

    def test_full_labels_round_trip_and_invalid_sets_leave_all_preferences_intact(self):
        main = "Energy, Natural Resources and the Environment"
        draft = ProfileData(main_interest=main, supporting_interests=("Machine Learning", "Manufacturing", "Supply Chain"))
        code = new_return_code()
        stored = save_profile(self.db, code, draft)
        self.assertEqual(load_profile(self.db, code).data, draft)
        for change in (
            {"main_interest": ""}, {"main_interest": "predictive maintenance"},
            {"supporting_interests": ("predictive maintenance",)},
            {"supporting_interests": (*draft.supporting_interests, "Simulation")},
            {"supporting_interests": (main,)}, {"supporting_interests": ("Simulation", "Simulation")},
        ):
            with self.subTest(change=change), self.assertRaises(InvalidProfile):
                save_profile(self.db, code, replace(draft, **change), expected_revision=stored.revision)
            self.assertEqual(load_profile(self.db, code), stored)

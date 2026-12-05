import hashlib
import os
import unittest
from dataclasses import replace
from datetime import date

import psycopg

from src.informs_program import profiles
from src.informs_program.__main__ import database_url
from src.informs_program.profiles import (
    InvalidProfile, ProfileConflict, ProfileData, UnknownProfile, load_profile,
    meeting_options, new_return_code, save_profile,
)


@unittest.skipUnless(os.getenv("INFORMS_TEST_DB") == "1", "requires the migrated INFORMS database")
class ProfileStorage(unittest.TestCase):
    def setUp(self):
        self.db = psycopg.connect(database_url(), connect_timeout=5)
        self.addCleanup(self.db.close)
        self.addCleanup(self.db.rollback)
        self.db.execute("SELECT 1")  # Enclose every staged save in a rollback-only transaction.
        self.options = meeting_options(self.db)
        self.day = self.options.days[0]
        self.person = "0000-0003-4429-2191"  # Namhun Kim, a reviewed program author.
        self.code = new_return_code()
        self.draft = ProfileData(
            nickname="Sky", research_statement="I study factory scheduling.",
            main_interest=" manufacturing ", supporting_interests=("machine  learning", "Supply Chain"),
            known_orcids=(self.person, self.person), goal="collaborators", attendance_days=(self.day, self.day),
        )

    def test_reopening_returns_the_confirmed_profile_and_only_a_digest_is_stored(self):
        saved = save_profile(self.db, self.code, self.draft)
        self.assertEqual(saved, load_profile(self.db, self.code))
        self.assertEqual(saved.revision, 1)
        self.assertEqual(saved.data, replace(self.draft, main_interest="Manufacturing",
                         supporting_interests=("Machine Learning", "Supply Chain"),
                         attendance_days=(self.day,), known_orcids=(self.person,)))
        digest = hashlib.sha256(self.code.encode("ascii")).digest()
        stored = self.db.execute("SELECT return_code_digest FROM informs.app_user WHERE return_code_digest = %s",
                                 (digest,)).fetchone()
        self.assertEqual(stored, (digest,))

    def test_retrying_a_save_keeps_one_revision_and_one_copy_of_each_preference(self):
        saved = save_profile(self.db, self.code, self.draft)
        self.assertEqual(save_profile(self.db, self.code, self.draft), saved)
        self.assertEqual(save_profile(self.db, self.code, self.draft, expected_revision=1), saved)
        edit = replace(saved.data, main_interest="Simulation", supporting_interests=("Manufacturing",),
                       known_orcids=(), attendance_days=(), goal="agenda", nickname="")
        updated = save_profile(self.db, self.code, edit, expected_revision=1)
        self.assertEqual(updated.data, edit)
        self.assertEqual(updated.revision, 2)
        self.assertEqual(save_profile(self.db, self.code, edit, expected_revision=1), updated)
        self.assertEqual(load_profile(self.db, self.code), updated)

    def test_an_edit_from_a_stale_browser_cannot_overwrite_a_newer_change(self):
        first = save_profile(self.db, self.code, self.draft)
        update = save_profile(self.db, self.code, replace(first.data, nickname="Updated"), expected_revision=1)
        with self.assertRaises(ProfileConflict):
            save_profile(self.db, self.code, replace(first.data, nickname="Stale"), expected_revision=1)
        self.assertEqual(load_profile(self.db, self.code), update)

    def test_users_with_the_same_nickname_keep_separate_interests_contacts_and_days(self):
        a = save_profile(self.db, self.code, self.draft)
        other_code = new_return_code()
        b = save_profile(self.db, other_code, ProfileData(main_interest="Healthcare", nickname="Sky"))
        self.assertEqual(load_profile(self.db, other_code), b)
        self.assertEqual(load_profile(self.db, self.code), a)
        self.assertEqual(b.data.known_orcids, ())
        self.assertEqual(b.data.attendance_days, ())
        for bad_code in ("Sky", new_return_code()):
            with self.assertRaises(UnknownProfile):
                load_profile(self.db, bad_code)
            with self.assertRaises(UnknownProfile):
                save_profile(self.db, bad_code, self.draft, expected_revision=1)

    def test_invalid_edits_leave_the_entire_saved_profile_intact(self):
        saved = save_profile(self.db, self.code, self.draft)
        for invalid in (dict(main_interest="  "), dict(main_interest="auction, scheduling"),
                        dict(goal="elsewhere"), dict(attendance_days=(date(2040, 1, 1),)),
                        dict(known_orcids=("0000-0000-0000-0000",))):
            with self.subTest(invalid=invalid), self.assertRaises(InvalidProfile):
                save_profile(self.db, self.code, replace(self.draft, nickname="Changed", **invalid),
                             expected_revision=saved.revision)
            self.assertEqual(load_profile(self.db, self.code), saved)

    def test_marking_a_card_merges_one_contact_into_the_latest_private_profile(self):
        other_code = new_return_code()
        other = save_profile(self.db, other_code, ProfileData(main_interest="Healthcare"))
        original = save_profile(self.db, self.code, self.draft)
        edited = save_profile(self.db, self.code, replace(original.data, nickname="New nickname"), expected_revision=1)
        second = "0009-0000-9670-4667"  # Taehwan Kim, a different reviewed program author.
        marked = profiles.mark_researcher_known(self.db, self.code, second)
        self.assertEqual(marked.data, replace(edited.data, known_orcids=tuple(sorted((self.person, second)))))
        self.assertEqual(marked.revision, edited.revision + 1)
        self.assertEqual(profiles.mark_researcher_known(self.db, self.code, second), marked)
        with self.assertRaises(ProfileConflict):
            save_profile(self.db, self.code, replace(edited.data, goal="agenda"), expected_revision=edited.revision)
        self.assertEqual(load_profile(self.db, self.code), marked)
        self.assertEqual(load_profile(self.db, other_code), other)

    def test_an_unknown_profile_or_nonprogram_key_cannot_create_a_relationship(self):
        before = save_profile(self.db, self.code, ProfileData(main_interest="Healthcare"))
        with self.assertRaises(UnknownProfile):
            profiles.mark_researcher_known(self.db, new_return_code(), self.person)
        with self.assertRaises(InvalidProfile):
            profiles.mark_researcher_known(self.db, self.code, "0000-0000-0000-0000")
        self.assertEqual(load_profile(self.db, self.code), before)

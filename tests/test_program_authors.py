import os
import unicodedata
import unittest
from dataclasses import replace

import psycopg

from src.informs_program.__main__ import database_url
from src.informs_program import program_authors as directory
from src.informs_program.profiles import ProfileData, load_profile, mark_researcher_known, new_return_code, save_profile
from src.informs_program.recommendations import recommend


@unittest.skipUnless(os.getenv("INFORMS_TEST_DB") == "1", "requires the INFORMS program")
class AllProgramAuthors(unittest.TestCase):
    def setUp(self):
        self.db = psycopg.connect(database_url())
        self.addCleanup(self.db.close)
        self.addCleanup(self.db.rollback)
        self.db.execute("SELECT 1")

    def test_every_program_credit_has_exactly_one_identity_and_only_reviewed_credits_have_orcid(self):
        counts = self.db.execute("""
            SELECT count(*), count(DISTINCT d.credit_id), count(d.orcid_id),
                   count(*) FILTER (WHERE d.author_key IS NULL OR
                       d.orcid_id IS DISTINCT FROM v.orcid_id)
            FROM informs.program_author_credit d JOIN informs.presentation_author_with_orcid v
              ON v.presentation_author_id = d.credit_id
        """).fetchone()
        self.assertEqual(counts, (13052, 13052, 57, 0))

    def test_search_disambiguates_names_by_affiliation_and_presentation_and_pages_results(self):
        hits = directory.search_program_authors(self.db, "yang li", limit=10)
        matches = [p for p in hits if p.name.casefold() == "yang li"]
        self.assertGreaterEqual(len({p.author_key for p in matches}), 3)
        self.assertGreaterEqual(len({p.title for p in matches}), 3)
        self.assertTrue(all(p.affiliation and p.url and p.session_ordinal for p in matches))
        affiliation = directory.search_program_authors(self.db, "Montclair State")
        self.assertTrue(any("montclair" in p.affiliation.lower() for p in affiliation))
        self.assertEqual(directory.search_program_authors(self.db, ""), [])
        self.assertEqual(directory.search_program_authors(self.db, "%_"), [])
        first = directory.search_program_authors(self.db, "university", limit=5)
        second = directory.search_program_authors(self.db, "university", limit=5, offset=5)
        self.assertEqual(len({p.author_key for p in first + second}), 10)

    def test_an_unverified_contact_survives_reopen_and_only_that_homonym_is_excluded(self):
        matches = [p for p in directory.search_program_authors(self.db, "yang li", limit=10)
                   if p.name.casefold() == "yang li" and p.orcid_id is None]
        self.assertGreaterEqual(len(matches), 2)
        person = next(p for p in matches if "Montclair" in p.affiliation)
        other = next(p for p in matches if "Ivey" in p.affiliation)
        code = new_return_code()
        initial = save_profile(self.db, code, ProfileData(main_interest="Healthcare", known_program_keys=(person.author_key,)))
        self.assertEqual(load_profile(self.db, code), initial)
        self.assertEqual(mark_researcher_known(self.db, code, person.author_key), initial)
        excluded = initial.data.known_author_keys
        self.assertIn(person.author_key, {p.author_key for p in recommend("ESG Commitment Shortfalls").researchers})
        self.assertNotIn(person.author_key, {p.author_key for p in recommend("ESG Commitment Shortfalls", excluded_author_keys=excluded).researchers})
        self.assertIn(other.author_key, {p.author_key for p in recommend("Physician Dual Practice", excluded_author_keys=excluded).researchers})
        added = mark_researcher_known(self.db, code, other.author_key)
        self.assertEqual(set(added.data.known_author_keys), {person.author_key, other.author_key})
        self.assertEqual(added.data.known_orcids, ())
        removed = save_profile(self.db, code, replace(added.data, known_program_keys=(other.author_key,)),
                               expected_revision=added.revision)
        self.assertEqual(removed.data.known_author_keys, (other.author_key,))

    def test_a_name_with_diacritics_is_searchable_across_case_and_unicode_composition(self):
        for query in ("GÜNNEÇ", unicodedata.normalize("NFD", "Günneç")):
            with self.subTest(query=query):
                authors = directory.search_program_authors(self.db, query)
                self.assertIn("Dilek Günneç", [p.name for p in authors])

    def test_paper_only_topics_do_not_generate_researcher_recommendations(self):
        self.assertFalse(recommend("Minimum WCRT Bound").researchers)
        picks = recommend("Hexaly, Beyond Traditional MIP").researchers
        self.assertTrue(picks)
        self.assertTrue(any(p.orcid_id is None for p in picks))
        for person in picks:
            self.assertTrue(any(e.kind == "presentation" for e in person.evidence))
            if person.orcid_id is None:
                self.assertFalse(any(e.kind == "orcid_work" for e in person.evidence))

    def test_repeated_listings_of_the_same_solo_talk_make_one_researcher_card(self):
        picks = recommend("Teaching Business Students to Build AI Applications").researchers
        self.assertEqual([p.name for p in picks], ["Rachel Chung"])

    def test_a_verified_author_can_have_both_conference_and_publication_evidence(self):
        result = recommend("Matching with Deteriorating Quality, Market Failure in Kidney Exchange")
        itai = next(p for p in result.researchers if p.name == "Itai Ashlagi")
        self.assertEqual([e.kind for e in itai.evidence], ["presentation", "orcid_work"])
        self.assertEqual(itai.evidence[0].url, itai.program_url)
        self.assertTrue(itai.orcid_id)

    def test_a_no_show_credit_is_searchable_but_cannot_supply_recommendation_evidence(self):
        person = directory.search_program_authors(self.db, "0009-0002-2619-3413")[0]
        self.assertIn("Securing the Chain with Trade Credit", person.title)
        self.assertIn("No-show", person.presentation_context)
        self.assertNotIn(person.author_key, {p.author_key for p in recommend("Securing the Chain with Trade Credit").researchers})

    def test_panelists_share_the_published_panel_subject_as_conference_evidence(self):
        topic = "University Leadership Pathways for the Operations Researcher"
        result = recommend(topic)
        credited = {row[0] for row in self.db.execute("""
            SELECT d.author_key FROM informs.program_author_credit d
            JOIN informs.session s ON s.id=d.session_id WHERE s.title=%s AND d.session_code='SA08'
        """, (topic,))}
        self.assertEqual({p.author_key for p in result.researchers}, credited)
        for person in result.researchers:
            proof = person.evidence[0]
            self.assertEqual((proof.kind, proof.field, proof.excerpt), ("presentation", "session_title", topic))
            self.assertEqual(proof.url, person.session.url)
            self.assertTrue(person.program_url)

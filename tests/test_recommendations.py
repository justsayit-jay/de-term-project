from hashlib import sha256
import json
import os
import subprocess
import sys
import unittest
from fractions import Fraction
from unittest.mock import patch

import psycopg

from src.informs_program.__main__ import database_url
from src.informs_program.recommendations import normalize_interests, recommend
from src.informs_program.snapshot import ROOT


class InterestInput(unittest.TestCase):
    def test_the_cli_help_uses_the_english_demo_topics(self):
        help_text = subprocess.check_output(
            [sys.executable, "-X", "utf8", "-m", "src.informs_program.recommendations", "--help"],
            cwd=ROOT, encoding="utf-8",
        )
        self.assertIn("manufacturing, scheduling", " ".join(help_text.split()))

    def test_korean_and_english_aliases_count_as_one_interest(self):
        self.assertEqual(
            normalize_interests("제조, Manufacturing, 제조업, 스케줄링"),
            ("manufacturing", "scheduling"),
        )

    def test_compound_topics_keep_their_meaning_and_free_english_topics_work(self):
        self.assertEqual(
            normalize_interests("공급 사슬, Supply-Chain, auction design"),
            ("supply chain", "auction design"),
        )

    def test_two_known_korean_interests_can_be_separated_by_a_space(self):
        self.assertEqual(normalize_interests("제조 스케줄링"), ("manufacturing", "scheduling"))

    def test_empty_input_has_no_interests(self):
        self.assertEqual(normalize_interests("  , ; \n  "), ())

    def test_blank_query_returns_empty_results_without_opening_a_connection(self):
        with patch("psycopg.connect") as connect:
            result = recommend("  ,  ")
        self.assertEqual((result.sessions, result.researchers), ((), ()))
        connect.assert_not_called()

    def test_plural_and_singular_supply_chain_are_the_same_interest(self):
        self.assertEqual(normalize_interests("공급망, supply chains"), ("supply chain",))


@unittest.skipUnless(os.getenv("INFORMS_TEST_DB") == "1", "requires the restored INFORMS demo DB")
class RecommendationsFromPostgres(unittest.TestCase):
    def test_known_authors_are_excluded_before_counting_and_filling_five_collaborator_slots(self):
        baseline = recommend("manufacturing")
        known = tuple(r.author_key for r in baseline.researchers[:2])
        result = recommend("manufacturing", excluded_author_keys=known)
        self.assertEqual(result.sessions, baseline.sessions)
        self.assertEqual(result.session_candidates, baseline.session_candidates)
        self.assertEqual(result.eligible_researchers, baseline.eligible_researchers - 2)
        self.assertEqual(result.researcher_candidates, baseline.researcher_candidates - 2)
        self.assertEqual([r.rank for r in result.researchers], [1, 2, 3, 4, 5])
        self.assertEqual([r.author_key for r in result.researchers[:3]], [r.author_key for r in baseline.researchers[2:]])
        self.assertFalse(set(known).intersection(r.author_key for r in result.researchers))
        self.assertEqual(recommend("manufacturing"), baseline)

    def test_a_search_whose_only_author_is_known_shows_zero_new_collaborators(self):
        query = "Teaching Business Students to Build AI Applications"
        baseline = recommend(query)
        self.assertEqual(len(baseline.researchers), 1)
        result = recommend(query, excluded_author_keys=(baseline.researchers[0].author_key,))
        self.assertEqual(result.researchers, ())
        self.assertEqual(result.researcher_candidates, 0)
        self.assertEqual(result.sessions, baseline.sessions)

    def test_demo_export_replays_the_app_query_with_its_snapshot_and_sql_fingerprint(self):
        output = subprocess.check_output(
            [sys.executable, "-X", "utf8", "-m", "src.informs_program.recommendations", "manufacturing", "scheduling"],
            cwd=ROOT, encoding="utf-8",
        )
        report = json.loads(output)
        sql = (ROOT / report["sql"]).read_text("utf-8")
        self.assertEqual(report["sql_sha256"], sha256(sql.encode("utf-8")).hexdigest())
        self.assertEqual([p["input"] for p in report["profiles"]], ["manufacturing", "scheduling"])
        self.assertEqual(report, json.loads((ROOT / "reports/recommendations/demo.json").read_text("utf-8")))
        for profile in report["profiles"]:
            result = recommend(profile["input"])
            self.assertEqual(profile["snapshot_sha256"], result.snapshot_sha256)
            self.assertEqual([s["session"]["source_ordinal"] for s in profile["sessions"]],
                             [s.session.source_ordinal for s in result.sessions])
            self.assertEqual([r["orcid_id"] for r in profile["researchers"]], [r.orcid_id for r in result.researchers])
            self.assertEqual([r["author_key"] for r in profile["researchers"]], [r.author_key for r in result.researchers])
            self.assertTrue(all("id" not in r for r in profile["researchers"]))

    def test_demo_profiles_return_five_distinct_sessions_and_five_distinct_people(self):
        for interest in ("manufacturing", "scheduling"):
            with self.subTest(interest=interest):
                result = recommend(interest)
                self.assertEqual([s.rank for s in result.sessions], [1, 2, 3, 4, 5])
                self.assertEqual([r.rank for r in result.researchers], [1, 2, 3, 4, 5])
                self.assertEqual(len({s.session.source_ordinal for s in result.sessions}), 5)
                self.assertEqual(len({r.author_key for r in result.researchers}), 5)
                self.assertGreaterEqual(result.session_candidates, 5)
                self.assertGreaterEqual(result.researcher_candidates, 5)
                self.assertEqual(len(result.snapshot_sha256), 64)

    def test_same_profile_replays_exactly_and_different_interests_change_both_lists(self):
        first = recommend("제조")
        self.assertEqual(first, recommend("Manufacturing, 제조업"))
        other = recommend("스케줄링")
        self.assertNotEqual([s.session.source_ordinal for s in first.sessions], [s.session.source_ordinal for s in other.sessions])
        self.assertNotEqual([r.author_key for r in first.researchers], [r.author_key for r in other.researchers])

    def test_distinct_topics_then_titles_rank_first_with_entity_specific_tie_breaks(self):
        result = recommend("제조, 스케줄링")
        for picks in (result.sessions, result.researchers):
            keys = []
            for pick in picks:
                proof = [e for e in pick.evidence if e.kind == "presentation"]
                self.assertEqual(len(proof), len({e.topic for e in proof}))
                base = (-len(proof), -sum(e.field == "title" for e in proof))
                if picks is result.sessions:
                    share = Fraction(pick.matching_presentations, pick.eligible_presentations)
                    keys.append((*base, -share, -pick.matching_presentations, pick.session.source_ordinal))
                else:
                    keys.append(base)
            self.assertEqual(keys, sorted(keys))
            self.assertEqual(keys[0][0], -2)

    def test_each_source_belongs_to_its_pick_and_quotes_the_stored_field(self):
        for profile in ("제조", "스케줄링", "제조, 스케줄링", "hospital administrators",
                        "Matching with Deteriorating Quality, Market Failure in Kidney Exchange",
                        "University Leadership Pathways for the Operations Researcher"):
            with self.subTest(profile=profile):
                self.check_stored_sources(recommend(profile))

    def check_stored_sources(self, result):
        self.assertTrue(result.sessions or result.researchers)
        with psycopg.connect(database_url(), options="-c default_transaction_read_only=on") as conn:
            for pick in (*result.sessions, *result.researchers):
                for e in pick.evidence:
                    with self.subTest(rank=pick.rank, topic=e.topic, source=e.kind):
                        if e.kind == "presentation":
                            row = conn.execute("""
                                SELECT v.presentation_id, v.title, v.abstract, v.detail_url, v.program_status, s.status,
                                       s.title, v.mirasmart_schedule_url
                                FROM informs.presentation_with_mirasmart v
                                JOIN informs.session s ON s.id=v.session_id
                                JOIN informs.source_snapshot snap ON snap.id=v.snapshot_id
                                WHERE snap.sha256=%s AND s.source_ordinal=%s AND v.presentation_order=%s
                            """, (result.snapshot_sha256, e.session_ordinal, e.presentation_order)).fetchone()
                            self.assertNotIn(row[4], ("cancelled", "no_show"))
                            self.assertNotIn(row[5], ("cancelled", "no_show"))
                            if hasattr(pick, "orcid_id"):
                                self.assertTrue(conn.execute("""
                                    SELECT EXISTS(SELECT 1 FROM informs.program_author_credit d
                                    WHERE d.presentation_id=%s AND d.author_key=%s AND d.orcid_id IS NOT DISTINCT FROM %s)
                                """, (row[0], pick.author_key, pick.orcid_id)).fetchone()[0])
                            else:
                                self.assertEqual(e.session_ordinal, pick.session.source_ordinal)
                            source = {"title": row[1], "abstract": row[2], "session_title": row[6]}[e.field]
                            self.assertEqual(e.url, row[7] if e.field == "session_title" else row[3])
                        else:
                            self.assertEqual(e.kind, "orcid_work")
                            self.assertIsNotNone(pick.orcid_id)
                            title, doi = conn.execute("""
                                SELECT w.title, w.doi FROM informs.orcid_work w
                                JOIN informs.researcher r ON r.id=w.researcher_id
                                WHERE r.orcid_id=%s AND w.put_code=%s
                            """, (pick.orcid_id, e.put_code)).fetchone()
                            source = title
                            self.assertEqual(e.url, "https://doi.org/" + doi if doi else "https://orcid.org/" + pick.orcid_id)
                        self.assertIn(e.excerpt.strip("…"), source)
                        self.assertEqual(e.excerpt[e.match_start:e.match_start + len(e.matched_text)], e.matched_text)

    def test_unmatched_literal_and_cancelled_only_title_do_not_fill_slots(self):
        for term in ("zzznomatchxyz", "manufacturing.*",
                     "Optimal Timing and Choice of Vascular Access Placement in Advanced CKD"):
            with self.subTest(term=term):
                result = recommend(term)
                self.assertEqual((result.session_candidates, result.researcher_candidates), (0, 0))
                self.assertEqual((result.sessions, result.researchers), ((), ()))
                self.assertTrue(result.snapshot_sha256)

    def test_search_reports_its_full_eligible_population_even_when_nobody_matches(self):
        with psycopg.connect(database_url()) as conn:
            eligible = conn.execute("""
                SELECT count(DISTINCT d.author_key) FROM informs.program_author_credit d
                JOIN informs.presentation p ON p.id=d.presentation_id JOIN informs.session s ON s.id=p.session_id
                JOIN informs.source_snapshot snap ON snap.id=s.snapshot_id JOIN informs.conference c ON c.id=snap.conference_id
                WHERE c.slug='informs-annual-2026' AND snap.id=(SELECT id FROM informs.source_snapshot
                    WHERE conference_id=c.id ORDER BY retrieved_at DESC, sha256 COLLATE "C" DESC LIMIT 1)
                  AND p.status NOT IN ('cancelled','no_show') AND coalesce(s.status,'unmarked') NOT IN ('cancelled','no_show')
            """).fetchone()[0]
        self.assertGreater(eligible, 9000)
        for raw in ("제조", "zzznomatchxyz"):
            with self.subTest(interest=raw):
                result = recommend(raw)
                self.assertEqual((result.eligible_sessions, result.eligible_researchers), (1067, eligible))

    def test_session_concentration_uses_all_eligible_presentations_as_denominator(self):
        # An independent count on the base rows catches multiplied author/work joins.
        with psycopg.connect(database_url(), options="-c default_transaction_read_only=on") as conn:
            expected = conn.execute(r"""
                WITH totals AS (
                    SELECT s.source_ordinal, count(*) AS total,
                           count(*) FILTER (WHERE v.title ~* '\mmanufacturing\M'
                               OR v.abstract ~* '\mmanufacturing\M') AS matching,
                           bool_or(v.title ~* '\mmanufacturing\M') AS in_title
                    FROM informs.session s JOIN informs.presentation p ON p.session_id = s.id
                    JOIN informs.presentation_with_mirasmart v ON v.presentation_id = p.id
                    WHERE p.kind IN ('talk','poster','keynote') AND p.status NOT IN ('no_show','cancelled')
                      AND coalesce(s.status,'unmarked') NOT IN ('no_show','cancelled')
                      AND s.snapshot_id=(SELECT snap.id FROM informs.source_snapshot snap
                          JOIN informs.conference c ON c.id=snap.conference_id WHERE c.slug='informs-annual-2026'
                          ORDER BY snap.retrieved_at DESC, snap.sha256 COLLATE "C" DESC LIMIT 1)
                    GROUP BY s.id
                )
                SELECT source_ordinal, matching, total FROM totals WHERE matching>0
                ORDER BY in_title DESC, matching::numeric/total DESC, matching DESC, source_ordinal LIMIT 5
            """).fetchall()
        result = recommend("제조")
        self.assertEqual([(p.session.source_ordinal, p.matching_presentations, p.eligible_presentations)
                          for p in result.sessions], expected)

    def test_plural_phrase_is_found_and_the_original_spelling_is_quoted(self):
        query = recommend("공급망")
        self.assertEqual(query, recommend("supply chains"))
        with psycopg.connect(database_url(), options="-c default_transaction_read_only=on") as conn:
            found = conn.execute(r"""
                SELECT count(DISTINCT s.id) FROM informs.session s
                JOIN informs.presentation p ON p.session_id=s.id
                JOIN informs.presentation_with_mirasmart v ON v.presentation_id=p.id
                WHERE coalesce(s.status,'unmarked') NOT IN ('no_show','cancelled')
                  AND p.status NOT IN ('no_show','cancelled') AND p.kind IN ('talk','poster','keynote')
                  AND (v.title ~* '\msupply[-[:space:]‐‑–]+chains?\M'
                    OR v.abstract ~* '\msupply[-[:space:]‐‑–]+chains?\M')
                  AND s.snapshot_id=(SELECT snap.id FROM informs.source_snapshot snap
                      JOIN informs.conference c ON c.id=snap.conference_id WHERE c.slug='informs-annual-2026'
                      ORDER BY snap.retrieved_at DESC, snap.sha256 COLLATE "C" DESC LIMIT 1)
            """).fetchone()[0]
        self.assertEqual(query.session_candidates, found)
        for pick in (*query.sessions, *query.researchers):
            for proof in pick.evidence:
                self.assertIn(proof.matched_text, proof.excerpt)

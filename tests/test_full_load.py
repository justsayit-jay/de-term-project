import unittest
from pathlib import Path
from unittest.mock import patch

from src.informs_program.__main__ import DEFAULT_CASES, read_sample
from src.informs_program.snapshot import DEFAULT_MANIFEST


class FullLoadInput(unittest.TestCase):
    def test_sa01_load_fills_affiliations_from_the_matching_presentation_details(self):
        _, _, sessions = read_sample(DEFAULT_MANIFEST, DEFAULT_CASES)
        session, = (session for session in sessions if session.label == "SA01")

        self.assertEqual(
            [[(author.name, author.affiliation) for author in item.authors] for item in session.items],
            [
                [("Angela Kohlenberg", "University of Michigan, Ann Arbor, MI, United States"),
                 ("Xin Jennifer Chen", "Stanford University"), ("Itai Ashlagi", "Stanford University")],
                [("Ömer Saritac", "Singapore Management University, Singapore, Singapore"),
                 ("Meichun Lin", "Singapore Management University")],
                [("Jiahua Wu", "Imperial College London, London, United Kingdom"),
                 ("Yanwei Sun", "Imperial College London"), ("Jibang Wu", "New York University Shanghai")],
                [("Giacomo Mantegazza", "University of Southern California, Los Angeles, CA, United States"),
                 ("Yeganeh Alimohammadi", "University of Southern California")],
            ],
        )

    def test_existing_server_is_reused_and_left_running(self):
        from scripts.local_sample import local_server

        with patch("scripts.local_sample.subprocess.run") as run, patch.object(
                Path, "read_text", return_value="123\nexample\n0\n52759\n"):
            run.return_value.returncode = 0
            with local_server(Path("example"), Path("log")) as port:
                self.assertEqual(port, "52759")
            self.assertEqual(run.call_count, 1)
            self.assertIn("status", run.call_args.args[0])

    def test_full_load_reads_all_entities_and_keeps_the_original_fixture(self):
        _, cases, sessions = read_sample(DEFAULT_MANIFEST, DEFAULT_CASES, full=True)
        self.assertEqual(len(cases), 12)
        self.assertEqual(len(sessions), 1114)
        items = [item for session in sessions for item in session.items]
        self.assertEqual(len(items), 5082)
        self.assertEqual(sum(len(item.authors) for item in items), 13052)
        self.assertEqual([s.ordinal for s in sessions], list(range(1, 1115)))

    def test_full_load_rejects_a_numbered_item_outside_a_session(self):
        from src.informs_program.parser import parse_program

        with self.assertRaisesRegex(ValueError, "unattached"):
            parse_program(b'<div class="SubmissionTitle">1 - Lost item</div>')

import csv
import unittest
from functools import cache

from src.informs_program.parser import parse_sample
from src.informs_program.snapshot import DEFAULT_MANIFEST, ROOT, read_snapshot


FIXTURE = ROOT / "tests/fixtures/parser_validation_samples.csv"
with FIXTURE.open(encoding="utf-8", newline="") as source:
    CASES = list(csv.DictReader(source))


@cache
def sample():
    _, source = read_snapshot(DEFAULT_MANIFEST)
    selected = {(r["session_label"], r["session_title"]) for r in CASES}
    sessions = parse_sample(source, selected)
    return {(s.label or "", s.title): s for s in sessions}


def scenario(row):
    def test(self):
        session = sample()[row["session_label"], row["session_title"]]
        expected, check = row["expected_value"], row["check"]
        if row["item_order"]:
            item, = (p for p in session.items if p.order == int(row["item_order"]))

        if check == "talk_count":
            self.assertEqual(sum(p.kind == "talk" for p in session.items), int(expected))
        elif check == "panel_role_count":
            self.assertEqual(sum(p.kind == "panel_role" for p in session.items), int(expected))
        elif check == "author_names_in_order":
            self.assertEqual([a.name for a in item.authors], expected.split("|"))
        elif check == "abstract_starts_with":
            self.assertTrue(item.abstract.startswith(expected), item.abstract)
        elif check == "role_label":
            self.assertEqual(item.title, expected)
        elif check == "html_status_marker":
            self.assertEqual(item.status_marker, expected)
            self.assertEqual(item.status, {"***No Show***": "no_show",
                                           "***Late Cancellation***": "cancelled"}[expected])
        elif check == "room":
            self.assertEqual(session.room, expected)
        elif check == "item_count":
            self.assertEqual(len(session.items), int(expected))
            self.assertTrue(all(p.kind == "poster" for p in session.items))
        else:
            self.fail(f"Unknown fixture check {check!r}")
    return test


class SampleExpectations(unittest.TestCase):
    """Each independent CSV expectation appears by name in the test runner."""


for index, row in enumerate(CASES, 1):
    label = (row["session_label"] or "poster").replace(" ", "_")
    name = f"test_{index:02d}_{label}_{row['check']}"
    setattr(SampleExpectations, name, scenario(row))

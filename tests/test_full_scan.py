import csv
import unittest
from functools import cache

from src.informs_program.snapshot import DEFAULT_MANIFEST, ROOT, read_snapshot


@cache
def full_scan():
    from src.informs_program.audit import scan

    _, source = read_snapshot(DEFAULT_MANIFEST)
    return scan(source)


class FullProgramScan(unittest.TestCase):
    def test_each_source_block_has_one_parsed_record(self):
        audit = full_scan()
        self.assertEqual(audit.raw_counts, {"EventNumber": 1114, "EventTitle": 1114,
                                            "SubmissionTitle": 5082, "AuthorBlock": 5082})
        for rows, expected in [(audit.sessions, 1114), (audit.items, 5082)]:
            self.assertEqual([r["source_ordinal"] for r in rows], list(range(1, expected + 1)))
            self.assertTrue(all(r["outcome"] == "parsed" for r in rows))
        self.assertEqual(sum(s["source_items"] for s in audit.sessions), len(audit.items))

    def test_cancelled_panelist_remains_a_panel_role(self):
        row, = [r for r in full_scan().items if r["session_label"] == "SB66" and r["item_order"] == 4]
        self.assertIn("***Late Cancellation**Panelist", row["raw_heading"])
        self.assertEqual((row["parser_kind"], row["parser_status"]), ("panel_role", "cancelled"))

    def test_all_item_types_and_statuses_agree_with_the_reviewed_snapshot(self):
        from src.informs_program.audit import summarize

        result = summarize(full_scan())
        baseline = ROOT / "reports/full_parse" / DEFAULT_MANIFEST.stem / "items.csv"
        with baseline.open(encoding="utf-8-sig", newline="") as stream:
            reviewed = list(csv.DictReader(stream))
        self.assertEqual(
            [(r["source_ordinal"], r["parser_kind"], r["parser_status"]) for r in full_scan().items],
            [(int(r["source_ordinal"]), r["reviewed_kind"], r["reviewed_status"]) for r in reviewed])
        for key, expected in [
            ("kind", {"talk": 4652, "panel_role": 222, "discussant": 1, "poster": 194, "keynote": 13}),
            ("status", {"unmarked": 4802, "no_show": 214, "cancelled": 66}),
        ]:
            self.assertEqual(result["item_distributions"]["parser_" + key], expected)
            self.assertTrue(all(r["parser_" + key] == r["reviewed_" + key] for r in full_scan().items))

    def test_full_dry_run_resolves_parser_findings_and_preserves_source_gaps(self):
        from src.informs_program.audit import summarize

        counts = summarize(full_scan())["issue_counts"]
        self.assertEqual(counts["review"], {})
        self.assertEqual(counts["error"], {})
        self.assertEqual(counts["source"], dict(empty_code=13, empty_room=4, empty_abstract=173,
                                               empty_track=2, session_without_items=2,
                                               placeholder_text=1, nonconsecutive_item_numbers=3))

    def test_broken_and_unattached_items_remain_accounted_for(self):
        from src.informs_program.audit import scan

        source = b"""<html><body><div class="SubmissionTitle">1 - Orphan</div>
          <section><div>Sunday, November 1, 8:00 AM - 9:15 AM</div>
          <div class="EventNumber">SA01</div><div>Room</div><div class="EventTitle">Example</div>
          <div>Invited Session</div><div>Track</div>
          <div class="SubmissionTitle">bad title</div>
          <div class="SubmissionTitle">2 - Valid item</div><div class="AuthorBlock"><b>A Name, U</b></div>
          <div>Abstract</div></section></body></html>"""
        audit = scan(source)
        self.assertEqual([r["outcome"] for r in audit.items], ["rejected", "rejected", "parsed"])
        self.assertEqual({r["source_ordinal"] for r in audit.issues if r["severity"] == "error"}, {1, 2})

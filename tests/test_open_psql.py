import csv
import shutil
import unittest
import uuid
from pathlib import Path


class OpenPsqlLoad(unittest.TestCase):
    def test_bundle_uses_source_keys_and_the_reviewed_sample_ids(self):
        from scripts.prepare_psql import prepare

        test_root = (Path.cwd() / ".local").resolve()
        folder = test_root / ("test_psql_" + uuid.uuid4().hex)
        folder.mkdir(parents=True)
        try:
            result = folder / "reports"
            entry = prepare(folder / "bundle", result)
            self.assertTrue(entry.is_file())
            self.assertFalse((result / "complete.csv").exists())
            with (entry.parent / "sessions.csv").open(encoding="utf8", newline="") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 1114)
            self.assertEqual(sum(bool(r["baseline_id"]) for r in rows), 8)
            self.assertEqual([(r["source_ordinal"], r["baseline_id"]) for r in rows[:15] if r["baseline_id"]],
                             [("12", "1")])
            for name, count in [("items", 5082), ("authors", 13052)]:
                with (entry.parent / (name + ".csv")).open(encoding="utf8", newline="") as f:
                    self.assertEqual(sum(1 for _ in csv.DictReader(f)), count)
        finally:
            if folder.resolve().parent == test_root:
                shutil.rmtree(folder)

from datetime import date, timedelta
import unittest
from zoneinfo import ZoneInfo

from src.informs_program.mirasmart_load import abstract_url, scheduled_times, supplemental_abstract


class MiraSmartLoad(unittest.TestCase):
    def test_times_keep_the_local_conference_date_and_use_its_timezone(self):
        start, end = scheduled_times("8:00 AM - 8:18 AM", date(2026, 11, 1), ZoneInfo("America/Los_Angeles"))

        self.assertEqual(start.date(), date(2026, 11, 1))
        self.assertEqual(start.utcoffset(), timedelta(hours=-8))
        self.assertEqual(end - start, timedelta(minutes=18))

    def test_missing_and_zero_duration_times_remain_distinct(self):
        day = date(2026, 11, 1)
        zone = ZoneInfo("America/Los_Angeles")
        self.assertEqual(scheduled_times("", day, zone), (None, None))

        start, end = scheduled_times("8:00 AM - 8:00 AM", day, zone)
        self.assertEqual(start, end)
        self.assertIsNotNone(start)

    def test_print_abstract_uses_the_published_url(self):
        self.assertEqual(abstract_url(7171),
                         "https://submissions.mirasmart.com/InformsAnnual2026/ViewSubmissionFile.aspx?sbmID=7171&mode=html&validate=false")
        self.assertIsNone(abstract_url(None))

    def test_supplement_requires_a_strict_program_abstract_prefix(self):
        self.assertEqual(supplemental_abstract("An incomplete sen", "An incomplete sentence."),
                         "An incomplete sentence.")
        for original, detail in [("Original", "Original"), ("Original", "Different!"), (None, "Different!")]:
            with self.subTest(original=original, detail=detail), self.assertRaisesRegex(ValueError, "prefix"):
                supplemental_abstract(original, detail)

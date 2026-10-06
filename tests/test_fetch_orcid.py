import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from fetch_orcid import fetch_orcid_record, main, save_orcid_record


ORCID_ID = "0000-0002-3141-7859"


class FetchOrcidRecordTests(unittest.TestCase):
    def test_valid_id_fetches_entire_json_without_credentials(self):
        data = {"person": {"name": "김연구"}, "activities-summary": {}, "extra": None}
        response = Mock()
        response.json.return_value = data
        with patch("fetch_orcid.requests.get", return_value=response) as get:
            self.assertIs(fetch_orcid_record(ORCID_ID), data)
        get.assert_called_once_with(
            f"https://pub.orcid.org/v3.0/{ORCID_ID}/record",
            headers={"Accept": "application/vnd.orcid+json"},
            timeout=(5, 30),
        )
        response.raise_for_status.assert_called_once_with()

    def test_valid_x_checksum_is_accepted(self):
        with patch("fetch_orcid.requests.get") as get:
            fetch_orcid_record("0000-0002-1694-233X")
        get.assert_called_once()

    def test_invalid_id_is_rejected_before_network_access(self):
        for orcid_id in (
            "", "not-an-orcid", "0000000231417859", "0000-0002-3141-7858",
            "0000-0002-1694-233x", "../0000-0002-3141-7859",
            "００００-０００２-３１４１-７８５９",
        ):
            with self.subTest(orcid_id=orcid_id):
                with patch("fetch_orcid.requests.get") as get:
                    with self.assertRaises(ValueError):
                        fetch_orcid_record(orcid_id)
                get.assert_not_called()

    def test_http_failure_reports_id_and_status_without_parsing_json(self):
        for status in (404, 400, 401, 403, 429, 500, 503):
            with self.subTest(status=status):
                response = Mock(status_code=status)
                response.raise_for_status.side_effect = requests.HTTPError(response=response)
                with patch("fetch_orcid.requests.get", return_value=response):
                    with self.assertRaises(RuntimeError) as caught:
                        fetch_orcid_record(ORCID_ID)
                message = str(caught.exception)
                self.assertIn(ORCID_ID, message)
                self.assertIn(str(status), message)
                if status == 404:
                    self.assertIn("Record not found", message)
                response.json.assert_not_called()

    def test_connection_failure_reports_id_and_problem(self):
        with patch("fetch_orcid.requests.get", side_effect=requests.ConnectionError("offline")):
            with self.assertRaisesRegex(RuntimeError, f"{ORCID_ID}.*Connection error"):
                fetch_orcid_record(ORCID_ID)

    def test_timeout_reports_id_and_problem(self):
        for error in (requests.Timeout(), requests.ConnectTimeout(), requests.ReadTimeout()):
            with self.subTest(error=type(error).__name__):
                with patch("fetch_orcid.requests.get", side_effect=error):
                    with self.assertRaisesRegex(RuntimeError, f"{ORCID_ID}.*Timeout"):
                        fetch_orcid_record(ORCID_ID)

    def test_other_request_failure_reports_id_and_problem(self):
        with patch("fetch_orcid.requests.get", side_effect=requests.TooManyRedirects()):
            with self.assertRaisesRegex(RuntimeError, f"{ORCID_ID}.*Request error"):
                fetch_orcid_record(ORCID_ID)

    def test_invalid_json_reports_id_and_problem(self):
        response = Mock()
        response.json.side_effect = requests.exceptions.JSONDecodeError("Invalid JSON", "<html>", 0)
        with patch("fetch_orcid.requests.get", return_value=response):
            with self.assertRaisesRegex(RuntimeError, f"{ORCID_ID}.*JSON parsing error"):
                fetch_orcid_record(ORCID_ID)


class SaveOrcidRecordTests(unittest.TestCase):
    def test_save_creates_directory_and_preserves_nested_json_and_unicode(self):
        data = {
            "person": {"name": "김연구", "biography": None},
            "activities-summary": {"works": [{"title": "연구", "count": 3}]},
            "unknown-field": [True, False, 1.25],
        }
        with tempfile.TemporaryDirectory() as directory:
            output_dir = Path(directory) / "data" / "orcid" / "raw"
            saved = save_orcid_record(ORCID_ID, data, output_dir)
            self.assertEqual(saved, output_dir / f"{ORCID_ID}.json")
            text = saved.read_text(encoding="utf-8")
            self.assertEqual(json.loads(text), data)
            self.assertIn("김연구", text)
            self.assertIn('\n  "person": {', text)
            self.assertNotIn("\\u", text)

    def test_invalid_id_cannot_escape_output_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            output_dir = Path(directory) / "raw"
            with self.assertRaises(ValueError):
                save_orcid_record("../escaped", {}, output_dir)
            self.assertFalse(output_dir.exists())


class MainTests(unittest.TestCase):
    def test_success_prints_saved_path_and_returns_zero(self):
        data = {"person": {"name": "김연구"}}
        saved = Path("data/orcid/raw") / f"{ORCID_ID}.json"
        stdout = io.StringIO()
        with patch("fetch_orcid.fetch_orcid_record", return_value=data) as fetch:
            with patch("fetch_orcid.save_orcid_record", return_value=saved) as save:
                with contextlib.redirect_stdout(stdout):
                    self.assertEqual(main([ORCID_ID]), 0)
        fetch.assert_called_once_with(ORCID_ID)
        save.assert_called_once_with(ORCID_ID, data, Path("data/orcid/raw"))
        self.assertIn(f"Fetching ORCID record: {ORCID_ID}", stdout.getvalue())
        self.assertIn(f"Saved: data/orcid/raw/{ORCID_ID}.json", stdout.getvalue())

    def test_fetch_failure_prints_context_and_does_not_save(self):
        stderr = io.StringIO()
        with patch("fetch_orcid.fetch_orcid_record", side_effect=RuntimeError("Timeout")):
            with patch("fetch_orcid.save_orcid_record") as save:
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(stderr):
                    self.assertEqual(main([ORCID_ID]), 1)
        save.assert_not_called()
        self.assertIn(ORCID_ID, stderr.getvalue())
        self.assertIn("Timeout", stderr.getvalue())
        self.assertNotIn("Traceback", stderr.getvalue())

    def test_save_failure_prints_context_without_traceback(self):
        stderr = io.StringIO()
        with patch("fetch_orcid.fetch_orcid_record", return_value={}):
            with patch("fetch_orcid.save_orcid_record", side_effect=OSError("Permission denied")):
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(stderr):
                    self.assertEqual(main([ORCID_ID]), 1)
        self.assertIn(ORCID_ID, stderr.getvalue())
        self.assertIn("Permission denied", stderr.getvalue())
        self.assertNotIn("Traceback", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()

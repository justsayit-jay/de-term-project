import os
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from src.informs_program import __main__ as loader


class DatabaseSettings(unittest.TestCase):
    local_url = "postgresql://postgres@127.0.0.1:5432/informs_sample"

    def setUp(self):
        self.config = Mock(spec=Path)
        self.config.read_text.return_value = self.local_url + "\n"
        self.enterContext(patch.object(loader, "LOCAL_DATABASE_URL_FILE", self.config))
        self.enterContext(patch.dict(os.environ, clear=True))

    def test_saved_project_url_is_used_without_shell_settings(self):
        self.assertEqual(loader.database_url(), self.local_url)

    def test_explicit_database_url_overrides_the_project_url(self):
        os.environ["DATABASE_URL"] = "postgresql://other/database"

        self.assertEqual(loader.database_url(), os.environ["DATABASE_URL"])

    def test_explicit_libpq_target_overrides_the_project_url(self):
        os.environ["PGHOST"] = "localhost"
        os.environ["PGPORT"] = "55432"

        self.assertEqual(loader.database_url(), "")

    def test_project_without_local_settings_uses_libpq_defaults(self):
        self.config.read_text.side_effect = FileNotFoundError

        self.assertEqual(loader.database_url(), "")

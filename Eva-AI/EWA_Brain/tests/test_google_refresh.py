"""Odnowienie na Pi z przeniesionego tokena, bez przeglądarki i prawdziwego konta."""
from datetime import datetime, timedelta
import json
from pathlib import Path
import sys
import tempfile
from types import ModuleType
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from modules import google_calendar as calendar


class GoogleAuthError(Exception):
    pass


class RefreshError(GoogleAuthError):
    pass


class RefreshTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.token = Path(directory.name) / "token.json"
        self.token.write_text('{"fixture":"old"}')
        self.creds = Mock(valid=False, token="test-only")
        self.creds.to_json.return_value = '{"fixture":"updated"}'
        names = ("google", "google.auth", "google.auth.exceptions", "google.auth.transport",
                 "google.auth.transport.requests", "google.oauth2", "google.oauth2.credentials")
        modules = {name: ModuleType(name) for name in names}
        modules["google.auth.exceptions"].GoogleAuthError = GoogleAuthError
        modules["google.auth.exceptions"].RefreshError = RefreshError
        modules["google.auth.transport.requests"].Request = Mock()
        self.loader = Mock()
        self.loader.from_authorized_user_file.return_value = self.creds
        modules["google.oauth2.credentials"].Credentials = self.loader
        mocked = patch.dict(sys.modules, modules)
        mocked.start()
        self.addCleanup(mocked.stop)
        self.start = datetime(2026, 11, 29, tzinfo=calendar.ZONE)

    def load(self):
        return calendar.list_events(self.token, self.start, self.start + timedelta(days=1))

    def test_refresh_on_pi_persists_token_and_fetches_next_page(self):
        pages = [{"items": [], "nextPageToken": "next"}, {"items": [{"summary": "Test"}]}]
        with patch.object(calendar, "fetch_page", side_effect=pages) as get:
            self.assertEqual(self.load(), [{"summary": "Test"}])
        self.loader.from_authorized_user_file.assert_called_once_with(str(self.token))
        self.creds.refresh.assert_called_once()
        self.assertEqual(get.call_args.args[-1], "next")
        self.assertEqual(json.loads(self.token.read_text()), {"fixture": "updated"})

    def test_invalid_grant_preserves_file_and_asks_to_authorize_on_pc(self):
        self.creds.refresh.side_effect = RefreshError("invalid_grant")
        with patch.object(calendar, "fetch_page") as get, self.assertRaisesRegex(calendar.CalendarError, "ponownie na PC"):
            self.load()
        self.assertEqual(json.loads(self.token.read_text()), {"fixture": "old"})
        get.assert_not_called()

    def test_one_401_for_valid_token_refreshes_and_repeats_only_event_read(self):
        self.creds.valid = True
        unauthorized = HTTPError(calendar.EVENTS, 401, "bad token", {}, None)
        with patch.object(calendar, "fetch_page", side_effect=[unauthorized, {"items": []}]) as get:
            self.assertEqual(self.load(), [])
        self.assertEqual(get.call_count, 2)
        self.creds.refresh.assert_called_once()

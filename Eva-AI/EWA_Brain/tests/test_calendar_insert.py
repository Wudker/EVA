import io
import json
from unittest.mock import patch
import test_stage8
import unittest
from modules import google_calendar as cal

class CalendarWrites(unittest.TestCase):
    setUp = test_stage8.RoutingTests.setUp

    def test_voice_confirmation_posts_once(self):
        proposal = self.brain.handle("Dodaj do kalendarza Próba jutro o piętnastej", "pi3")
        self.assertIn("15:00", proposal["text"])
        def accept(req, timeout):
            event = json.loads(req.data)
            self.assertEqual(req.get_method(), "POST")
            self.assertEqual(event["summary"], "Próba")
            self.assertEqual(event["start"]["dateTime"], "2026-11-30T15:00:00+01:00")
            self.assertEqual(event["end"]["dateTime"], "2026-11-30T16:00:00+01:00")
            return io.BytesIO(json.dumps({"id":event["id"]}).encode())
        with patch.object(cal, "authorized_call", side_effect=lambda path, op: op("dummy")), patch.object(cal.urllib.request,"urlopen",side_effect=accept) as post:
            self.assertIn("Zapisałam",self.brain.handle("tak","pi3")["text"])
            post.assert_called_once()
            self.assertFalse(self.client.published)

    def test_cancel_and_invalid_hour(self):
        with patch.object(self.brain.calendar,"insert") as insert:
            self.assertIn("15:30", self.brain.handle("dodaj do kalendarza Test dziś o 15:30")["text"])
            self.assertIn("Anulowałam",self.brain.handle("nie")["text"])
            self.assertIn("przykład",self.brain.handle("dodaj do kalendarza Test jutro o 25:32")["text"])
            insert.assert_not_called()

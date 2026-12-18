"""Plan pobudki bez konta Google, sieci, brokera i GPIO."""
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta
from io import BytesIO, StringIO
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
import wake_alarm as alarm
from modules import morning_plan as morning
from modules.led_scenes import TOPIC
from modules.morning_plan import Plan, UTC, ZONE
from test_mqtt_lights import Client

DAY = date(2026, 12, 19)


def utc(text):
    return datetime.fromisoformat(text).astimezone(UTC)


SUN = utc("2026-12-19T07:52:00+01:00")
EVENT = utc("2026-12-19T07:30:00+01:00")
START = utc("2026-12-19T06:00:00+01:00")


def timed(text, **extra):
    return {"start": {"dateTime": text}, **extra}


def body(record):
    return BytesIO(json.dumps(record).encode())


class CalendarTests(unittest.TestCase):
    def test_strict_boundary_and_time_zones(self):
        for text, expected in [("2026-12-19T06:30:00Z", EVENT),
                               ("2026-12-19T06:52:00Z", None),
                               ("2026-12-19T07:53:00+01:00", None),
                               ("2026-12-18T21:59:00Z", None),
                               ("2026-12-18T23:30:00Z", utc("2026-12-19T00:30:00+01:00"))]:
            self.assertEqual(morning.event_start(timed(text), DAY, SUN), expected)

    def test_skips_previous_day_all_day_cancelled_location_and_declined(self):
        text = EVENT.isoformat()
        for item in [{"start": {"date": DAY.isoformat()}},
                     timed(text, status="cancelled"), timed(text, eventType="workingLocation"),
                     timed(text, attendees=[{"self": True, "responseStatus": "declined"}])]:
            self.assertIsNone(morning.event_start(item, DAY, SUN))
        other = timed(text, attendees=[{"self": False, "responseStatus": "declined"}])
        self.assertEqual(morning.event_start(other, DAY, SUN), EVENT)

    def test_more_than_six_all_day_items_and_recurring_calendar(self):
        pages = [body({"items": [{"start": {"date": DAY.isoformat()}}]*8, "nextPageToken": "abc"}),
                 body({"items": [timed(EVENT.isoformat()), timed(SUN.isoformat())]})]
        with patch.object(morning.google_calendar, "access", return_value=("demo", False)), \
                patch.object(morning, "urlopen", side_effect=pages) as fetch:
            self.assertEqual(morning.first_event(DAY, SUN), EVENT)
        url = fetch.call_args.args[0]
        self.assertEqual(url.get_header("Authorization"), "Bearer demo")
        params = parse_qs(urlsplit(url.full_url).query)
        self.assertEqual(params["pageToken"], ["abc"])
        self.assertEqual(params["timeMax"], [SUN.isoformat()])
        self.assertEqual(params["timeMin"], ["2026-12-19T00:00:00+01:00"])
        self.assertEqual(params["singleEvents"], ["true"])
        self.assertNotIn("summary", params["fields"][0])

    def test_empty_and_repeated_pages(self):
        with patch.object(morning.google_calendar, "access", return_value=("demo", False)), \
                patch.object(morning, "urlopen", side_effect=[
                    body({}), body({"nextPageToken": "a"}), body({"nextPageToken": "a"})]):
            self.assertIsNone(morning.first_event(DAY, SUN))
            with self.assertRaises(alarm.CalendarError):
                morning.first_event(DAY, SUN)

    def test_sunrise_from_weather_and_cache(self):
        reply = body({"daily": {"time": ["2026-12-19"], "sunrise": ["2026-12-19T07:52"]}})
        with patch.object(morning, "urlopen", return_value=reply) as get, \
                patch.object(morning, "first_event", return_value=EVENT):
            plan = morning.make_plan(DAY, START, None)
            self.assertEqual((plan.sun, plan.source), (SUN, "Open-Meteo"))
            self.assertEqual(morning.make_plan(DAY, START, plan).start, START)
            get.assert_called_once()
            self.assertIn("daily=sunrise", get.call_args.args[0].full_url)

    def test_weather_failure_and_bad_date_fall_back_locally(self):
        for reply in [OSError(), body({"daily": {"time": [], "sunrise": []}})]:
            with patch.object(morning, "urlopen", side_effect=[reply]):
                stamp, source = morning.sunrise(DAY)
                self.assertIn("NOAA", source)
                self.assertLess(abs(stamp - SUN), timedelta(minutes=5))
        self.assertEqual(morning.local_sunrise(date(2026, 6, 21)).astimezone(ZONE).hour, 4)

    def test_elapsed_90_minutes_across_both_dst_changes(self):
        for value, local_start in [("2026-03-29T04:00:00+02:00", "01:30 +0100"),
                                   ("2026-10-25T03:00:00+01:00", "02:30 +0200")]:
            event = utc(value)
            plan = Plan(event.date(), event + timedelta(hours=2), "test", event, event)
            self.assertEqual(plan.start.astimezone(ZONE).strftime("%H:%M %z"), local_start)
            self.assertEqual((event - plan.start).total_seconds(), 5400)


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "state.json"
        self.worker = alarm.Alarm(self.path)
        self.plan = Plan(DAY, SUN, "Open-Meteo", EVENT, START - timedelta(minutes=2))
        context = redirect_stdout(StringIO())
        context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)

    def tick(self, now):
        with patch.object(alarm, "now_utc", return_value=now):
            return self.worker.tick()

    def test_evening_refresh_and_cancellation(self):
        evening = utc("2026-12-18T20:00:00+01:00")
        initial = Plan(DAY, SUN, "Open-Meteo", EVENT, evening)
        cancelled = Plan(DAY, SUN, "Open-Meteo", None, START - timedelta(minutes=2))
        with patch.object(alarm, "make_plan", side_effect=[initial, cancelled]) as make, \
                patch.object(alarm, "send") as send:
            self.tick(evening - timedelta(seconds=1))
            make.assert_not_called()
            self.tick(evening)
            make.assert_called_once_with(DAY, evening, None)
            self.tick(START - timedelta(minutes=2))
            self.tick(START)
            self.assertIsNone(alarm.load(self.path).event)
            send.assert_not_called()

    def test_check_even_when_no_event_before_and_reschedule(self):
        self.worker.remember(Plan(DAY, SUN, "Open-Meteo", None, START-timedelta(minutes=20)))
        with patch.object(alarm, "make_plan", return_value=self.plan) as make:
            self.tick(START - timedelta(minutes=2))
            make.assert_called_once()
            self.assertEqual(self.worker.plan.start, START)

    def test_final_check_moved_event(self):
        before = START - timedelta(minutes=2)
        self.worker.remember(Plan(DAY, SUN, "Open-Meteo", EVENT, before - timedelta(minutes=4)))
        later = Plan(DAY, SUN, "Open-Meteo", EVENT + timedelta(minutes=10), before)
        with patch.object(alarm, "make_plan", return_value=later), patch.object(alarm, "send") as send:
            self.tick(before)
            self.tick(START)
            send.assert_not_called()
            self.assertEqual(self.worker.plan.start, START + timedelta(minutes=10))

    def test_midnight_and_daytime(self):
        event = utc("2026-12-19T00:30:00+01:00")
        plan = Plan(DAY, SUN, "Open-Meteo", event, event - timedelta(minutes=92))
        self.worker.remember(plan)
        self.assertEqual(alarm.target_day(plan.start), DAY)
        self.assertIsNone(alarm.target_day(utc("2026-12-18T11:00:00+01:00")))
        with patch.object(alarm, "send", return_value="confirmed") as send:
            self.tick(utc("2026-12-18T23:00:00+01:00"))
            self.tick(event)
            send.assert_called_once()

    def test_at_most_once_across_restart_and_no_ack(self):
        for outcome in ("confirmed", "sent_unconfirmed", "rejected"):
            self.worker.remember(self.plan)
            with patch.object(alarm, "send", return_value=outcome) as send:
                self.assertEqual(self.tick(START - timedelta(seconds=1)), 1)
                send.assert_not_called()
                self.tick(START)
                self.worker = alarm.Alarm(self.path)
                self.tick(START + timedelta(seconds=10))
                send.assert_called_once()
                self.assertEqual(self.worker.plan.result, outcome)
                self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_retry_offline_but_never_late(self):
        self.worker.remember(self.plan)
        with patch.object(alarm, "send", side_effect=["offline", "confirmed"]) as send:
            self.assertEqual(self.tick(START), 15)
            self.tick(START + timedelta(seconds=15))
            self.assertEqual(send.call_count, 2)
            self.worker.remember(self.plan)
            self.tick(START + timedelta(minutes=4))
            self.assertEqual(self.worker.plan.result, "missed")
            self.assertEqual(send.call_count, 2)

    def test_network_failure_uses_only_same_night(self):
        old = Plan(DAY, SUN, "Open-Meteo", EVENT, START - timedelta(hours=3))
        self.worker.remember(old)
        self.worker = alarm.Alarm(self.path)
        with patch.object(alarm, "make_plan", side_effect=OSError()), \
                patch.object(alarm, "send", return_value="confirmed") as send:
            self.tick(START - timedelta(seconds=90))
            self.tick(START)
            self.tick(START + timedelta(days=1))
            send.assert_called_once()
            self.assertIsNone(self.worker.plan)

    def test_preview_has_no_side_effects(self):
        with patch.object(alarm, "make_plan", return_value=self.plan), \
                patch.object(alarm, "save") as save, patch.object(alarm, "send") as send, \
                patch.object(sys, "argv", ["wake_alarm.py", "--preview"]):
            alarm.main()
            save.assert_not_called()
            send.assert_not_called()


class SceneTests(unittest.TestCase):
    def test_bed_only_single_message_ack_and_autonomous_shutdown(self):
        client = Client()
        def publish(topic, payload, **options):
            item = json.loads(payload)
            self.assertEqual(topic, TOPIC + "/set")
            self.assertEqual(options, {"qos": 0, "retain": False})
            self.assertLess(len(payload), 2048)
            client.published.append(item)
            client.message(TOPIC + "/ack", json.dumps({"id": item["id"], "ok": True}), False)
            return SimpleNamespace(rc=0)
        client.publish = publish
        with patch.object(alarm, "read_config", return_value={"host": "test"}), \
                patch("modules.smartroom.mqtt_client", return_value=client):
            self.assertEqual(alarm.send(), "confirmed")
        self.assertEqual(len(client.published), 1)
        for data, ramp, hold in [(client.published[0], 1800, 600), (morning.scene(True), 30, 10)]:
            self.assertEqual((data["target"], data["effect"], data["on_finish"]), ("bed", "sequence", "off"))
            keys = data["keyframes"]
            self.assertLessEqual(len(keys), 16)
            self.assertEqual([k[0] for k in keys], sorted(set(k[0] for k in keys)))
            self.assertEqual(keys[0][0::2], [0, 0])
            self.assertEqual(keys[-2], [ramp, "FFF1D6", 100])
            self.assertEqual(keys[-1], [ramp + hold, "FFF1D6", 100])
            self.assertEqual(data["duration_s"], keys[-1][0])

"""Polecenia etapu 8 przechodzą przez zwykłą metodę Brain.handle i symulowany ESP32."""
import json
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
from urllib.error import URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from modules.brain import Brain
from modules.google_calendar import GoogleCalendar, CalendarError
from modules.google_token import save_token
from modules.memory_manager import db_connect, recent
from modules.smartroom import DEFAULT_CATALOG, MQTTLights
from modules.topic_catalog import TopicCatalog
from modules.weather import Weather, ZONE
from test_mqtt_lights import Client


class RoutingTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        projects = self.root / "projects.json"
        projects.write_text('{"schema_version":1,"projects":[]}')
        self.client = Client()
        self.lights = MQTTLights({"host": "test"}, self.client, timeout=0.002)
        self.model = Mock(side_effect=AssertionError("Nieoczekiwane wywołanie Ollamy"))
        self.now = datetime(2026, 11, 29, 20, tzinfo=ZONE)
        self.clock = Mock(return_value=1000)
        self.forecast = Mock(return_value={
            "current": {"time": "2026-11-29T19:45", "temperature_2m": 0.2, "weather_code": 3},
            "daily": {"time": ["2026-11-29", "2026-11-30", "2026-12-01"], "temperature_2m_min": [-2, 2, 4],
                      "temperature_2m_max": [2, 8, 11], "weather_code": [3, 61, 1],
                      "precipitation_probability_max": [0, 80, None]}})
        self.weather = Weather(self.forecast, self.clock, lambda: self.now)
        self.events = Mock(return_value=[])
        calendar = GoogleCalendar(authorized=True, fetch=self.events, now=lambda: self.now)
        self.brain = Brain(projects, self.root / "conversation.db", self.model, self.lights,
                           weather=self.weather, calendar=calendar)

    def test_color_range_and_all_seven_effects_use_their_individual_topics(self):
        for utterance, prefix, payload in [
            ("Ustaw kolor przy łóżku na niebieski", "led_bed/color", "0000FF"),
            ("ustaw kolor przy łóżku na #FcBc01", "led_bed/color", "FCBC01"),
            ("ustaw okres oddychania na dwie sekundy", "led_bed/breath_period_s", "2"),
            ("ustaw okres oddychania na zero sekund", "led_bed/breath_period_s", "0"),
            *[(f"Włącz efekt {alias} na półce", f"led_shelf/effect/{wire}", "1") for wire, alias in
              (("comet", "komety"), ("rainbow", "tęczy"), ("reactor_gate", "bramy reaktora"),
               ("arc_reactor", "reaktora łukowego"), ("repulsor_charge", "ładowania repulsora"),
               ("suit_boot", "startu zbroi"), ("breath", "oddechu"))],
        ]:
            with self.subTest(utterance=utterance):
                self.assertEqual(self.brain.handle(utterance)["device_status"], "confirmed")
                self.assertEqual(self.client.published[-1], (f"smartroom/workshop/{prefix}/set", payload,
                                                            {"qos": 0, "retain": False}))
        self.model.assert_not_called()

    def test_reported_states_and_playlist_membership_are_distinct(self):
        entry = DEFAULT_CATALOG.entries["shelf_current"]
        self.client.message(entry["state"], "arc_reactor")
        self.assertIn("arc reactor", self.brain.handle("Jaki efekt jest teraz na półce?")["text"])
        self.assertIn("online", self.brain.handle("czy sterownik LED jest online")["text"])
        self.assertEqual(self.brain.handle("odczytaj kolor przy łóżku")["device_status"], "unknown")
        self.assertFalse(self.client.published)
        self.client.acknowledge = False
        result = self.brain.handle("wyłącz efekt komety na półce")
        self.assertEqual(result["device_status"], "sent_unconfirmed")

    def test_invalid_values_read_only_targets_and_future_actions_do_not_publish(self):
        for text in ("ustaw kolor przy łóżku na abcxyz", "ustaw okres oddychania na jedenaście sekund",
                     "ustaw aktualny efekt na tęczę", "włącz efekt tęczy na półce jutro",
                     "nie włącz efektu tęczy na półce", "ustaw kolor na półce na czerwony za godzinę"):
            with self.subTest(text=text):
                self.assertIn(self.brain.handle(text)["type"], ("clarify", "answer"))
        self.assertFalse(self.client.published)

    def test_catalog_from_another_repo_with_independent_sensor(self):
        data = json.loads(DEFAULT_CATALOG.path.read_text())
        data["entries"]["panel_v"] = {"name": "Napięcie panelu", "aliases": ["napięcie MPPT"], "type": "number",
                                       "min": 0, "max": 30, "unit": "V", "state": "fixture/solar/voltage"}
        data["entries"]["lamp"] = {"name": "Lampka biurka", "aliases": ["lampkę biurka"], "type": "switch",
                                   "set": "fixture/desk/set", "state": "fixture/desk/state"}
        file = self.root / "config" / "mqtt_topics.json"
        file.parent.mkdir()
        file.write_text(json.dumps(data))
        with patch.dict("os.environ", {"EVA_MQTT_CATALOG": str(self.root)}):
            catalog = TopicCatalog()
            self.assertEqual(catalog.path, file)
            client = Client()
            self.brain.lights = MQTTLights({"host": "dummy"}, client, .002, catalog)
            self.brain.catalog = catalog
        client.message(DEFAULT_CATALOG.entries["controller"]["state"], "offline")
        client.message("fixture/solar/voltage", "3.28")
        self.assertIn("3.28 V", self.brain.handle("odczytaj napięcie MPPT")["text"])
        self.assertIn("tylko odczyt", self.brain.handle("ustaw napięcie panelu na 9")["text"])
        self.assertEqual(self.brain.handle("włącz lampkę biurka")["device_status"], "confirmed")
        self.assertEqual(len(client.published), 1)
        self.assertIn("fixture/solar/voltage", {t for t, _ in client.topics})

    def test_bad_catalog_identifies_duplicates_and_forbids_wildcards(self):
        for entry in ({"name": "Kolor przy łóżku", "type": "switch", "state": "a/state"},
                      {"name": "Próba", "type": "switch", "state": "a/+"},
                      {"name": "Próba", "type": "switch", "state": DEFAULT_CATALOG.entries["bed_color"]["state"]}):
            data = json.loads(DEFAULT_CATALOG.path.read_text())
            data["entries"]["test"] = entry
            path = self.root / "mqtt_topics.json"
            path.write_text(json.dumps(data))
            with self.subTest(entry=entry), self.assertRaises(ValueError):
                TopicCatalog(path)

    def test_weather_uses_one_request_for_current_and_tomorrow(self):
        for text, expected in [("Jaka jest pogoda we Wrocławiu?", "0 °C"),
                               ("Czy jutro będzie padać?", "80 procent"),
                               ("Jaka pogoda pojutrze?", "11 °C")]:
            result = self.brain.handle(text)
            self.assertEqual(result["source"], "weather")
            self.assertIn(expected, result["text"])
        self.forecast.assert_called_once_with()
        self.assertFalse(self.client.published)

    def test_failed_or_old_forecast_cannot_be_spoken_as_live(self):
        self.assertEqual(self.brain.handle("jaka jest pogoda w Gdańsku")["type"], "clarify")
        self.forecast.assert_not_called()
        self.brain.handle("pogoda")
        self.clock.return_value += 601
        self.forecast.side_effect = URLError("offline")
        self.assertFalse(self.brain.handle("jaka pogoda jutro")["available"])
        self.forecast.side_effect = None
        self.now += timedelta(days=1)
        self.assertFalse(self.brain.handle("jaka pogoda teraz")["available"])

    def test_calendar_reports_local_day_and_all_day_entries_without_saving_titles(self):
        self.now = datetime(2026, 3, 28, 21, tzinfo=ZONE)
        self.events.return_value = [
            {"start": {"date": "2026-03-29"}, "summary": "Całodniowe zajęcia"},
            {"start": {"dateTime": "2026-03-29T09:00:00Z"}, "summary": "Prywatne spotkanie"}]
        result = self.brain.handle("Co mam jutro w kalendarzu?")
        self.assertIn("Cały dzień, Całodniowe zajęcia", result["text"])
        self.assertIn("11:00, Prywatne spotkanie", result["text"])
        begin, end = self.events.call_args.args[1:]
        self.assertEqual(begin.isoformat(), "2026-03-29T00:00:00+01:00")
        self.assertEqual(end.isoformat(), "2026-03-30T00:00:00+02:00")
        with closing(db_connect(self.brain.db_path)) as db:
            self.assertNotIn("Prywatne spotkanie", str(recent(db, "ewa-main")))

    def test_calendar_separates_empty_denied_and_unreachable(self):
        self.assertIn("pusty", self.brain.handle("kalendarz na dzisiaj")["text"])
        self.events.side_effect = CalendarError("Zgoda Google wygasła.")
        self.assertFalse(self.brain.handle("kalendarz na jutro")["available"])
        self.brain.calendar.authorized = False
        self.events.reset_mock()
        self.assertIn("klucz API", self.brain.handle("co mam dzisiaj w kalendarzu")["text"])
        self.events.assert_not_called()

    def test_followup_brightness_uses_last_color_target_until_change_of_subject(self):
        self.brain.handle("Ustaw kolor przy łóżku na niebieski")
        self.assertEqual(self.brain.handle("trochę ciemniej")["device_status"], "confirmed")
        self.assertTrue(self.client.published[-1][0].endswith("/led_bed/brightness/set"))
        self.brain.handle("Jaka pogoda?")
        self.assertEqual(self.brain.handle("trochę ciemniej")["type"], "clarify")

    def test_local_command_finishes_while_model_is_warming(self):
        entered, release, done = threading.Event(), threading.Event(), threading.Event()
        def warm(*args):
            entered.set()
            release.wait(3)
        self.brain.model_client = warm
        thread = threading.Thread(target=self.brain.warmup)
        thread.start()
        self.assertTrue(entered.wait(1))
        result = []
        def command():
            result.append(self.brain.handle("Ile to dwa plus dwa?"))
            done.set()
        local = threading.Thread(target=command)
        local.start()
        try:
            self.assertTrue(done.wait(1))
        finally:
            release.set()
            thread.join(2)
            local.join(2)
        self.assertEqual(result[0]["source"], "calculator")

    def test_rotated_token_is_saved_atomically_in_private_file(self):
        path = self.root / "private" / "token.json"
        save_token(path, '{"test": 1}')
        save_token(path, '{"test": 2}')
        self.assertEqual(json.loads(path.read_text()), {"test": 2})
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(list(path.parent.iterdir()), [path])

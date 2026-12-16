"""E.W.A. 2.1 w zwykłej ścieżce Brain → MQTT, bez dostępu do urządzeń."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from modules.brain import Brain
from modules.google_calendar import GoogleCalendar, calendar_day
from modules.light_commands import parse_command
from modules.smartroom import MQTTLights
from modules.topic_catalog import DEFAULT_FILE, TopicCatalog
from test_mqtt_lights import Client


class VoiceAndTopics(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.main = self.root / "mqtt_topics.json"
        self.main.write_bytes(DEFAULT_FILE.read_bytes())
        self.extra = self.main.with_name("mqtt_extra.local.json")
        self.projects = self.root / "projects.json"
        self.projects.write_text('{"schema_version":1,"projects":[]}')
        self.model = Mock(side_effect=AssertionError("Ta fraza nie wymaga modelu"))
        self.calendar = GoogleCalendar(authorized=True, fetch=Mock(return_value=[]))
        self.start()

    def start(self):
        self.catalog = TopicCatalog(self.main)
        self.client = Client()
        self.mqtt = MQTTLights({"host": "test"}, self.client, timeout=.002, catalog=self.catalog)
        self.addCleanup(self.mqtt.close)
        self.brain = Brain(self.projects, self.root / "db", self.model, self.mqtt, calendar=self.calendar)

    def test_calendar_variants_preserve_the_day(self):
        for text, day in (("co ma w kalendzrzu", 0), ("Co ma dzisiaj w kalendarzu?", 0),
                          ("co ma jutro w kalendrzu", 1), ("co mam w kalendazru na pojutrze", 2),
                          ("sprawdź kalendraz jutro", 1)):
            with self.subTest(text=text):
                self.assertEqual(calendar_day(text), day)
                self.assertEqual(self.brain.handle(text)["source"], "calendar")
        self.assertEqual(self.calendar.fetch.call_count, 5)
        self.assertFalse(self.client.published)

    def test_calendar_does_not_infer_dates_people_or_writes(self):
        for text in ("Co ma Ania w kalendarzu", "Co ma w kalendarzu w maju", "Kalendarz jutro i pojutrze",
                     "nie sprawdzaj kalendzrza", "dodaj do kalendarza zakup w piątek", "co ma w kaloryferze"):
            self.assertIsNone(calendar_day(text), text)

    def test_noise_and_strips(self):
        for phrase in ("zgaś wszyskie świata", "zgaś wszystkie światła", "wyłącz wszytskie światła",
                       "Czy możesz zgasić wszyskie świata?"):
            self.brain.handle("Włącz wszystkie światła")
            self.client.published.clear()
            result = self.brain.handle(phrase)
            self.assertEqual(result["device_status"], "confirmed")
            self.assertEqual({(t, v) for t, v, _ in self.client.published},
                             {(self.catalog.entries[k]["set"], "0") for k in ("bed_power", "shelf_power")})
            self.assertEqual(len(self.client.published), 2)
        self.assertIsNone(parse_command("zgaś świata"))

    def test_no_accidental_writes_from_bad_recognition(self):
        self.model.side_effect = None
        self.model.return_value = {"type": "answer", "text": "Test", "light_action": "power",
                                   "light_target": "all", "light_value": "1"}
        for text in ("dlaczego zgaś wszystkie światła", "nie zgaś wszyskie świata",
                     "co by było gdybyś zgasiła wszystkie światła", "wyłącz wszyskie świata jutro",
                     "włącz wszystkie światła poza półką", "ustaw kolor przy łóżku na RGB 256 0 0",
                     "ustaw kolor przy łóżku i na półce na biały", "ustaw półkę na niebiesko jutro",
                     "wyłącz efekt tęczy za trzy minuty", "ustaw kolor przy łóżku na niebieski i zgaś półkę"):
            with self.subTest(text=text):
                self.brain.handle(text)
                self.assertFalse(self.client.published)

    def test_explicit_colour_only_writes_one_topic(self):
        for text, value in (("ustaw kolor tylko na pasku LED łóżka na czerwony", "FF0000"),
                            ("ustaw niebieski kolor tylko na pasku LED łóżka", "0000FF"),
                            ("zmień kolor pod łóżkiem na #1fA122", "1FA122"),
                            ("ustaw pasek LED przy łóżku na RGB 16 32 64", "102040"),
                            ("ustaw tylko pasek pod łóżkiem na zielono", "00FF00"),
                            ("ustaw na pasku LED łóżka kolor żółty", "FFFF00"),
                            ("ustaw na pasku LED łóżka niebieski kolor", "0000FF"),
                            ("ustaw kolor na żółto tylko na pasku LED łóżka", "FFFF00"),
                            ("ustaw ciepły biały tylko na pasku LED przy łóżku", "FFD6A3"),
                            ("ustaw kolor łóżka na RGB sto dwa, zero, sto", "660064")):
            with self.subTest(text=text):
                self.client.published.clear()
                self.assertEqual(self.brain.handle(text)["device_status"], "confirmed")
                self.assertEqual(self.client.published, [("smartroom/workshop/led_bed/color/set", value,
                                                          {"retain": False, "qos": 0})])
        self.assertIn("660064", self.brain.handle("Jaki kolor ma pasek przy łóżku?")["text"])
        self.assertEqual(len(self.client.published), 1)

    def test_raw_and_percentage_are_distinct(self):
        self.client.message(self.catalog.entries["bed_brightness"]["state"], "120")
        for phrase, want in (("ustaw jasność paska LED przy łóżku na 50 procent", "128"),
                             ("ustaw jasność przy łóżku na 50 z 255", "50"),
                             ("ustaw jasność na pasku przy łóżku na 255 z 255", "255"),
                             ("ustaw jasność przy łóżku na zero z 255", "0")):
            self.brain.handle(phrase)
            self.assertEqual(self.client.published[-1][1], want)
        count = len(self.client.published)
        for text in ("ustaw jasność przy łóżku na 256 z 255", "ustaw jasność przy łóżku na 120 procent"):
            self.assertEqual(self.brain.handle(text)["type"], "clarify")
        self.assertEqual(len(self.client.published), count)

    def test_catalog_completeness_and_read_only_status(self):
        self.assertEqual(len(self.catalog.states), 24)
        self.assertEqual(len([v for v in self.catalog.entries.values() if 'set' in v]), 18)
        for entry in self.catalog.entries.values():
            key = self.catalog.states[entry["state"]]
            v = {"button": "0", "switch": "1", "level": "150", "rgb": "CC3300", "integer": "90" if key == "lamp_angle" else "3",
                 "enum": "online" if "online" in entry.get("values", {}) else "RGB" if key.endswith("_order") else "rainbow"}[entry["type"]]
            self.client.message(entry["state"], v)
            with self.subTest(key=key):
                self.assertEqual(self.brain.handle("odczytaj " + entry["name"])["device_status"],
                                 "unknown" if entry["type"] == "button" else "reported")
        self.assertFalse(self.client.published)

    def test_last_effect_is_protected_when_all_other_states_are_known(self):
        for key in self.catalog.groups["shelf_effects"]:
            self.client.message(self.catalog.entries[key]["state"], int(key == "shelf_breath"))
        self.assertEqual(self.brain.handle("wyłącz efekt oddychania na półce")["device_status"], "rejected")
        self.assertFalse(self.client.published)
        self.brain.handle("włącz kometę")
        self.assertEqual(self.brain.handle("wyłącz efekt oddychania na półce")["device_status"], "confirmed")

    def test_optional_second_controller_is_not_part_of_all(self):
        self.extra.write_bytes(DEFAULT_FILE.with_name("mqtt_scheme.example.json").read_bytes())
        self.start()
        self.assertEqual(len(self.catalog.states), 26)
        self.brain.handle("włącz wszystkie światła")
        self.assertEqual(len(self.client.published), 2)
        for phrase, topic in (("włącz główne światło", "main_light"),
                              ("włącz dodatkowy pasek LED", "led_strip")):
            self.assertEqual(self.brain.handle(phrase)["device_status"], "confirmed")
            self.assertEqual(self.client.published[-1][0], "smartroom/workshop/" + topic + "/set")

    def test_json_controls_payloads_devices_and_groups(self):
        self.extra.write_text(json.dumps({"version": 1, "entries": {
            "desk": {"name": "Lampka dodatkowa", "aliases": ["lampkę dodatkową"], "type": "switch",
                     "set": "other/desk/set", "state": "other/desk/state", "payloads": {"0": "OFF", "1": "ON"},
                     "light_target": "desk", "light_role": "power"},
            "sensor": {"name": "Temperatura pokoju", "type": "number", "unit": "°C",
                       "min": -20, "max": 80, "state": "other/temp"}
        }}))
        self.start()
        self.assertEqual(self.brain.handle("włącz lampkę dodatkową")["device_status"], "confirmed")
        self.assertEqual(self.client.published[-1][:2], ("other/desk/set", "ON"))
        self.brain.handle("zgaś wszystkie światła")
        self.assertEqual(self.client.published[-1][:2], ("other/desk/set", "OFF"))
        self.client.message("other/temp", "22.5")
        self.assertIn("22.5 °C", self.brain.handle("odczytaj temperatura pokoju")["text"])
        self.assertIn("tylko odczyt", self.brain.handle("ustaw temperatura pokoju na 8")["text"])

    def test_conflicting_local_file_is_rejected(self):
        for data in ('{"version":1,"entries":{"duplicate":{},"duplicate":{}}}',
                     '{"version":1,"entries":{"bed_power":{}}}',
                     '{"version":1,"entries":{"x":{"name":"x","type":"switch","state":"test/#"}}}',
                     '{"version":1,"entries":{"x":{"name":"x","type":"switch","state":"test",'
                     '"payloads":{"1":"X","0":"X"}}}}'):
            self.extra.write_text(data)
            with self.assertRaises(ValueError):
                TopicCatalog(self.main)


if __name__ == "__main__":
    unittest.main()


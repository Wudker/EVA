"""Brain → catalog → MQTT: momentary servo button, separate from LED power."""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from modules.brain import Brain
from modules.smartroom import AVAILABILITY, MQTTLights
from modules.topic_catalog import DEFAULT_FILE, TopicCatalog, decode_value, encode_value
from test_mqtt_lights import Client

SET = "smartroom/workshop/lamp/set"
STATE = "smartroom/workshop/lamp/state"
KEY = "desk_lamp_button"


class ServoClient(Client):
    def __init__(self, mode="complete"):
        super().__init__()
        self.mode = mode

    def loop_start(self):
        super().loop_start()
        self.message(STATE, 0)

    def publish(self, topic, value, **kwargs):
        if topic != SET:
            return super().publish(topic, value, **kwargs)
        self.published.append((topic, value, kwargs))
        if self.mode == "exception":
            raise OSError("simulated network error")
        if self.mode == "failure":
            return SimpleNamespace(rc=1)
        if self.mode == "reset_only":
            self.message(STATE, 0, False)
        elif self.mode != "silent":
            self.message(STATE, 1, self.mode == "retained")
            if self.mode == "disconnect":
                self.on_disconnect(self, None)
            elif self.mode == "reconnect":
                self.on_disconnect(self, None)
                self.loop_start()
                self.message(STATE, 1, False)
                self.message(STATE, 0, False)
            elif self.mode != "started":
                self.message(STATE, 0, self.mode == "retained")
        return SimpleNamespace(rc=0)


class DeskLampTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        projects = self.root / "projects.json"
        projects.write_text('{"schema_version":1,"projects":[]}')
        self.catalog = TopicCatalog(DEFAULT_FILE)
        self.client = ServoClient()
        self.mqtt = MQTTLights({"host": "test"}, self.client, .002, self.catalog)
        self.addCleanup(self.mqtt.close)
        self.model = Mock(side_effect=AssertionError("Lamp commands must not call the LLM"))
        self.brain = Brain(projects, self.root / "history.db", self.model, self.mqtt)

    def press(self):
        return self.brain.handle("Przełącz lampkę na biurku")

    def test_voice_aliases_and_polite_infinitives_use_one_impulse(self):
        for text in ("Przełącz lampkę na biurku", "przełącz lampkę biurkową",
                     "przełącz mi lampkę na biurku", "przełącz lampkę",
                     "przełącz światło na biurku", "naciśnij przycisk lampki na biurku",
                     "wciśnij przycisk lampki biurkowej", "Czy możesz przełączyć lampkę biurkową?",
                     "Ewa, proszę naciśnij przycisk lampki na biurku"):
            with self.subTest(text=text):
                self.client.published.clear()
                result = self.brain.handle(text)
                self.assertEqual(result["device_status"], "confirmed")
                self.assertEqual(self.client.published, [(SET, "1", {"qos": 0, "retain": False})])
                self.assertIn("cykl naciśnięcia", result["text"])
        self.model.assert_not_called()

    def test_two_separate_commands_execute_twice_even_when_idle_state_is_zero(self):
        self.press()
        self.press()
        self.assertEqual(len(self.client.published), 2)

    def test_fast_start_and_return_are_both_recorded(self):
        result = self.press()
        self.assertEqual(self.mqtt.states[STATE][0], 0)
        self.assertEqual(result["device_status"], "confirmed")

    def test_on_off_requests_do_not_guess_lamp_power(self):
        for verb in ("włącz", "wyłącz", "zapal", "zgaś", "zaświeć", "odpal"):
            with self.subTest(verb=verb):
                result = self.brain.handle(verb + " lampkę na biurku")
                self.assertEqual(result["type"], "clarify")
                self.assertIn("przełącz", result["text"])
        self.assertFalse(self.client.published)

    def test_power_questions_are_unknown_even_if_servo_has_reported_zero(self):
        for text in ("Czy lampka na biurku świeci?", "Czy świeci lampka biurkowa?",
                     "czy lampka jest włączona", "czy lampka jest wyłączona",
                     "sprawdź stan lampki na biurku", "odczytaj lampka na biurku"):
            with self.subTest(text=text):
                result = self.brain.handle(text)
                self.assertEqual(result["device_status"], "unknown")
                self.assertIn("Nie znam stanu światła", result["text"])
        self.assertFalse(self.client.published)

    def test_negated_future_combined_and_conditional_commands_do_not_publish(self):
        for text in ("nie przełącz lampki na biurku", "przełącz lampkę na biurku jutro",
                     "przełącz lampkę na biurku za minutę", "przełącz lampkę na biurku o 17",
                     "przełącz lampkę na biurku i zgaś półkę", "przełącz lampkę na biurku dwa razy",
                     "gdybyś przełączyła lampkę na biurku", "jak przełączyć lampkę na biurku"):
            with self.subTest(text=text):
                # Non-command explanations may reach the model; it cannot execute a button.
                self.model.side_effect = None
                self.model.return_value = {"type": "answer", "text": "Opis działania."}
                self.brain.handle(text)
                self.assertFalse(self.client.published)

    def test_group_commands_only_control_led_circuits(self):
        self.brain.handle("włącz wszystkie światła")
        self.brain.handle("wyłącz wszystkie światła")
        self.assertEqual(len(self.client.published), 4)
        self.assertNotIn(SET, [p[0] for p in self.client.published])
        self.assertNotIn("desk", self.catalog.roles)

    def test_led_controller_offline_does_not_block_independent_servo(self):
        self.client.message(AVAILABILITY, "offline")
        self.assertEqual(self.press()["device_status"], "confirmed")

    def test_busy_servo_is_not_sent_a_second_impulse(self):
        self.client.message(STATE, 1)
        self.assertEqual(self.press()["device_status"], "busy")
        self.assertFalse(self.client.published)
        self.client.message(STATE, 0, False)
        self.assertEqual(self.press()["device_status"], "confirmed")

    def test_start_without_return_is_not_complete_and_blocks_next_press(self):
        self.client.mode = "started"
        self.assertEqual(self.press()["device_status"], "started")
        self.assertEqual(self.press()["device_status"], "busy")
        self.assertEqual(len(self.client.published), 1)

    def test_silence_does_not_retry_or_claim_success(self):
        self.client.mode = "silent"
        self.assertEqual(self.press()["device_status"], "sent_unconfirmed")
        self.assertEqual(len(self.client.published), 1)

    def test_retained_edges_are_not_fresh_confirmation(self):
        self.client.mode = "retained"
        self.assertEqual(self.press()["device_status"], "sent_unconfirmed")
        self.assertEqual(len(self.client.published), 1)

    def test_reset_without_start_is_not_confirmation(self):
        self.client.mode = "reset_only"
        self.assertEqual(self.press()["device_status"], "sent_unconfirmed")

    def test_disconnect_and_new_session_invalidate_confirmation(self):
        for mode in ("disconnect", "reconnect"):
            with self.subTest(mode=mode):
                self.client.loop_start()
                self.client.published.clear()
                self.client.mode = mode
                self.assertEqual(self.press()["device_status"], "sent_unconfirmed")
                self.assertEqual(len(self.client.published), 1)

    def test_network_errors_do_not_retry(self):
        for mode in ("failure", "exception"):
            with self.subTest(mode=mode):
                self.client.mode = mode
                self.client.published.clear()
                if mode == "exception":
                    with self.assertLogs(level="ERROR"):
                        result = self.press()
                else:
                    result = self.press()
                self.assertEqual(result["device_status"], "failed")
                self.assertEqual(len(self.client.published), 1)

    def test_disconnected_broker_prevents_publish(self):
        self.mqtt.on_disconnect(self.client, None)
        self.assertEqual(self.press()["device_status"], "disconnected")
        self.assertFalse(self.client.published)

    def test_raw_write_only_accepts_integer_one(self):
        for value in (0, True, False, "1", 2, -1, None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.mqtt.execute({"action": "write", "key": KEY, "value": value})
        self.assertFalse(self.client.published)
        self.assertEqual(self.brain.handle("ustaw lampkę na biurku na 1")["device_status"], "confirmed")
        self.assertEqual(self.brain.handle("ustaw lampkę na biurku na 0")["type"], "clarify")
        self.assertEqual(len(self.client.published), 1)

    def test_catalog_button_cannot_be_a_power_role_or_read_only(self):
        for change in ({"light_target": "desk"}, {"set": None}, {"payloads": {"0": "OFF", "1": "ON"}}):
            data = json.loads(DEFAULT_FILE.read_text())
            data["entries"][KEY].update(change)
            file = self.root / "mqtt_topics.json"
            file.write_text(json.dumps(data))
            with self.subTest(change=change), self.assertRaises(ValueError):
                TopicCatalog(file)

    def test_button_wire_contract(self):
        entry = self.catalog.entries[KEY]
        self.assertEqual(decode_value(entry, "0"), 0)
        self.assertEqual(decode_value(entry, "1"), 1)
        self.assertEqual(encode_value(entry, 1), "1")
        for value in ("ON", "OFF", "10", "", " 1"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                decode_value(entry, value)


if __name__ == "__main__":
    unittest.main()

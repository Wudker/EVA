"""Regresje zmiany tematu po sterowaniu LED i po restarcie klienta głosowego."""
from contextlib import closing
from datetime import timedelta
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import Mock, patch

import test_stage8
from modules.brain import Brain, call_light_ollama
from modules import brain as brain_module
from modules.google_calendar import CalendarError, calendar_day
from modules.memory_manager import db_connect, get_pending, recent, save_turn, set_pending


class DialogueRoutingTests(unittest.TestCase):
    setUp = test_stage8.RoutingTests.setUp

    def pending(self, session="pi3"):
        with closing(db_connect(self.brain.db_path)) as db:
            return get_pending(db, session)

    def test_entire_transcribed_log(self):
        self.events.return_value = [{"summary": "Warsztat", "start": {"dateTime": "2026-11-29T15:00:00+01:00"}}]
        lines = [
            ("pi3", "pięć wszystkie światła", "mqtt", 0),
            ("pi3", "zaświeć wszystkie światła", "mqtt", 0),
            ("pi3", "co dzisiaj muszę zrobić", "calendar", 1),
            ("pi3", "panie przewodniczący", "dialogue", 1),
            ("pi3", "w dzisiejszych planach", "calendar", 2),
            ("pi3", "nie chodzi mi o kalendarz", "calendar", 2),
            ("pi3", "jeśli chodzi mi o światła tylko o kalendarz co dzisiaj jest do zrobienia", "calendar", 3),
            ("restart", "co jest dzisiaj do zrobienia sprawdź kalendarz", "calendar", 4),
            ("restart", "chodzi mi o kalendarz", "calendar", 5),
            ("restart", "chodzi mi o okrężne dzisiaj", "dialogue", 5),
        ]
        with patch.object(self.brain.calendar, "insert") as insert:
            for i, (session, line, source, reads) in enumerate(lines):
                with self.subTest(line=line):
                    reply = self.brain.handle(line, session)
                    self.assertEqual(reply["source"], source)
                    self.assertEqual(self.events.call_count, reads)
                    self.assertEqual(len(self.client.published), 0 if i == 0 else 2)
                    if source == "calendar" and reply["type"] == "answer":
                        self.assertIn("Warsztat", reply["text"])
                    self.assertNotIn("Interpretacja polecenia", reply["text"])
            insert.assert_not_called()
        self.assertIsNone(self.pending())
        self.model.assert_not_called()

    def test_read_only_after_real_confirmation_and_only_once(self):
        with patch.object(self.brain.calendar, "insert") as insert:
            self.brain.handle("Ustaw jasność na półce", "pi3")
            question = self.brain.handle("nie chodzi mi o kalendarz na jutro", "pi3")
            self.assertIn("jutro", question["text"])
            self.events.assert_not_called()
            self.assertEqual(self.pending()[1]["tool"], "calendar_read")
            self.brain.handle("tak", "inny")
            self.events.assert_not_called()
            answer = self.brain.handle("tak", "pi3")
            self.assertIn("Jutro", answer["text"])
            self.events.assert_called_once()
            self.assertEqual(self.events.call_args.args[1].date(), self.now.date() + timedelta(days=1))
            self.brain.handle("tak", "pi3")
            self.events.assert_called_once()
            insert.assert_not_called()
        self.assertFalse(self.client.published)
        self.model.assert_not_called()

    def test_ambiguity_can_be_rejected_timed_out_repeated_or_replaced(self):
        original = "nie chodzi mi o kalendarz"
        for answer in ("nie", original, "nowy temat", "nie sprawdzaj kalendarza"):
            self.brain.handle(original, "pi3")
            self.assertEqual(self.brain.handle(answer, "pi3")["type"], "answer")
            self.assertIsNone(self.pending())
        with patch.object(brain_module.time, "time", return_value=100):
            self.brain.handle(original, "pi3")
        with patch.object(brain_module.time, "time", return_value=200):
            self.assertIn("wygasło", self.brain.handle("tak", "pi3")["text"])
        self.events.assert_not_called()
        self.brain.handle(original, "pi3")
        self.assertEqual(self.brain.handle("nie, chodzi mi o kalendarz", "pi3")["source"], "calendar")
        self.events.assert_called_once()
        self.assertIsNone(self.pending())

    def test_calendar_read_ignores_old_alias_prompt_and_does_not_confirm_a_write(self):
        with patch.object(self.brain.calendar, "insert") as insert:
            self.brain.handle("Dodaj trening jutro o 10", "pi3")
            self.brain.handle("co dzisiaj muszę zrobić", "pi3")
            self.brain.handle("tak", "pi3")
            insert.assert_not_called()
        with closing(db_connect(self.brain.db_path)) as db:
            set_pending(db, "pi3", "clarification", {"project_id": "", "interpretation": "Światła",
                                                       "original": "stara wypowiedź"})
            save_turn(db, "pi3", "stara wypowiedź", "Czy chodzi ci o światła?")
        self.brain.handle("chodzi mi o kalendarz", "pi3")
        self.assertIsNone(self.pending())
        self.events.return_value = []
        self.events.side_effect = CalendarError("Wygasła zgoda Google.")
        response = self.brain.handle("co jest dzisiaj do zrobienia sprawdź kalendarz", "pi3")
        self.assertFalse(response["available"])
        self.assertIn("Google", response["text"])
        self.model.assert_not_called()

    def test_unrelated_chat_has_neither_led_rules_nor_previous_tool_turns(self):
        self.brain.handle("Zapal wszystkie światła", "pi3")
        self.model.side_effect = None
        self.model.return_value = {"type": "answer", "text": "Odpowiedź o tranzystorze."}
        self.brain.handle("Jak działa tranzystor?", "pi3")
        history, _, _, note = self.model.call_args.args
        self.assertEqual(history, [])
        self.assertNotIn("LED", note)
        with closing(db_connect(self.brain.db_path)) as db:
            self.assertIn("Zapal wszystkie światła", str(recent(db, "pi3")))
        self.assertIsNone(self.brain._light_target("pi3"))
        self.brain.handle("Do czego służy jego bramka?", "pi3")
        self.assertIn("tranzystorze", str(self.model.call_args.args[0]))
        self.model.return_value = {"type": "answer", "text": "Stan światła.", "light_action": "status",
                                   "light_target": "all", "light_value": ""}
        with patch.object(self.brain.lights, "execute") as execute:
            self.assertEqual(self.brain.handle("Opowiedz coś o robotyce", "pi3")["source"], "dialogue")
            execute.assert_not_called()

    def test_reset_preserves_project_facts_the_audit_and_other_sessions(self):
        with closing(db_connect(self.brain.db_path)) as db:
            save_turn(db, "pi3", "Stare pytanie", "Stara odpowiedź.")
            save_turn(db, "inna", "Inne pytanie", "Inna odpowiedź.")
        self.brain.handle("Włącz światło", "pi3")
        projects = self.brain.store.projects_path.read_bytes()
        reply = self.brain.handle("Ewa, zacznijmy od nowa", "pi3")
        self.assertEqual(reply["source"], "dialogue")
        self.assertIsNone(self.pending())
        self.assertEqual(self.brain.store.projects_path.read_bytes(), projects)
        with closing(db_connect(self.brain.db_path)) as db:
            self.assertEqual(recent(db, "pi3", active_topic=True), [])
            self.assertIn("Stare pytanie", str(recent(db, "pi3")))
            self.assertIn("Inne pytanie", str(recent(db, "inna", active_topic=True)))
        self.assertFalse(self.client.published)
        self.model.assert_not_called()

    def test_legacy_database_and_restarted_brain_honor_topic_boundaries(self):
        legacy = Path(self.root) / "older.db"
        with sqlite3.connect(legacy) as db:
            db.executescript("""CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT,session_id TEXT,
                role TEXT,content TEXT,created_at TEXT DEFAULT CURRENT_TIMESTAMP);""")
            save_turn(db, "stala", "Światła?", "Czy chodzi o światła?")
        def reboot():
            return Brain(self.brain.store.projects_path, legacy, self.model, self.lights, calendar=self.brain.calendar)
        reboot().handle("chodzi mi o kalendarz", "stala")
        self.model.side_effect = None
        self.model.return_value = {"type": "answer", "text": "Inny temat."}
        reboot().handle("Jak działa żyroskop?", "stala")
        self.assertEqual(self.model.call_args.args[0], [])
        with closing(db_connect(legacy)) as db:
            self.assertIn("Światła?", str(recent(db, "stala")))

    def test_repeated_model_question_exits_instead_of_prompting_again(self):
        self.model.side_effect = None
        self.model.return_value = {"type": "answer", "text": "Czy chodzi ci o zalecenia do rozmowy?"}
        self.brain.handle("Porozmawiajmy o wystąpieniu.", "pi3")
        self.model.return_value = {"type": "clarify", "text": "Czy chodzi Ci o zalecenia do rozmowy? Możesz doprecyzować?"}
        reply = self.brain.handle("Mam na myśli dyskusję.", "pi3")
        self.assertEqual(reply["source"], "dialogue")
        self.assertNotIn("zalecenia", reply["text"])
        self.assertIsNone(self.pending())
        self.model.return_value = {"type": "answer", "text": "Kolejny temat."}
        self.brain.handle("Co oznacza PWM?", "pi3")
        self.assertEqual(self.model.call_args.args[0], [])

    def test_led_classifier_without_action_never_speaks_internal_placeholder(self):
        self.brain.light_client = call_light_ollama
        raw = {"message": {"content": '{"action":"none","target":"","value":"","confirm":false}'}}
        with patch.object(brain_module, "make_request_json", return_value=raw):
            result = self.brain.handle("Czy światła świecą mocniej?", "pi3")
        self.assertEqual(result["source"], "mqtt")
        self.assertNotIn("Interpretacja", result["text"])
        self.assertFalse(self.client.published)
        self.assertIsNone(self.pending())

    def test_plan_questions_have_a_day_and_advice_or_other_services_do_not_become_a_calendar_read(self):
        for text, day in (("Co jutro muszę zrobić?", 1), ("W pojutrzejszych planach", 2),
                          ("Co jest w dzisiejszym kalendarzu?", 0), ("Co mnie dziś czeka?", 0),
                          ("Sprawdź kalendarz, co mam do zrobienia jutro?", 1)):
            with self.subTest(text=text):
                self.assertEqual(calendar_day(text), day)
        for text in ("Co powinienem zrobić z zasilaczem dzisiaj?", "Czy kupić kalendarz na jutro?",
                     "Jak działa Kalendarz Google?", "Sprawdź ostatni commit w EVA",
                     "Dodaj do kalendarza projekt Solarbank jutro o ósmej", "Jaka jutro pogoda?",
                     "Nie, jutro", "jutro", "Nie sprawdzaj kalendarza", "Czy światło jest włączone?",
                     "Jak wygląda plan projektu na jutro?", "Co dzisiaj i jutro muszę zrobić?"):
            with self.subTest(text=text):
                self.assertIsNone(calendar_day(text))

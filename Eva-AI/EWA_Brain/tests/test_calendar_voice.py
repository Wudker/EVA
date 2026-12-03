"""Zegar, tytuł i czas trwania muszą przeżyć pełny przebieg propozycja → potwierdzenie."""
from contextlib import closing
from datetime import datetime
import unittest
from unittest.mock import Mock, patch

import test_stage8
from modules.google_calendar import ZONE
from modules.memory_manager import db_connect, get_pending


class CalendarVoiceTests(unittest.TestCase):
    setUp = test_stage8.RoutingTests.setUp

    def pending(self, session="pi3"):
        with closing(db_connect(self.brain.db_path)) as db:
            return get_pending(db, session)

    def test_free_order_training_only_written_on_confirmation(self):
        self.brain.calendar.extract = Mock(side_effect=AssertionError("Szybka ścieżka"))
        with patch.object(self.brain.calendar, "insert", return_value="Zapisałam trening.") as insert:
            answer = self.brain.handle(
                "Dodaj wydarzenie na jutro o nazwie trening trwające 8 godzin, zaczynające się o 10 rano", "pi3")
            self.assertIn("od 10:00 do 18:00", answer["text"])
            self.assertIn("od dziesiątej do osiemnastej", answer["speech_text"])
            insert.assert_not_called()
            draft = self.pending()[1]["event"]
            self.assertEqual(draft["summary"], "trening")
            self.assertEqual(draft["start"]["dateTime"], "2026-11-30T10:00:00+01:00")
            self.assertEqual(draft["end"]["dateTime"], "2026-11-30T18:00:00+01:00")
            self.assertIsNone(self.pending("inny"))
            self.brain.handle("tak", "pi3")
            insert.assert_called_once_with(draft)
            self.assertIsNone(self.pending())

    def test_color_and_default_duration(self):
        for title, color in (("Kolos z fizyki", "11"), ("Zaliczenie", "11"), ("Praca", "10"),
                             ("Projekt Solarbank", "5"), ("MPPT", "5")):
            with self.subTest(title=title):
                result = self.brain.handle(f"Dodaj {title} jutro o 15:30", "pi3")
                event = self.pending()[1]["event"]
                self.assertEqual(event["colorId"], color)
                self.assertEqual(event["summary"], title)
                self.assertEqual(event["end"]["dateTime"], "2026-11-30T16:30:00+01:00")
                self.assertNotIn("kolor", result["speech_text"])
                self.brain.handle("nie", "pi3")
                self.assertIsNone(self.pending())
        event = self.brain.calendar.propose("Dodaj trening jutro o 7")["event"]
        self.assertIn(event["colorId"], {"1", "2", "3", "4", "6", "7", "9"})

    def test_spoken_durations_and_bounds(self):
        for utterance, name, start, end in (
            ("Wpisz mi do kalendarza pracę w piątek od 7 do 15", "pracę", "07:00", "15:00"),
            ("Zaplanuj jutro o piętnastej trzydzieści spotkanie z Olą na półtorej godziny",
             "spotkanie z Olą", "15:30", "17:00"),
            ("Dodaj Test Ewy jutro o 10 rano na dwie i pół godziny", "Test Ewy", "10:00", "12:30"),
            ("Dodaj Test Ewy jutro o 10 na godzinę i trzydzieści minut", "Test Ewy", "10:00", "11:30"),
            ("Zapisz do kalendarza trening 5 grudnia o szóstej wieczorem przez kwadrans", "trening", "18:00", "18:15"),
            ("Jutro mam trening o dziesiątej rano. Wpisz to do kalendarza.", "trening", "10:00", "11:00"),
            ("Ewa, dodaj E.W.A. 2.0 jutro o 8.05 na 45 minut", "E.W.A. 2.0", "08:05", "08:50"),
            ("Zaplanuj trening jutro o 9 na 1,5 godziny", "trening", "09:00", "10:30"),
            ("Zaplanuj trening za dwa dni wpół do ósmej wieczorem", "trening", "19:30", "20:30"),
            ("Dodaj próbę za tydzień w południe na 1.5 godziny", "próbę", "12:00", "13:30"),
        ):
            with self.subTest(utterance=utterance):
                result = self.brain.calendar.propose(utterance)
                self.assertIn("event", result)
                event = result["event"]
                self.assertEqual(event["summary"], name)
                self.assertEqual(event["start"]["dateTime"][11:16], start)
                self.assertEqual(event["end"]["dateTime"][11:16], end)

    def test_bad_or_conflicting_times_cannot_be_confirmed(self):
        with patch.object(self.brain.calendar, "insert") as insert:
            for text in ("Trening jutro o 25:12", "Test jutro o 7 i o 9", "Test dziś jutro o 8",
                         "Test 31.02.2027 o 10", "Test dziś od 10 do 18 przez godzinę",
                         "Test jutro o 9 przez zero minut", "Test jutro o 9 na kilka godzin",
                         "Test jutro o 9 codziennie", "Test jutro o 9 na -2 godziny"):
                with self.subTest(text=text):
                    self.brain.handle("Dodaj do kalendarza " + text, "pi3")
                    self.assertIsNone(self.pending())
            insert.assert_not_called()

    def test_midnight_and_daylight_saving(self):
        result = self.brain.calendar.propose("Dodaj próbę jutro o 23:30 na 2 godziny")
        self.assertIn("2026-12-01T01:30", result["event"]["end"]["dateTime"])
        self.assertIn("01.12", result["speech_text"])
        self.now = datetime(2026, 3, 28, 18, tzinfo=ZONE)
        self.assertNotIn("event", self.brain.calendar.propose("Dodaj próbę jutro o 2:30"))
        event = self.brain.calendar.propose("Dodaj próbę jutro o 1:30 na 2 godziny")["event"]
        self.assertEqual(event["end"]["dateTime"], "2026-03-29T04:30:00+02:00")
        self.now = datetime(2026, 10, 24, 18, tzinfo=ZONE)
        self.assertNotIn("event", self.brain.calendar.propose("Dodaj próbę jutro o 2:30"))

    def test_model_extracts_existing_span_and_cannot_change_local_time(self):
        command = "Chciałbym, żebyś wpisała mi do kalendarza Trening sekcji, start jutro o ósmej na dwie godziny"
        fields = {"title": "trening sekcji", "day": "jutro", "start": "ósmej", "end": "", "duration": "dwie godziny"}
        self.brain.calendar.extract = Mock(return_value=fields)
        draft = self.brain.calendar.propose(command)["event"]
        self.brain.calendar.extract.assert_called_once_with(command)
        self.assertEqual(draft["summary"], "Trening sekcji")
        self.assertIn("T10:00", draft["end"]["dateTime"])
        self.brain.calendar.extract.return_value = dict(fields, title="Fikcyjne zebranie")
        self.assertNotIn("event", self.brain.calendar.propose(command))

    def test_expiration_and_switching_to_github_drop_the_write(self):
        with patch.object(self.brain.calendar, "insert") as insert:
            with patch("modules.brain.time.time", return_value=1000):
                self.brain.handle("Dodaj trening jutro o 10", "pi3")
            with patch("modules.brain.time.time", return_value=1100):
                self.assertIn("wygasło", self.brain.handle("tak", "pi3")["text"])
            self.brain.handle("Dodaj trening jutro o 10", "pi3")
            self.brain.handle("Zrób commit na GitHubie", "pi3")
            self.assertIsNone(self.pending())
            insert.assert_not_called()

    def test_calendar_list_has_separate_display_and_speech(self):
        self.events.return_value = [{"start": {"dateTime": "2026-11-30T07:00:00+01:00"}, "summary": "Praca"}]
        result = self.brain.handle("Co mam na jutro w kalendarzu?")
        self.assertIn("07:00, Praca", result["text"])
        self.assertIn("O siódmej, Praca", result["speech_text"])

    def test_december_transcripts_produce_confirmable_local_drafts(self):
        self.now = datetime(2026, 12, 3, 18, tzinfo=ZONE)
        self.brain.calendar.extract = Mock(side_effect=AssertionError("Lokalny parser"))
        phrases = (
            "dodaj proszę wydarzenie jutro od godziny osiemnastej do końca dnia ona z jej piwo",
            "dodaj wydarzenie na jutro od godziny osiemnastej do końca dnia okazji piwo",
            "dodaj wydarzenie na jutro o nazwie piwo od godziny osiemnastej do końca dnia",
            "dwa domy wydarzenie na jutro o nazwie piwo od godziny osiemnastej trwającej sześć godzin",
            "dodaj wydarzenie na jutro ona z nazwie piwo od godziny osiemnastej trwający sześć godzin",
            "wydarzenie na jutro o nazwie piwo od 18:00 do końca dnia",
        )
        with patch.object(self.brain.calendar, "insert") as insert:
            for phrase in phrases:
                with self.subTest(phrase=phrase):
                    self.brain.handle(phrase, "pi3")
                    event = self.pending()[1]["event"]
                    self.assertEqual(event["summary"], "piwo")
                    self.assertEqual(event["start"]["dateTime"], "2026-12-04T18:00:00+01:00")
                    self.assertEqual(event["end"]["dateTime"], "2026-12-05T00:00:00+01:00")
            insert.assert_not_called()

    def test_correction_is_read_back_before_one_write(self):
        self.brain.handle("Dodaj Piwo jutro od 18 do końca dnia", "pi3")
        old = self.pending()[1]["event"]
        with patch.object(self.brain.calendar, "insert", return_value="Zapisano") as insert:
            self.brain.handle("zatem piwo jutro osiemnasty", "pi3")
            self.assertEqual(old, self.pending()[1]["event"])
            self.brain.handle("tak płeć brutto wydarzenie ale niech trwa do końca dnia czyli dwudziestej trzeciej", "pi3")
            new = self.pending()[1]["event"]
            for field in ("summary", "id", "colorId", "start"):
                self.assertEqual(new[field], old[field])
            self.assertEqual(new["end"]["dateTime"], "2026-11-30T23:00:00+01:00")
            insert.assert_not_called()
            self.brain.handle("tak", "pi3")
            insert.assert_called_once_with(new)
            self.assertIsNone(self.pending())

    def test_next_midnight_survives_dst_and_explicit_hour_wins(self):
        for day in (datetime(2026, 3, 29, tzinfo=ZONE), datetime(2026, 10, 25, tzinfo=ZONE)):
            self.now = day
            event = self.brain.calendar.propose("Dodaj dyżur dzisiaj od 00:00 do końca dnia")["event"]
            self.assertNotEqual(event["start"]["dateTime"][-6:], event["end"]["dateTime"][-6:])
            self.assertIn("T00:00:00", event["end"]["dateTime"])
        for phrase in ("do końca dnia, czyli do 23:00", "dogodzi dwudziestej trzeciej"):
            event = self.brain.calendar.propose(f"Dodaj dyżur jutro od 18 {phrase}")["event"]
            self.assertIn("T23:00:00", event["end"]["dateTime"])
        self.assertNotIn("event", self.brain.calendar.propose("Dodaj dyżur jutro od 18 do końca dnia przez godzinę"))

    def test_partial_draft_accepts_only_missing_details(self):
        with patch.object(self.brain.calendar, "insert") as insert:
            self.assertIn("nazwać", self.brain.handle("Dodaj wydarzenie jutro od 18 do końca dnia", "pi3")["text"])
            self.assertIn("nazwać", self.brain.handle("tak", "pi3")["text"])
            self.assertIsNone(self.pending("inna"))
            self.brain.handle("Piwo z ekipą", "pi3")
            event = self.pending()[1]["event"]
            self.assertEqual(event["summary"], "Piwo z ekipą")
            self.assertIn("2026-12-01T00:00", event["end"]["dateTime"])
            self.brain.handle("dobry wydarzenie dzisiaj od godziny dwudziestej wierzyć dzieci do dwudziestej drugiej trzydzieści o nazwie ewa", "pi3")
            self.assertEqual(self.pending()[1]["draft"]["missing"], "start")
            self.brain.handle("dwudziesta pierwsza", "pi3")
            event = self.pending()[1]["event"]
            self.assertIn("T21:00", event["start"]["dateTime"])
            self.assertIn("T22:30", event["end"]["dateTime"])
            self.brain.handle("nie", "pi3")
            insert.assert_not_called()

    def test_cancellation_topic_switch_and_clipped_duration(self):
        for cancel in ("olej wydarzenie na jutro", "nie dodaj proszę wydarzenie na jutro"):
            self.brain.handle("Dodaj próbę jutro o 18", "pi3")
            self.brain.handle(cancel, "pi3")
            self.assertIsNone(self.pending())
        self.assertIn("długo", self.brain.handle("Dodaj próbę jutro o 18 trwający", "pi3")["text"])
        self.brain.handle("dwie godziny", "pi3")
        self.assertIn("T20:00", self.pending()[1]["event"]["end"]["dateTime"])
        self.brain.handle("Dodaj wydarzenie jutro od 18", "pi3")
        self.brain.handle("jaka będzie jutro pogoda", "pi3")
        self.assertIsNone(self.pending())

    def test_title_after_duration_with_asr_fillers(self):
        proposal = self.brain.calendar.propose(
            "dodaj wydarzenie dzisiaj od godziny dwudziestej drugiej ręce dwie godziny okazję Młody Loki")
        self.assertEqual(proposal["event"]["summary"], "Młody Loki")
        self.assertIn("T00:00", proposal["event"]["end"]["dateTime"])

    def test_incomplete_event_tracks_multiple_answers_across_midnight(self):
        self.now = datetime(2026, 12, 3, 23, 59, tzinfo=ZONE)
        self.brain.handle("Dodaj wydarzenie jutro o 18 trwające", "pi3")
        self.now = datetime(2026, 12, 4, 0, 0, tzinfo=ZONE)
        self.assertIn("długo", self.brain.handle("Piwo", "pi3")["text"])
        self.brain.handle("do końca dnia", "pi3")
        event = self.pending()[1]["event"]
        self.assertIn("2026-12-04T18:00", event["start"]["dateTime"])
        self.assertIn("2026-12-05T00:00", event["end"]["dateTime"])

"""Oba wyzwalacze używają jednego strumienia. Żądanie do Pi 5 jest pojedyncze."""
import contextlib
import io
import importlib.util
import json
import os
from pathlib import Path
import socket
import sys
import threading
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pi5_start
import voice_client
import wake_input as wake


class WakeTests(unittest.TestCase):
    def reader(self, data=b"", text=False):
        r, w = os.pipe()
        reader = os.fdopen(r, "r" if text else "rb")
        writer = os.fdopen(w, "wb", buffering=0)
        self.addCleanup(reader.close)
        self.addCleanup(writer.close)
        if data:
            writer.write(data)
        return reader, writer

    def test_both_triggers_racing_start_one_manual_recording(self):
        audio, _ = self.reader(b"ab" * 40)
        keyboard, _ = self.reader(b"\n", True)
        detector = Mock()
        with patch.object(wake, "RATE", 40):
            pcm, voice = wake.wait_for_question(audio, io.BytesIO(), detector, 1, keyboard, Mock())
        self.assertFalse(voice)
        self.assertEqual(pcm, b"ab" * 40)
        detector.feed.assert_not_called()

    def test_wake_keeps_start_of_command_from_same_stream(self):
        audio, writer = self.reader(b"12345678")
        keyboard, _ = self.reader(text=True)
        def detect(chunk):
            self.assertEqual(chunk, b"12345678")
            writer.write(b"abcdefgh")
            return chunk[-4:]
        with patch.object(wake, "RATE", 6):
            pcm, voice = wake.wait_for_question(audio, io.BytesIO(), Mock(feed=detect), 1, keyboard, Mock())
        self.assertTrue(voice)
        self.assertEqual(pcm, b"5678abcdefgh")

    def test_quit_does_not_wait_for_microphone_and_eof_reports_alsa(self):
        audio, writer = self.reader()
        keyboard, _ = self.reader(b"q\n", True)
        detector = Mock()
        self.assertIsNone(wake.wait_for_question(audio, io.BytesIO(), detector, 8, keyboard, Mock()))
        writer.close()
        keyboard, _ = self.reader(text=True)
        with self.assertRaisesRegex(wake.WakeError, "wrong device"):
            wake.wait_for_question(audio, io.BytesIO(b"wrong device"), detector, 8, keyboard, Mock())

    def test_word_boundary_and_end_timestamp_preserve_only_the_command(self):
        rec = Mock()
        rec.AcceptWaveform.return_value = False
        rec.PartialResult.side_effect = [
            json.dumps({"partial": "drzewa"}),
            json.dumps({"partial": "ewa", "partial_result": [{"word": "ewa", "end": 0.15, "conf": 0.97}]})]
        model = Mock()
        model.vosk_model_find_word.return_value = 1
        factory = Mock(return_value=rec)
        detector = wake.WakeDetector(model, factory)
        self.assertIsNone(detector.feed(b"a" * wake.BLOCK))
        self.assertEqual(detector.feed(b"b" * wake.BLOCK), b"b" * (wake.BLOCK // 2))
        self.assertEqual(json.loads(factory.call_args.args[2]), ["ewa", "[unk]"])
        self.assertEqual(wake.without_wake("Ewa, włącz półkę"), "włącz półkę")
        self.assertEqual(wake.without_wake("drzewa przy drodze"), "drzewa przy drodze")

    def test_quiet_unknown_or_single_unstable_partial_is_not_a_trigger(self):
        rec = Mock()
        rec.AcceptWaveform.return_value = False
        rec.PartialResult.side_effect = [json.dumps({"partial": p}) for p in ("[unk]", "ewa", "", "ewa", "ewa")]
        detector = wake.WakeDetector(None, Mock(return_value=rec))
        for _ in range(4):
            self.assertIsNone(detector.feed(b"ab"))
        self.assertIsNotNone(detector.feed(b"cd"))

    def test_microphone_is_closed_before_chat_and_tts_then_rearms(self):
        state = {"open": False}
        @contextlib.contextmanager
        def mic(_device):
            self.assertFalse(state["open"])
            state["open"] = True
            try:
                yield None, None
            finally:
                state["open"] = False
        def reply(text, _args):
            self.assertFalse(state["open"])
            self.assertEqual(text, "pogoda")
            return True
        factory = Mock()
        with patch.object(wake, "microphone", mic), patch.object(wake, "WakeDetector"), \
             patch.object(wake, "wait_for_question", side_effect=[(b"pcm", True), None]) as wait, \
             patch.object(voice_client, "transcribe_blocks", return_value="ewa pogoda"), \
             patch.object(voice_client, "load_vosk", return_value=(None, factory)) as load, \
             patch.object(voice_client.shutil, "which", return_value="/bin/arecord"), \
             patch.object(voice_client, "handle_text", side_effect=reply) as handle, \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(voice_client.main(["--stt-only", "--wake-word"]), 0)
        self.assertEqual(wait.call_count, 2)
        handle.assert_called_once()
        load.assert_called_once()

    def test_wake_word_on_its_own_is_not_sent_to_chat(self):
        with patch.object(voice_client, "capture_question", return_value=(b"pcm", True)), \
             patch.object(voice_client, "transcribe_blocks", return_value="ewa"), \
             patch.object(voice_client, "check_server", return_value={}), \
             patch.object(voice_client, "load_vosk", return_value=(None, None)), \
             patch.object(voice_client.shutil, "which", return_value="arecord"), \
             patch.object(voice_client, "ask_brain") as ask, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(voice_client.main(["--wake-word", "--once"]), 1)
        ask.assert_not_called()

    def test_failure_releases_process_and_manual_mode_is_still_available(self):
        process = Mock()
        process.poll.return_value = None
        with patch.object(wake.subprocess, "Popen", return_value=process), self.assertRaises(KeyboardInterrupt):
            with wake.microphone("default"):
                raise KeyboardInterrupt()
        process.terminate.assert_called_once()
        process.stdout.close.assert_called_once()
        with patch.object(voice_client, "capture_question", side_effect=wake.WakeError("brak gramatyki")), \
             patch.object(voice_client, "load_vosk", return_value=(None, None)), \
             patch.object(voice_client.shutil, "which", return_value="arecord"), \
             patch("builtins.input", return_value="q") as manual, \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(voice_client.main(["--wake-word", "--stt-only"]), 0)
        manual.assert_called_once()


class LauncherTests(unittest.TestCase):
    def test_demo_defaults_allow_silent_text_or_enter_only(self):
        path = voice_client.ROOT.parents[1] / "Ewa_demo.py"
        spec = importlib.util.spec_from_file_location("ewa_demo_launcher_test", path)
        launcher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(launcher)
        for extra, speak, wake_enabled in (([], True, True), (["--no-speak", "--text", "pogoda"], False, True),
                                           (["--no-wake-word"], True, False)):
            with (self.subTest(extra=extra), patch.object(sys, "argv", [str(path), *extra]),
                  patch.object(Path, "is_file", return_value=True), patch.object(launcher.os, "execv") as run):
                launcher.main()
                self.assertEqual(Path(run.call_args.args[1][1]), voice_client.ROOT / "voice_client.py")
                args = voice_client.parse_args(run.call_args.args[1][2:])
                self.assertEqual((args.speak, args.wake_word), (speak, wake_enabled))
                self.assertTrue(args.start_pi5)


class ServiceTests(unittest.TestCase):
    def test_ready_services_only_receive_health_probes(self):
        with patch.object(pi5_start, "health", side_effect=lambda url, expected: {"status": expected}), \
             patch.object(pi5_start.socket, "create_connection") as trigger:
            ready = pi5_start.start_services("http://unit:8000", "http://unit:8001")
        self.assertEqual(set(ready), {"Brain", "Piper"})
        trigger.assert_not_called()

    def test_one_usb_connection_starts_missing_services_and_waits_for_readiness(self):
        triggered = threading.Event()
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            listener.settimeout(2)
            def listen():
                with listener.accept()[0]:
                    triggered.set()
            thread = threading.Thread(target=listen, daemon=True)
            thread.start()
            def probe(url, status):
                if status == "ok" or triggered.is_set():
                    return {"status": status}
                return None
            with patch.object(pi5_start, "health", side_effect=probe), \
                 patch.object(pi5_start, "TRIGGER_PORT", listener.getsockname()[1]), \
                 contextlib.redirect_stdout(io.StringIO()):
                result = pi5_start.start_services("http://127.0.0.1:8000", "http://127.0.0.1:8001", timeout=4)
            thread.join(timeout=2)
        self.assertTrue(triggered.is_set())
        self.assertEqual(result["Piper"]["status"], "ready")

    def test_expired_startup_deadline_names_unavailable_service(self):
        with patch.object(pi5_start, "health", return_value=None), \
             contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(pi5_start.StartupError, "Brain"):
            pi5_start.start_services("http://127.0.0.1", timeout=0)

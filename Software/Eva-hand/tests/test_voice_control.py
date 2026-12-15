"""Local control API and real child-process lifecycle; no microphones or Pi 5."""
import http.client
import contextlib
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import voice_control as control
import voice_status
import wake_input


class VoiceControlTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        child = self.root / "child.py"
        child.write_text('''import json, os, signal, time
fd = int(os.environ["EWA_VOICE_STATUS_FD"])
def report(state):
    os.write(fd, (json.dumps({"state": state})+"\\n").encode())
def listen(*args):
    report("recording")
signal.signal(signal.SIGUSR1, listen)
signal.signal(signal.SIGINT, lambda *_: exit(0))
report("waiting")
while True: time.sleep(.02)
''')
        self.controller = control.Controller([sys.executable, str(child)])
        self.addCleanup(self.controller.close)

    def wait_state(self, state):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if self.controller.status()["state"] == state:
                return
            time.sleep(.01)
        self.fail(self.controller.status())

    def test_service_starts_without_microphone_and_repeated_start_is_idempotent(self):
        self.assertEqual(self.controller.status()["state"], "off")
        self.assertEqual(self.controller.listen()[0], 409)
        self.assertEqual(self.controller.start()[0], 202)
        pid = self.controller.process.pid
        self.wait_state("waiting")
        self.assertEqual(self.controller.start()[0], 200)
        self.assertEqual(self.controller.process.pid, pid)
        self.assertTrue(self.controller.status()["can_listen"])

    def test_listen_signal_and_busy_rejection_then_stop_and_restart(self):
        self.controller.start()
        self.wait_state("waiting")
        self.assertEqual(self.controller.listen()[0], 202)
        self.assertEqual(self.controller.listen()[0], 409)
        self.wait_state("recording")
        self.assertEqual(self.controller.stop()[0], 202)
        self.wait_state("off")
        self.assertFalse(self.controller.status()["running"])
        self.controller.start()
        self.wait_state("waiting")

    def test_unexpected_child_failure_is_visible_without_auto_restart(self):
        self.controller.start()
        self.wait_state("waiting")
        os.kill(self.controller.process.pid, signal.SIGKILL)
        self.wait_state("error")
        self.assertFalse(self.controller.status()["running"])
        self.assertTrue(self.controller.status()["error"])

    def test_missing_executable_reports_failure(self):
        self.controller.command = [str(self.root / "missing")]
        self.assertEqual(self.controller.start()[0], 503)
        self.assertFalse(self.controller.status()["running"])

    def test_http_only_allows_fixed_actions(self):
        httpd = control.server(self.controller, 0)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        def request(method, path, body=None, headers=None):
            conn = http.client.HTTPConnection(*httpd.server_address, timeout=2)
            conn.request(method, path, body, headers or {})
            reply = conn.getresponse()
            result = reply.status, json.loads(reply.read())
            conn.close()
            return result
        self.assertEqual(request("GET", "/control")[1]["state"], "off")
        self.assertEqual(request("GET", "/elsewhere")[0], 404)
        self.assertEqual(request("POST", "/control", '{}')[0], 403)
        headers = {"Content-Type":"application/json", "X-EWA":"panel"}
        for data in ({"action":"shell"}, {"action":"start", "command":"bad"}, [], {"action":[]}, None):
            self.assertEqual(request("POST", "/control", json.dumps(data), headers)[0], 400)
        self.assertEqual(request("POST", "/control", '{"action":"start"}', headers)[0], 202)
        self.wait_state("waiting")
        self.assertEqual(request("POST", "/control", '{"action":"listen"}', headers)[0], 202)
        self.wait_state("recording")
        self.assertEqual(request("POST", "/control", '{"action":"listen"}', headers)[0], 409)
        self.assertEqual(request("POST", "/control", '{"action":"stop"}', headers)[0], 202)
        self.wait_state("off")

    def test_status_pipe_and_one_shot_trigger(self):
        read_fd, write_fd = os.pipe()
        try:
            with patch.dict(os.environ, EWA_VOICE_STATUS_FD=str(write_fd)):
                voice_status.report("waiting")
            self.assertEqual(json.loads(os.read(read_fd, 1024))["state"], "waiting")
            voice_status._requested(None, None)
            self.assertTrue(voice_status.take_trigger())
            self.assertFalse(voice_status.take_trigger())
        finally:
            os.close(read_fd)
            os.close(write_fd)

    def test_microphone_lock_blocks_second_process_and_releases(self):
        path = self.root / "mic.lock"
        handle = voice_status.microphone_lock(path)
        with self.assertRaises(RuntimeError):
            voice_status.microphone_lock(path)
        handle.close()
        voice_status.microphone_lock(path).close()

    def test_panel_trigger_records_without_keyboard_or_wake_word(self):
        r, w = os.pipe()
        with os.fdopen(r, "rb") as audio, os.fdopen(w, "wb", buffering=0) as writer:
            writer.write(b"ab" * 40)
            voice_status._requested(None, None)
            detector = Mock()
            with patch.object(wake_input, "RATE", 40), patch.object(voice_status, "report") as report:
                pcm, by_voice = wake_input.wait_for_question(audio, io.BytesIO(), detector, 1, None, Mock())
            self.assertEqual(pcm, b"ab" * 40)
            self.assertFalse(by_voice)
            detector.feed.assert_not_called()
            report.assert_called_with("recording")

    def test_service_ignores_stdin_eof_and_discards_old_triggers(self):
        @contextlib.contextmanager
        def microphone(_):
            yield "audio", "errors"
        voice_status._requested(None, None)
        with patch.object(voice_status, "managed", return_value=True), patch.object(voice_status, "report"), \
             patch.object(wake_input, "WakeDetector"), patch.object(wake_input, "microphone", microphone), \
             patch.object(wake_input, "wait_for_question", return_value=(b"", False)) as capture, \
             contextlib.redirect_stdout(io.StringIO()):
            wake_input.capture_question("default", 30, None, None)
        self.assertIsNone(capture.call_args.args[4])
        self.assertFalse(voice_status.take_trigger())


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Pi 3: local panel API; owns one voice process, never executes browser-supplied commands."""
from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[2]
STATES = {"starting", "waiting", "recording", "recognizing", "thinking", "speaking", "error"}


class Controller:
    def __init__(self, command=None):
        self.command = command or [str(ROOT / "Software/Eva-hand/.venv/bin/python"), str(ROOT / "Ewa_demo.py")]
        self.lock = threading.RLock()
        self.process = None
        self.state = "off"
        self.error = ""

    def status(self):
        with self.lock:
            return {"running": self.process is not None, "state": self.state,
                    "can_listen": self.state == "waiting", "error": self.error}

    def start(self):
        with self.lock:
            if self.process is not None:
                return 200, self.status()
            read_fd, write_fd = os.pipe()
            try:
                env = dict(os.environ, EWA_VOICE_STATUS_FD=str(write_fd), PYTHONUNBUFFERED="1")
                process = subprocess.Popen(self.command, cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                                           pass_fds=(write_fd,), start_new_session=True)
            except OSError as exc:
                os.close(read_fd)
                self.state, self.error = "error", "Nie można uruchomić klienta głosowego: " + str(exc)
                return 503, self.status()
            finally:
                os.close(write_fd)
            self.process, self.state, self.error = process, "starting", ""
            threading.Thread(target=self._watch, args=(process, read_fd), daemon=True).start()
            return 202, self.status()

    def _watch(self, process, fd):
        with os.fdopen(fd, "r", encoding="ascii", errors="replace") as stream:
            for line in stream:
                try:
                    event = json.loads(line)
                    if not isinstance(event, dict) or event.get("state") not in STATES:
                        continue
                except (ValueError, TypeError):
                    continue
                with self.lock:
                    if self.process is process and self.state != "stopping":
                        self.state = event["state"]
                        if self.state == "error":
                            self.error = str(event.get("detail", "Błąd klienta głosowego."))[:300]
        code = process.wait()
        with self.lock:
            if self.process is process:
                stopped = self.state == "stopping" or code in (0, 130, -signal.SIGINT)
                self.process = None
                self.state = "off" if stopped else "error"
                if stopped:
                    self.error = ""
                elif not self.error:
                    self.error = "Klient głosowy zakończył pracę. Sprawdź mikrofon, Pi 5 i konfigurację audio."

    def listen(self):
        with self.lock:
            if self.process is None or self.state != "waiting":
                return 409, {**self.status(), "error": "Najpierw włącz nasłuch i poczekaj na gotowość mikrofonu."}
            try:
                os.kill(self.process.pid, signal.SIGUSR1)
            except OSError:
                return 409, {**self.status(), "error": "Klient głosowy nie jest już dostępny."}
            self.state = "triggering"
            return 202, self.status()

    @staticmethod
    def _terminate(process):
        # Stop the whole group, including arecord/aplay. Never retry a /chat request.
        for sig, timeout in ((signal.SIGINT, 2), (signal.SIGTERM, 2), (signal.SIGKILL, 1)):
            try:
                os.killpg(process.pid, sig)
            except ProcessLookupError:
                return
            try:
                process.wait(timeout=timeout)
                return
            except subprocess.TimeoutExpired:
                pass

    def stop(self):
        with self.lock:
            if self.process is None:
                self.state, self.error = "off", ""
                return 200, self.status()
            if self.state != "stopping":
                self.state = "stopping"
                threading.Thread(target=self._terminate, args=(self.process,), daemon=True).start()
            return 202, self.status()

    def close(self):
        with self.lock:
            process = self.process
            self.state = "stopping" if process else "off"
        if process:
            self._terminate(process)


def server(controller, port=8765):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def respond(self, code, body):
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path != "/control":
                return self.respond(404, {"error": "Nieznana ścieżka."})
            self.respond(200, controller.status())

        def do_POST(self):
            self.connection.settimeout(3)
            if self.path != "/control":
                return self.respond(404, {"error": "Nieznana ścieżka."})
            if self.headers.get("X-EWA") != "panel" or self.headers.get_content_type() != "application/json":
                return self.respond(403, {"error": "Użyj panelu Ewy."})
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 1 <= size <= 256 or self.headers.get("Transfer-Encoding"):
                    raise ValueError()
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict) or set(data) != {"action"} or data["action"] not in ("start", "stop", "listen"):
                    raise ValueError()
            except (ValueError, TypeError, OSError):
                return self.respond(400, {"error": "Nieznane polecenie nasłuchu."})
            code, result = getattr(controller, data["action"])()
            self.respond(code, result)
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main():
    controller = Controller()
    def terminate(signum, frame):
        raise KeyboardInterrupt()
    signal.signal(signal.SIGTERM, terminate)
    try:
        with server(controller) as httpd:
            httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        controller.close()


if __name__ == "__main__":
    main()

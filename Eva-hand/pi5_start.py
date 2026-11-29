"""Sprawdź API po USB, a w razie potrzeby wyzwól ustalone usługi systemd na Pi 5."""
from __future__ import annotations

import json
import socket
import time
import urllib.parse
import urllib.request

TRIGGER_PORT = 8010


class StartupError(Exception):
    pass


def health(url, expected):
    request = urllib.request.Request(url + "/health")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=2) as response:
            data = json.loads(response.read(8192))
        if isinstance(data, dict) and data.get("status") == expected:
            return data
    except (OSError, ValueError):
        pass
    return None


def start_services(server, tts_server=None, *, brain=True, timeout=120):
    pending = {}
    if brain:
        pending["Brain"] = (server, "ok")
    if tts_server:
        pending["Piper"] = (tts_server, "ready")
    reports = {}
    def check():
        for name, (url, status) in list(pending.items()):
            info = health(url, status)
            if info is not None:
                reports[name] = info
                del pending[name]
        return not pending
    if check():
        return reports
    host = urllib.parse.urlsplit(server).hostname
    print("Czekam na Pi 5 (" + ", ".join(pending) + ")…", flush=True)
    deadline = time.monotonic() + timeout
    triggered = False
    while time.monotonic() < deadline:
        if not triggered:
            try:
                with socket.create_connection((host, TRIGGER_PORT), timeout=2):
                    triggered = True
            except OSError:
                pass  # Łącze USB lub socket systemd może dopiero się uruchamiać.
        if check():
            return reports
        time.sleep(1)
    detail = "Pi 5 przyjęło sygnał startu." if triggered else f"Brak połączenia z {host}:{TRIGGER_PORT}."
    raise StartupError(f"{detail} Brak gotowości: {', '.join(pending)}. Sprawdź zasilanie, USB i "
                       "bash instalation/setup_demo_pi5.sh na Pi 5. Dziennik: "
                       "journalctl -u ewa-brain -u ewa-tts -u ollama -n 40 --no-pager.")

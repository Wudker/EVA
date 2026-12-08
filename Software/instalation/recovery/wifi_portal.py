"""Pi 5: awaryjny punkt Wi-Fi i formularz telefonu."""
import html
import os
import queue
import secrets
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

from wifi_nm import AP_IP, AP_NAME, AP_UUID, IFACE, Wifi, validate
from wifi_peer import provision

OFFLINE_SECONDS = 600
RETRY_KNOWN = 300
AP_PASSWORD = Path("/etc/ewa-recovery/ap.pass")
PENDING = Path("/var/lib/ewa-recovery/peer-uuid")
ERROR = "Nie udało się połączyć. Sprawdź nazwę i hasło, zasięg oraz DHCP routera."


class Page:
    def __init__(self):
        self.token = secrets.token_urlsafe(24)
        self.requests = queue.Queue(maxsize=1)
        self.lock = threading.Lock()
        self.allow_local = False
        self.busy = False
        self.message = "Wpisz nazwę i hasło do swojego routera."


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def log_message(self, *args):
        pass

    def page(self, code=200):
        page = self.server.page
        with page.lock:
            busy, message, allow_local = page.busy, html.escape(page.message), page.allow_local
        local_button = '<button formaction="/local">Sprawdź na samej Pi 5</button>' if allow_local else ""
        refresh = '<meta http-equiv="refresh" content="2;url=/">' if busy else ""
        form = "" if busy else f"""<form method="post" action="/join">
<input type="hidden" name="token" value="{page.token}">
<label>Nazwa Wi-Fi (SSID)<input name="ssid" required maxlength="32" autocapitalize="off" spellcheck="false"></label>
<label>Hasło do Wi-Fi<input name="password" type="password" required maxlength="64" autocomplete="off"></label>
<button>Sprawdź i połącz</button>{local_button}</form>"""
        document = f"""<!doctype html><html lang="pl"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">{refresh}<title>Wi-Fi E.W.A.</title>
<style>body{{max-width:28rem;margin:10vh auto;padding:1rem;font:18px system-ui;color:#172734}}
label,input,button{{display:block;margin:.7rem 0}}input,button{{box-sizing:border-box;padding:.7rem;width:100%;font:inherit}}
button{{background:#154f56;color:white;border:0;border-radius:.3rem}}</style><h1>Wi-Fi E.W.A.</h1>
<p role="status">{message}</p>{form}</html>""".encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(document)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(document)

    def do_GET(self):
        if self.headers.get("Host") not in (AP_IP, AP_IP + ":80") or self.path != "/":
            self.send_response(302)
            self.send_header("Location", "http://" + AP_IP + "/")
            self.end_headers()
            return
        self.page()

    def do_POST(self):
        if (self.path not in ("/join", "/local") or self.headers.get("Host") not in (AP_IP, AP_IP + ":80") or
                self.headers.get_content_type() != "application/x-www-form-urlencoded"):
            self.send_error(403)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 2048:
                raise ValueError()
            fields = parse_qs(self.rfile.read(size).decode(), keep_blank_values=True,
                              strict_parsing=True, errors="strict", max_num_fields=3)
            if set(fields) != {"token", "ssid", "password"} or any(len(v) != 1 for v in fields.values()):
                raise ValueError()
            page = self.server.page
            if not secrets.compare_digest(fields["token"][0].encode(), page.token.encode()):
                self.send_error(403)
                return
            ssid, password = fields["ssid"][0], fields["password"][0]
            validate(ssid, password)
        except (ValueError, KeyError):
            self.send_error(400, "Sprawdz nazwe sieci i dlugosc hasla (8-63 bajty lub 64 znaki hex).")
            return
        with page.lock:
            if self.path == "/local" and not page.allow_local:
                self.send_error(403)
                return
            if not page.busy:
                page.busy = True
                page.message = "Sprawdzam połączenie z routerem. Zostań przy tej stronie."
                page.requests.put_nowait((ssid, password, self.path == "/local"))
        self.page(202)


class Portal(ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self):
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, IFACE.encode() + b"\0")
        super().server_bind()

    def handle_error(self, request, client_address):
        pass  # Phones close connections when the radio changes mode.


def phone_connected():
    scan = subprocess.run(["iw", "dev", IFACE, "station", "dump"], capture_output=True, timeout=5)
    return scan.returncode == 0 and b"Station " in scan.stdout


def connected(wifi):
    _, ip, station = wifi.active()
    return bool(ip and station)


def retry_peer(wifi):
    if not PENDING.exists():
        return
    uid = PENDING.read_text().strip()
    if wifi.active()[0] != uid:
        return
    if provision(*wifi.credentials(uid)) == "ok":
        PENDING.unlink(missing_ok=True)
        print("Pi 3 potwierdziła zapisaną sieć.", flush=True)


def provision_both(wifi, page, ssid, password, local_only=False):
    peer = "unavailable" if local_only else provision(ssid, password)
    with page.lock:
        if peer == "rejected":
            page.busy = False
            page.allow_local = True
            page.message = "Pi 3: " + ERROR + " Możesz też sprawdzić sieć na samej Pi 5."
            return False
        page.message = ("Pi 3 potwierdziła połączenie. " if peer == "ok" else "Pi 3 jest niedostępna. ") + (
            "Pi 5 sprawdzi sieć na swoim radiu. Telefon straci połączenie z EWA-Setup. "
            "Jeśli hotspot wróci, połącz się z nim ponownie i otwórz tę stronę.")
    time.sleep(3)
    try:
        uid, _ = wifi.trial(ssid, password)
    except Exception:
        wifi.hotspot(AP_PASSWORD.read_text().strip())
        with page.lock:
            page.message = "Pi 5: " + ERROR
            page.busy = False
        return False
    if peer == "ok":
        PENDING.unlink(missing_ok=True)
    else:
        temp = PENDING.with_suffix(".tmp")
        temp.write_text(uid)
        os.replace(temp, PENDING)
    return True


def portal(wifi, page):
    wifi.hotspot(AP_PASSWORD.read_text().strip())
    with Portal((AP_IP, 80), Handler) as server:
        server.page = page
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        deadline = time.monotonic() + RETRY_KNOWN
        try:
            while True:
                try:
                    attempt = page.requests.get(timeout=5)
                except queue.Empty:
                    if connected(wifi):
                        return True
                    if time.monotonic() >= deadline:
                        deadline = time.monotonic() + RETRY_KNOWN
                        if not phone_connected():
                            wifi.release_hotspot()
                            return False
                    continue
                if provision_both(wifi, page, *attempt):
                    return True
                deadline = time.monotonic() + RETRY_KNOWN
        finally:
            server.shutdown()
            thread.join()


def run():
    wifi = Wifi()
    offline_since = time.monotonic()
    next_sync = 0
    while True:
        now = time.monotonic()
        if connected(wifi):
            offline_since = now
            if now >= next_sync:
                next_sync = now + 90
                retry_peer(wifi)
        elif now - offline_since >= OFFLINE_SECONDS or wifi.active()[0] == AP_UUID:
            page = Page()
            if portal(wifi, page):
                offline_since = time.monotonic()
            else:
                # Give NetworkManager a short window to reconnect to known APs.
                offline_since = time.monotonic() - OFFLINE_SECONDS + 45
        time.sleep(5)


if __name__ == "__main__":
    try:
        run()
    except Exception as exc:
        print("Usługa Wi-Fi spróbuje ponownie:", type(exc).__name__, file=sys.stderr)
        sys.exit(1)

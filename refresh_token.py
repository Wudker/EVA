#!/usr/bin/env python3
"""Odśwież dostęp do kalendarza na Pi 5 lub zaloguj się przez lokalny tunel SSH."""
import argparse
import base64
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import secrets
import sys
import time
from urllib.parse import parse_qs, urlencode, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent / "Software/Eva-AI/EWA_Brain"))
from modules.calendar_auth import CalendarError, LoginRequired, access, client, exchange, locked, read, remaining, store
from modules.google_token import TOKEN_PATH, SCOPE

HOST = "127.0.0.1"


def authorization(config, redirect, state, verifier):
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
        "client_id": config["client_id"], "response_type": "code", "redirect_uri": redirect,
        "scope": SCOPE, "access_type": "offline", "prompt": "consent", "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256"})


class Callback(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # The query string contains the one-time authorization code.

    def setup(self):
        super().setup()
        self.connection.settimeout(4)

    def do_GET(self):
        parts = urlsplit(self.path)
        q = parse_qs(parts.query, keep_blank_values=True)
        states = q.get("state", [])
        valid = (parts.path == "/" and self.headers.get("Host") == self.server.expected_host
                 and len(states) == 1 and states[0].isascii() and hmac.compare_digest(states[0], self.server.nonce))
        if not valid:
            self.send_error(400, "Invalid callback")
            return
        codes = q.get("code", [])
        if "error" in q or len(codes) != 1 or not codes[0]:
            self.server.result = False
            text = "Nie przyznano zgody. Poprzedni token pozostaje bez zmian."
        else:
            self.server.result = codes[0]
            text = "Odebrano odpowiedź Google. Zamknij tę kartę i sprawdź wynik w terminalu SSH."
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(text.encode())


def login(config, port, path=TOKEN_PATH):
    verifier = secrets.token_urlsafe(64)
    with HTTPServer((HOST, port), Callback) as server:
        server.expected_host = f"{HOST}:{server.server_port}"
        server.nonce = secrets.token_urlsafe(32)
        server.result = None
        server.timeout = 1
        redirect = f"http://{server.expected_host}/"
        print(f"Użyj tunelu SSH -L {server.expected_host}:{server.expected_host} do Pi 5.")
        print("Otwórz na komputerze z tunelem poniższy adres. Nie udostępniaj linku.")
        print(authorization(config, redirect, server.nonce, verifier), flush=True)
        deadline = time.monotonic() + 300
        while server.result is None and time.monotonic() < deadline:
            server.handle_request()
        if not server.result:
            raise CalendarError("Anulowano logowanie lub upłynęło 5 minut. Plik nie zmienił się.")
        code = server.result
    response = exchange({**config, "code": code, "code_verifier": verifier,
                         "grant_type": "authorization_code", "redirect_uri": redirect})
    with locked(path):
        store(path, config, response)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--login", action="store_true", help="Ponownie poproś o zgodę Google.")
    mode.add_argument("--status", action="store_true", help="Sprawdź lokalny plik bez kontaktu z Google.")
    mode.add_argument("--daily", action="store_true", help="Tryb timera systemd. Bez autoryzacji interaktywnej.")
    mode.add_argument("--check", action="store_true", help="Sprawdź odświeżanie bez uruchamiania przeglądarki.")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--credentials", type=Path, help="Opcjonalny credentials.json typu Desktop app")
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("Wybierz port 1024–65535.")
    if args.credentials and (args.status or args.check or args.daily):
        parser.error("--credentials służy wyłącznie do logowania.")
    try:
        if args.daily and not TOKEN_PATH.exists():
            print("Brak konfiguracji kalendarza. Pomijam odświeżenie.")
            return
        if args.status:
            data = read(TOKEN_PATH)
            print("Pozostały czas tokena dostępu [s]", max(0, int(remaining(data))))
            print("Token odświeżania w pliku", "tak" if data.get("refresh_token") else "nie")
            return
        if not args.login and not args.credentials:
            try:
                access(force=True)
                print("Dostęp odnowiony na Pi 5. Zgoda w przeglądarce nie była potrzebna.")
                return
            except LoginRequired:
                if args.check or args.daily:
                    raise
                print("Google wymaga ponownego logowania.")
        if args.credentials:
            installed = read(args.credentials.expanduser()).get("installed")
            if not isinstance(installed, dict):
                raise CalendarError("Użyj pliku klienta OAuth typu Desktop app.")
            config = client(installed)
        else:
            config = client(read(TOKEN_PATH))
        login(config, args.port)
        print("Zgoda zapisana na Pi 5. E.W.A. użyje jej bez restartu.")
    except LoginRequired as exc:
        parser.exit(2, str(exc) + "\n")
    except CalendarError as exc:
        parser.exit(1, str(exc) + "\n")
    except OSError:
        parser.exit(1, "Sprawdź pliki, uprawnienia użytkownika E.W.A. i dostępność portu na Pi 5.\n")
    except KeyboardInterrupt:
        parser.exit(130, "Przerwano logowanie.\n")


if __name__ == "__main__":
    main()

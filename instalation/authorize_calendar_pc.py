#!/usr/bin/env python3
"""Uzyskaj osobny token do odczytu i zapisu wydarzeń przez E.W.A. w przeglądarce na PC."""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Eva-AI/EWA_Brain"))
from modules.google_token import SCOPE, TOKEN_PATH, save_token


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--credentials", required=True, type=Path, help="plik credentials.json klienta Desktop app")
    args = parser.parse_args()
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError:
        parser.exit(1, "Zainstaluj w tym Pythonie pakiet google-auth-oauthlib.\n")
    try:
        config = json.loads(args.credentials.expanduser().read_text(encoding="utf-8-sig"))
        if "installed" not in config:
            parser.exit(1, "Wskaż dane klienta OAuth typu Desktop app z włączonym Google Calendar API.\n")
        flow = InstalledAppFlow.from_client_config(config, [SCOPE])
        creds = flow.run_local_server(host="127.0.0.1", port=0, access_type="offline", prompt="consent")
        if not creds.refresh_token:
            parser.exit(1, "Google nie wydał refresh_token. Powtórz zgodę dla właściwego konta.\n")
        save_token(TOKEN_PATH, creds.to_json())
    except (ValueError, OSError, KeyError):
        parser.exit(1, "Sprawdź plik klienta, zgodę Google oraz możliwość zapisu w katalogu domowym.\n")
    except Exception as exc:
        # Wyjątki OAuth mogą zawierać poufne parametry. Wyświetl wyłącznie typ błędu.
        parser.exit(1, f"Autoryzacja nie powiodła się ({type(exc).__name__}). Sprawdź zgodę aplikacji i konto testowe.\n")
    print("Token gotowy do skopiowania przez SCP:", TOKEN_PATH)


if __name__ == "__main__":
    main()

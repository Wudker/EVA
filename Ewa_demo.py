#!/usr/bin/env python3
"""Uruchom na Pi 3: python3 Ewa_demo.py. „Ewa” lub Enter nagrywa do 3 s ciszy (maks. 30 s), q kończy rozmowę."""
import os
import sys
from pathlib import Path


def main():
    root = Path(__file__).resolve().parent
    client = root / "Software" / "Eva-hand" / "voice_client.py"
    # Nie używamy resolve() na interpreterze: musi zachować środowisko .venv.
    python = root / "Software" / "Eva-hand" / ".venv" / "bin" / "python"
    if not python.is_file() or not client.is_file():
        print("Uruchom ten plik na Pi 3, w repozytorium zawierającym Software/Eva-hand/.venv.", file=sys.stderr)
        return 1
    options = sys.argv[1:]
    speech = [] if "--no-speak" in options or "--speak" in options else ["--speak"]
    args = [str(python), str(client), *speech, "--tts-engine", "piper-remote",
            "--start-pi5", "--wake-word", "--stt-mode", "persistent", "--seconds", "30", "--no-tts-fallback", *options]
    try:
        os.execv(str(python), args)
    except OSError as exc:
        print(f"Nie można uruchomić klienta Ewy: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

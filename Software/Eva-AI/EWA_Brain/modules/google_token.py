"""Wspólny format tokena OAuth aplikacji desktopowej na PC i Pi 5."""
import os
import tempfile
from pathlib import Path

SCOPE = "https://www.googleapis.com/auth/calendar.events"
TOKEN_PATH = Path.home() / ".config" / "ewa" / "google" / "token.json"


def save_token(path, text):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, name = tempfile.mkstemp(prefix=".token-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            output.write(text)
            output.flush()
            os.fsync(output.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)

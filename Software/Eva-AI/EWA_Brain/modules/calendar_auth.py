"""Access tokens shared between the service and the interactive Pi 5 tool."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import os
import threading

from .google_token import TOKEN_PATH, SCOPE, save_token

ENDPOINT = "https://oauth2.googleapis.com/token"
LOGIN = "Potrzebna ponowna zgoda Google. Na Pi 5 uruchom python3 refresh_token.py --login."
_mutex = threading.Lock()


class CalendarError(Exception):
    pass


class LoginRequired(CalendarError):
    pass


@contextmanager
def locked(path):
    # Linux on Pi. Browser interaction never holds the lock.
    import fcntl
    with _mutex:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(path.with_suffix(".lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)


def read(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise LoginRequired("Brakuje pliku token.json. Uruchom refresh_token.py z opcją --credentials.") from None
    except (ValueError, UnicodeError):
        raise LoginRequired("Uszkodzony token.json. Użyj refresh_token.py z opcją --credentials.") from None
    if not isinstance(data, dict):
        raise LoginRequired("Niepoprawny format pliku token.json.")
    return data


def client(data):
    fields = ("client_id", "client_secret")
    if not all(isinstance(data.get(k), str) and data[k] for k in fields):
        raise LoginRequired("Podaj --credentials i plik credentials.json klienta Desktop app.")
    return {k: data[k] for k in fields}


def exchange(params):
    try:
        import requests
    except ImportError:
        raise CalendarError("Zainstaluj na Pi 5 pakiet python3-requests.") from None
    try:
        # Never use a token URI taken from a file or a redirect as a destination for secrets.
        with requests.post(ENDPOINT, data=params, timeout=(4, 7), allow_redirects=False) as response:
            status = response.status_code
            data = response.json()
    except (requests.RequestException, ValueError):
        raise CalendarError("Brak odpowiedzi OAuth. Sprawdź internet i zegar Pi 5.") from None
    if not isinstance(data, dict):
        raise CalendarError("Niepoprawna odpowiedź OAuth.")
    if data.get("error") == "invalid_grant":
        raise LoginRequired("invalid_grant. " + LOGIN)
    if data.get("error") == "invalid_client":
        raise LoginRequired("Nieaktualny klient OAuth. Podaj --credentials z nowym plikiem Desktop app.")
    if status != 200 or not isinstance(data.get("access_token"), str) or not data["access_token"]:
        raise CalendarError(f"Google OAuth zwrócił HTTP {status}. Sprawdź dostęp i konto testowe.")
    ttl = data.get("expires_in")
    if type(ttl) is not int or ttl < 1:
        raise CalendarError("Brak terminu ważności tokena w odpowiedzi Google.")
    if "scope" in data and SCOPE not in str(data["scope"]).split():
        raise LoginRequired("Nie przyznano dostępu do wydarzeń kalendarza. " + LOGIN)
    return data


def store(path, previous, response):
    refresh = response.get("refresh_token") or previous.get("refresh_token")
    if not isinstance(refresh, str) or not refresh:
        raise LoginRequired("Google nie wydał tokena odświeżania. " + LOGIN)
    expiry = datetime.now(timezone.utc) + timedelta(seconds=response["expires_in"])
    record = {**client(previous), "token": response["access_token"], "refresh_token": refresh,
              "token_uri": ENDPOINT, "scopes": [SCOPE], "expiry": expiry.strftime("%Y-%m-%dT%H:%M:%S.%fZ")}
    save_token(path, json.dumps(record))
    return record


def remaining(data):
    try:
        expiry = datetime.fromisoformat(data["expiry"].replace("Z", "+00:00"))
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        return (expiry - datetime.now(timezone.utc)).total_seconds()
    except (AttributeError, KeyError, ValueError, TypeError):
        return 0


def access(path=TOKEN_PATH, *, force=False, margin=90, rejected=None):
    """Return token and whether it was renewed. Re-read inside the process lock."""
    with locked(path):
        data = read(path)
        old = data.get("token")
        if old and not force and old != rejected and remaining(data) > margin:
            return old, False
        refresh = data.get("refresh_token")
        if not isinstance(refresh, str) or not refresh:
            raise LoginRequired(LOGIN)
        result = exchange({**client(data), "grant_type": "refresh_token", "refresh_token": refresh})
        return store(path, data, result)["token"], True

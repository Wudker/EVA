"""Dzisiejsze i jutrzejsze wydarzenia z głównego Kalendarza Google."""
from __future__ import annotations

import json
import re
import uuid
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from .google_token import TOKEN_PATH, save_token
from .light_commands import request_text

ZONE = ZoneInfo("Europe/Warsaw")
EVENTS = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
DAYS = {"dzis": 0, "dzisiaj": 0, "jutro": 1}
QUESTIONS = {"kalendarz", "kalendarz na", "odczytaj kalendarz", "sprawdz kalendarz", "podaj plan dnia",
             "co mam w kalendarzu", "co jest w kalendarzu", "jakie mam wydarzenia", "jakie mam spotkania",
             "jakie mam plany w kalendarzu", "pokaz moj kalendarz"}


def calendar_day(text):
    words = request_text(text).split()
    offsets = {DAYS[w] for w in words if w in DAYS}
    rest = " ".join(w for w in words if w not in DAYS)
    if rest.endswith(" na"):
        rest = rest[:-3]
    if rest in QUESTIONS and len(offsets) <= 1:
        return next(iter(offsets), 0)
    return None


class CalendarError(Exception):
    pass


def fetch_page(token, begin, end, page=None):
    query = {"timeMin": begin.isoformat(), "timeMax": end.isoformat(), "timeZone": ZONE.key,
             "singleEvents": "true", "orderBy": "startTime", "maxResults": 6,
             "fields": "nextPageToken,items(summary,start,status)"}
    if page:
        query["pageToken"] = page
    request = urllib.request.Request(EVENTS + "?" + urllib.parse.urlencode(query),
                                     headers={"Authorization": "Bearer " + token})
    with urllib.request.urlopen(request, timeout=6) as response:
        data = response.read(131073)
    if len(data) > 131072:
        raise ValueError("Zbyt duża odpowiedź")
    return json.loads(data)


def authorized_call(path, operation):
    if not path.is_file():
        raise CalendarError("Połącz Kalendarz Google, kopiując token z PC na Pi 5 zgodnie z instrukcją etapu.")
    try:
        from google.auth.exceptions import GoogleAuthError, RefreshError
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
    except ImportError:
        raise CalendarError("Do kalendarza zainstaluj na Pi 5 pakiety python3-google-auth i python3-requests.") from None
    creds = Credentials.from_authorized_user_file(str(path))

    def refresh():
        transport = Request()
        try:
            creds.refresh(lambda *a, **kw: transport(*a, **{**kw, "timeout": 6}))
        except RefreshError as exc:
            if "invalid_grant" in str(exc):
                raise CalendarError("Zgoda Google wygasła. Zaloguj się ponownie na PC i skopiuj nowy token na Pi 5.") from None
            raise CalendarError("Google nie odnowił dostępu do kalendarza. Sprawdź zgodę i połączenie Pi 5.") from None
        except GoogleAuthError:
            raise CalendarError("Nie udało się połączyć z Google w celu odnowienia dostępu.") from None
        finally:
            transport.session.close()
        save_token(path, creds.to_json())

    refreshed = False
    if not creds.valid:
        refresh()
        refreshed = True
    while True:
        try:
            return operation(creds.token)
        except urllib.error.HTTPError as exc:
            with exc:
                if exc.code == 401 and not refreshed:
                    refresh()
                    refreshed = True
                    continue
                if exc.code in (401, 403):
                    raise CalendarError("Google odmówił dostępu. Sprawdź zgodę aplikacji i zakres uprawnień.") from None
                raise CalendarError(f"Google Calendar zwrócił HTTP {exc.code}. Sprawdź listę wydarzeń.") from None


def list_events(path, begin, end):
    return authorized_call(path, lambda token: read_pages(token, begin, end))


def read_pages(token, begin, end):
    items, page, visited = [], None, set()
    while len(items) < 6:
        data = fetch_page(token, begin, end, page)
        items.extend(e for e in data.get("items", []) if e.get("status") != "cancelled")
        page = data.get("nextPageToken")
        if not page:
            break
        if page in visited:
            raise CalendarError("Google zwrócił ponownie tę samą stronę wydarzeń. Spróbuj ponownie.")
        visited.add(page)
    return items[:6]


class GoogleCalendar:
    def __init__(self, *, authorized=False, path=TOKEN_PATH, fetch=list_events, now=None):
        self.authorized, self.path, self.fetch = authorized, path, fetch
        self.now = now or (lambda: datetime.now(ZONE))

    def propose(self, text):
        prefix = re.match(r"^(?:dodaj|zapisz) (?:wydarzenie |spotkanie )?do kalendarza\b", text, re.I)
        if not prefix:
            return None
        if not self.authorized:
            return {"text": "Włącz klucz API E.W.A. na Pi 5."}
        rest = text[prefix.end():].strip(" :,.")
        match = re.fullmatch(r"(.+?) (dziś|dzisiaj|jutro) o (.+)", rest, re.I)
        hint = "Powiedz na przykład: dodaj do kalendarza warsztat jutro o piętnastej."
        if not match or len(match[1]) > 160:
            return {"text": hint}
        hours = "zerowej pierwszej drugiej trzeciej czwartej piątej szóstej siódmej ósmej dziewiątej dziesiątej jedenastej dwunastej trzynastej czternastej piętnastej szesnastej siedemnastej osiemnastej dziewiętnastej dwudziestej".split()
        spoken = {word: i for i, word in enumerate(hours)}
        spoken.update({"dwudziestej " + hours[i]: 20 + i for i in (1, 2, 3)})
        hour_text = match[3].lower().strip(" .!?")
        parts = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?", hour_text)
        h, m = (int(parts[1]), int(parts[2] or 0)) if parts else (spoken.get(hour_text, -1), 0)
        if not (0 <= h <= 23 and 0 <= m <= 59):
            return {"text": hint}
        day = self.now().date() + timedelta(days=int(match[2].lower() == "jutro"))
        begin = datetime.combine(day, time(h, m), tzinfo=ZONE)
        if begin.replace(fold=1).utcoffset() != begin.utcoffset():
            return {"text": "Ta godzina wypada w czasie zmiany zegara. Podaj inną godzinę."}
        end = datetime.fromtimestamp(begin.timestamp() + 3600, ZONE)
        event = {"id": uuid.uuid4().hex, "summary": match[1],
                 "start": {"dateTime": begin.isoformat()}, "end": {"dateTime": end.isoformat()}}
        return {"event": event, "text": f"Dodać {match[1]}, {day:%d.%m}, od {begin:%H:%M} do {end:%H:%M}? Powiedz tak lub nie."}

    def insert(self, event):
        if not self.authorized:
            return "Brak autoryzacji E.W.A."
        def send(token):
            req = urllib.request.Request(EVENTS, data=json.dumps(event).encode(), headers={
                "Authorization": "Bearer " + token, "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=8) as response:
                return json.load(response)
        try:
            saved = authorized_call(self.path, send)
            if saved.get("id") == event["id"]:
                return "Zapisałam wydarzenie " + event["summary"] + "."
        except CalendarError as exc:
            return str(exc)
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return "Brak potwierdzenia zapisu. Sprawdź kalendarz przed ponowieniem."

    def answer(self, offset):
        result = {"type": "answer", "source": "calendar"}
        if not self.authorized:
            return {**result, "text": "Do odczytu kalendarza włącz klucz API w konfiguracji E.W.A. na Pi 5."}
        day = self.now().date() + timedelta(days=offset)
        begin = datetime.combine(day, time.min, tzinfo=ZONE)
        end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=ZONE)
        when = "Jutro" if offset else "Dzisiaj"
        try:
            items = self.fetch(self.path, begin, end)
            lines = []
            for item in items[:5]:
                start = item["start"]
                if "dateTime" in start:
                    stamp = datetime.fromisoformat(start["dateTime"].replace("Z", "+00:00")).astimezone(ZONE)
                    label = stamp.strftime("%H:%M") if stamp.date() == day else "Rozpoczęte wcześniej"
                else:
                    label = "Cały dzień"
                title = " ".join((item.get("summary") or "Wydarzenie bez nazwy").split())[:120]
                lines.append(f"{label}, {title}.")
        except CalendarError as exc:
            return {**result, "text": str(exc), "available": False}
        except (OSError, ValueError, KeyError, TypeError):
            return {**result, "text": "Nie udało się odczytać kalendarza. Sprawdź połączenie Pi 5 i plik tokena.", "available": False}
        if not lines:
            return {**result, "text": when + " masz pusty kalendarz."}
        tail = " W kalendarzu są też dalsze wydarzenia." if len(items) > 5 else ""
        return {**result, "text": when + " w kalendarzu. " + " ".join(lines) + tail}

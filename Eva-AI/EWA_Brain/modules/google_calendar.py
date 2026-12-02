"""Dzisiejsze i jutrzejsze wydarzenia z głównego Kalendarza Google."""
from __future__ import annotations

import json
import random
import re
import uuid
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from .calendar_draft import event_parts, key, wants_event
from .google_token import TOKEN_PATH, save_token
from .light_commands import request_text

ZONE = ZoneInfo("Europe/Warsaw")
EVENTS = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
DAYS = {"dzis": 0, "dzisiaj": 0, "jutro": 1, "pojutrze": 2}
for offset, stem in enumerate(("dzisiejsz", "jutrzejsz", "pojutrzejsz")):
    DAYS.update({stem + ending: offset for ending in ("y", "a", "e", "ego", "ej", "ym", "ych", "ymi")})
QUESTIONS = {"kalendarz", "kalendarz na", "odczytaj kalendarz", "sprawdz kalendarz", "podaj plan dnia",
             "co mam w kalendarzu", "co jest w kalendarzu", "jakie mam wydarzenia", "jakie mam spotkania",
             "jakie mam plany w kalendarzu", "pokaz moj kalendarz", "plan dnia", "co mam w planach",
             "co jest w planach", "jakie mam plany", "jaki mam plan dnia", "co mam zaplanowane",
             "co mam do zrobienia", "co jest do zrobienia", "sprawdz plan dnia", "pokaz plan dnia"}
TASK_QUESTION = re.compile(r"(?:co (?:(?:jest |mam |mamy )?do zrobienia|(?:musze|mam|powinienem) zrobic|"
                           r"mnie czeka|mam)|(?:w )?planach|(?:moje )?plany|(?:(?:moj|jaki mam|pokaz|sprawdz) )?plan)")
READ_CALENDAR = re.compile(r"\b(?:sprawdz|pokaz|odczytaj|przeczytaj)(?: mi)? "
                           r"(?:(?:moj )?kalendarz|w (?:moim )?kalendarzu)\b")
DAY_WORD = re.compile(r"\b(?:na |w dniu )?(" + "|".join(DAYS) + r")\b")
LIGHT_CORRECTION = re.compile(r"^(?:(?:(?:nie|jesli|jezeli) )?chodzi(?: mi)? o |nie (?:o )?)"
                              r"(?:swiatl[ao]|ledy|oswietlenie) (?:tylko|lecz|ale) (?:o )?(?=(?:moj )?kalendarz\b)")


def calendar_day(text):
    query = request_text(text)
    # Przecinek odróżnia „nie, chodzi mi o kalendarz” od dosłownego zaprzeczenia.
    query = re.sub(r"^nie\s*[,;]\s*(?=chodzi mi o |mam na mysli )", "", query)
    query = " ".join(re.findall(r"\w+", query))
    query = LIGHT_CORRECTION.sub("", query)
    query = re.sub(r"^(?:chodzi mi o |mam na mysli |pytam o )", "", query)
    offsets = {DAYS[word] for word in DAY_WORD.findall(query)}
    if len(offsets) > 1:
        return None
    rest = " ".join(DAY_WORD.sub(" ", query).split())
    requested = bool(READ_CALENDAR.search(rest))
    rest = " ".join(READ_CALENDAR.sub(" ", rest).split())
    if rest.endswith(" na"):
        rest = rest[:-3]
    if rest in QUESTIONS or (requested and not rest):
        return next(iter(offsets), 0)
    # Wypowiedź może zaczynać się od nazwy usługi albo kończyć „sprawdź kalendarz”.
    without_calendar = re.sub(r"^(?:moj )?kalendarz(?: |$)|(?:^| )w (?:moim )?kalendarzu$", "", rest).strip()
    mentions_calendar = without_calendar != rest
    if (offsets or requested or mentions_calendar) and (TASK_QUESTION.fullmatch(without_calendar)
            or (mentions_calendar and not without_calendar) or without_calendar in QUESTIONS):
        return next(iter(offsets), 0)
    return None


def uncertain_calendar_day(text):
    """Vosk zwykle pomija przecinki. Samo „nie chodzi mi o kalendarz” wymaga potwierdzenia."""
    query = request_text(text)
    if re.fullmatch(r"nie (?:chodzi mi o|mam na mysli) (?:moj )?kalendarz(?: (?:na )?(?:dzis|dzisiaj|jutro|pojutrze))?", query):
        return calendar_day(query[4:])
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


def calendar_hours():
    hours = "zerowej pierwszej drugiej trzeciej czwartej piątej szóstej siódmej ósmej dziewiątej dziesiątej jedenastej dwunastej trzynastej czternastej piętnastej szesnastej siedemnastej osiemnastej dziewiętnastej dwudziestej".split()
    spoken = {word: i for i, word in enumerate(hours)}
    spoken.update({"dwudziestej " + hours[i]: 20 + i for i in (1, 2, 3)})
    return tuple(spoken)


HOUR_NAMES = calendar_hours()


def spoken_time(stamp):
    # Te same formy godzin służą rozpoznawaniu poleceń i wymowie przez Pipera.
    if stamp.hour == 0 and stamp.minute == 0:
        return "północy"
    hour = HOUR_NAMES[stamp.hour]
    if not stamp.minute:
        return hour
    minute = f"zero {stamp.minute}" if stamp.minute < 10 else str(stamp.minute)
    return f"{hour} {minute}"


def event_color(title):
    words = key(title)
    for pattern, color in ((r"\b(?:kolos\w*|kolokw\w*|zalicz\w*|egzamin\w*)", "11"),
                           (r"\b(?:praca|pracy|prace|dyzur\w*|zmiana w pracy)\b", "10"),
                           (r"\b(?:solar\w*|suntracker\w*|mppt|sloneczn\w*|fotowolta\w*)", "5")):
        if re.search(pattern, words):
            return color
    return random.choice(("1", "2", "3", "4", "6", "7", "9"))


class GoogleCalendar:
    def __init__(self, *, authorized=False, path=TOKEN_PATH, fetch=list_events, now=None, extract=None):
        self.authorized, self.path, self.fetch = authorized, path, fetch
        self.extract = extract
        self.now = now or (lambda: datetime.now(ZONE))

    def propose(self, text):
        if not wants_event(text):
            return None
        if not self.authorized:
            return {"text": "Włącz klucz API E.W.A. na Pi 5."}
        now = self.now().astimezone(ZONE)
        try:
            title, begin, end = event_parts(text, now, HOUR_NAMES, self.extract)
        except ValueError as exc:
            return {"text": str(exc)}
        event = {"id": uuid.uuid4().hex, "summary": title, "colorId": event_color(title),
                 "start": {"dateTime": begin.isoformat()}, "end": {"dateTime": end.isoformat()}}
        offset = (begin.date() - now.date()).days
        day = {0: "dzisiaj", 1: "jutro", 2: "pojutrze"}.get(offset, begin.strftime("%d.%m.%Y"))
        end_day = "" if begin.date() == end.date() else f" dnia {end:%d.%m.%Y}"
        prompt = "Powiedz tak lub nie."
        return {"event": event, "text": f"Dodać {title}, {begin:%d.%m}, od {begin:%H:%M} do {end:%H:%M}{end_day}? {prompt}",
                "speech_text": f"Dodać {title}, {day}, od {spoken_time(begin)} do {spoken_time(end)}{end_day}? {prompt}"}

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
        when = {0: "Dzisiaj", 1: "Jutro", 2: "Pojutrze"}[offset]
        try:
            items = self.fetch(self.path, begin, end)
            lines, speech = [], []
            for item in items[:5]:
                start = item["start"]
                if "dateTime" in start:
                    stamp = datetime.fromisoformat(start["dateTime"].replace("Z", "+00:00")).astimezone(ZONE)
                    label = stamp.strftime("%H:%M") if stamp.date() == day else "Rozpoczęte wcześniej"
                    spoken = "O " + spoken_time(stamp) if stamp.date() == day else label
                else:
                    label = spoken = "Cały dzień"
                title = " ".join((item.get("summary") or "Wydarzenie bez nazwy").split())[:120]
                lines.append(f"{label}, {title}.")
                speech.append(f"{spoken}, {title}.")
        except CalendarError as exc:
            return {**result, "text": str(exc), "available": False}
        except (OSError, ValueError, KeyError, TypeError):
            return {**result, "text": "Nie udało się odczytać kalendarza. Sprawdź połączenie Pi 5 i plik tokena.", "available": False}
        if not lines:
            return {**result, "text": when + " masz pusty kalendarz."}
        tail = " W kalendarzu są też dalsze wydarzenia." if len(items) > 5 else ""
        prefix = when + " w kalendarzu. "
        return {**result, "text": prefix + " ".join(lines) + tail,
                "speech_text": prefix + " ".join(speech) + tail}

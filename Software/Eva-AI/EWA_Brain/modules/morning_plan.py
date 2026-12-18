"""Plan pobudki dla Wrocławia. Obliczenia odstępów czasu wykonujemy w UTC."""
from __future__ import annotations

from calendar import isleap
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
import json
from math import acos, cos, degrees, pi, radians, sin, tan
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from . import google_calendar, weather
from .calendar_auth import CalendarError
from .google_token import TOKEN_PATH

ZONE = google_calendar.ZONE
UTC = timezone.utc
LAT, LON = 51.1079, 17.0385  # Jak w modules.weather
LEAD = timedelta(minutes=90)
RISE = 30 * 60
HOLD = 10 * 60
BRIGHTNESS = 60


def fetch_json(url, params, token=None):
    request = Request(url + "?" + urlencode(params), headers={"User-Agent": "EWA-wake/1.0"})
    if token is not None:
        request.add_unredirected_header("Authorization", "Bearer " + token)
    with urlopen(request, timeout=6) as response:
        raw = response.read(524289)
    if len(raw) > 524288:
        raise ValueError("Za duża odpowiedź serwera.")
    data = json.loads(raw)
    if not isinstance(data, dict) or "error" in data:
        raise ValueError("Niepoprawna odpowiedź serwera.")
    return data


def local_sunrise(day):
    """Przybliżenie NOAA dla Wrocławia, gdy Open-Meteo nie odpowiada.

    https://gml.noaa.gov/grad/solcalc/solareqns.PDF
    """
    g = 2 * pi * (day.timetuple().tm_yday - 1) / (366 if isleap(day.year) else 365)
    equation = 229.18 * (0.000075 + 0.001868*cos(g) - 0.032077*sin(g)
                         - 0.014615*cos(2*g) - 0.040849*sin(2*g))
    decl = (0.006918 - 0.399912*cos(g) + 0.070257*sin(g) - 0.006758*cos(2*g)
            + 0.000907*sin(2*g) - 0.002697*cos(3*g) + 0.00148*sin(3*g))
    lat = radians(LAT)
    angle = acos(cos(radians(90.833)) / (cos(lat)*cos(decl)) - tan(lat)*tan(decl))
    minutes = 720 - 4 * (LON + degrees(angle)) - equation
    return datetime.combine(day, time(), UTC) + timedelta(minutes=round(minutes))


def sunrise(day):
    estimate = local_sunrise(day)
    try:
        data = fetch_json(weather.URL, {
            "latitude": LAT, "longitude": LON, "timezone": ZONE.key, "daily": "sunrise",
            "start_date": day.isoformat(), "end_date": day.isoformat(),
        })["daily"]
        index = data["time"].index(day.isoformat())
        stamp = datetime.fromisoformat(data["sunrise"][index].replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=ZONE)
        stamp = stamp.astimezone(UTC)
        if stamp.astimezone(ZONE).date() == day and abs(stamp - estimate) < timedelta(minutes=20):
            return stamp, "Open-Meteo"
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError):
        pass
    return estimate, "NOAA (przybliżenie lokalne)"


def event_start(item, day, sun):
    if (item.get("status") == "cancelled" or item.get("eventType") in ("workingLocation", "birthday")
            or any(a.get("self") and a.get("responseStatus") == "declined"
                   for a in item.get("attendees", []))):
        return None
    raw = item.get("start", {}).get("dateTime")
    if not raw:  # Całodniowe mają tylko start.date.
        return None
    stamp = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if stamp.tzinfo is None:  # Zapytanie wymusza strefę odpowiedzi Europe/Warsaw.
        stamp = stamp.replace(tzinfo=ZONE)
    stamp = stamp.astimezone(UTC)
    # timeMin w Google dotyczy końca, więc mogą tu trafić zdarzenia z wczoraj.
    if stamp.astimezone(ZONE).date() == day and stamp < sun:
        return stamp
    return None


def first_event(day, sun, token_path=TOKEN_PATH):
    """Własna projekcja danych bez tytułów i limitu 6 pozycji interfejsu głosowego."""
    def read(token):
        params = {
            "timeMin": datetime.combine(day, time(), ZONE).isoformat(),
            "timeMax": sun.isoformat(), "timeZone": ZONE.key,
            "singleEvents": "true", "orderBy": "startTime", "showDeleted": "false",
            "maxResults": 100,
            "fields": "nextPageToken,items(status,eventType,start,attendees(self,responseStatus))",
        }
        seen = set()
        for _ in range(25):
            data = fetch_json(google_calendar.EVENTS, params, token)
            starts = (event_start(item, day, sun) for item in data.get("items", []))
            earliest = min((stamp for stamp in starts if stamp is not None), default=None)
            page = data.get("nextPageToken")
            if earliest is not None or not page:  # Strony uporządkowane wg początku zdarzenia.
                return earliest
            if page in seen:
                raise CalendarError("Powtarzająca się strona kalendarza.")
            seen.add(page)
            params["pageToken"] = page
        raise CalendarError("Za dużo stron w kalendarzu.")
    return google_calendar.authorized_call(token_path, read)


@dataclass(frozen=True)
class Plan:
    day: date
    sun: datetime
    source: str
    event: datetime | None
    checked: datetime
    result: str = ""

    @property
    def start(self):
        return self.event - LEAD if self.event else None

    def summary(self):
        def clock(value):
            return value.astimezone(ZONE).strftime("%d.%m %H:%M:%S %Z")
        text = f"{self.day} | Wrocław | wschód {clock(self.sun)} | {self.source}"
        if self.event:
            finish = self.start + timedelta(seconds=RISE)
            text += (f"\nWydarzenie {clock(self.event)} | start LED {clock(self.start)}"
                     f" | stałe światło {clock(finish)} | wyłączenie {clock(finish + timedelta(seconds=HOLD))}")
        else:
            text += "\nBrak wydarzeń przed wschodem. Bez alarmu."
        return text + f"\nOdczyt {clock(self.checked)} | wynik {self.result or 'plan'}"


def make_plan(day, now, previous=None):
    if previous and previous.day == day and previous.source == "Open-Meteo":
        sun, source = previous.sun, previous.source
    else:
        sun, source = sunrise(day)
    return Plan(day, sun, source, first_event(day, sun), now)


def scene(test=False):
    """Jedna scena. ESP32 sam kończy podtrzymanie po utracie łączności z Pi."""
    rise, hold, level = (30, 10, 25) if test else (RISE, HOLD, BRIGHTNESS)
    # Paleta z led::sun w SmartRoom. Kolejne poziomy przybliżają krzywą kwadratową.
    stops = [(0, "FF1800", 0), (1, "FF2000", 1), (2, "FF2800", 3),
             (4, "FF5500", 11), (6, "FF8C20", 25), (8, "FFB84D", 44),
             (10, "FFDA91", 69), (12, "FFF1D6", 100)]
    keys = [[round(rise * step / 12), color, value] for step, color, value in stops]
    keys.append([rise + hold, "FFF1D6", 100])
    return {"target": "bed", "effect": "sequence", "brightness": level, "on_finish": "off",
            "duration_s": rise + hold, "keyframes": keys}

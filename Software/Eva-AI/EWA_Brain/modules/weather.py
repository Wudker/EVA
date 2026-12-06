"""Krótka prognoza Open-Meteo dla Wrocławia, po polsku, bez modelu językowego."""
from __future__ import annotations

import json
import math
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .light_commands import request_text

ZONE = ZoneInfo("Europe/Warsaw")
URL = "https://api.open-meteo.com/v1/forecast"
CODES = {
    0: "bezchmurnie", 1: "przeważnie pogodnie", 2: "częściowe zachmurzenie", 3: "pochmurno",
    45: "mgła", 48: "mgła osadzająca szadź", 51: "lekka mżawka", 53: "mżawka", 55: "gęsta mżawka",
    56: "marznąca mżawka", 57: "marznąca mżawka", 61: "lekki deszcz", 63: "deszcz", 65: "silny deszcz",
    66: "marznący deszcz", 67: "marznący deszcz", 71: "lekki śnieg", 73: "śnieg", 75: "silny śnieg",
    77: "śnieg ziarnisty", 80: "przelotny deszcz", 81: "przelotny deszcz", 82: "ulewa",
    85: "przelotny śnieg", 86: "intensywne opady śniegu", 95: "burza", 96: "burza z gradem",
    99: "silna burza z gradem",
}
PERIODS = {"teraz": "current", "aktualnie": "current", "dzis": "today", "dzisiaj": "today",
           "jutro": "tomorrow", "pojutrze": "later"}
QUESTIONS = {
    "pogoda", "prognoza", "prognoza pogody", "jaka pogoda", "jaka jest pogoda", "jaka bedzie pogoda",
    "podaj pogode", "sprawdz pogode", "pokaz pogode", "podaj prognoze pogody", "jak jest na dworze",
    "ile jest stopni", "ile stopni", "ile bedzie stopni", "ile jest stopni na dworze",
    "jaka temperatura", "jaka jest temperatura", "jaka bedzie temperatura", "czy pada",
    "czy pada deszcz", "czy bedzie padac", "czy bedzie padal deszcz", "czy bedzie deszcz",
}


def weather_intent(text):
    text = request_text(text)
    text = re.sub(r"\b(?:we? wroclawiu|dla wroclawia)\b", "", text)
    periods = re.findall(r"\b(" + "|".join(PERIODS) + r")\b", text)
    text = re.sub(r"\b(?:na )?(?:" + "|".join(PERIODS) + r")\b", "", text)
    text = " ".join(text.split())
    if text in QUESTIONS and len(set(periods)) <= 1:
        return PERIODS[periods[0]] if periods else (
            "today" if "bedzie" in text or "prognoz" in text else "current")
    if re.match(r"^(?:(?:podaj|sprawdz|pokaz) (?:mi )?)?(?:pogod[ae]|prognoz[ae])\b|^jaka (?:bedzie |jest )?pogoda\b", text):
        return "unsupported"
    return None


def fetch_forecast():
    params = {"latitude": 51.1079, "longitude": 17.0385, "timezone": "Europe/Warsaw", "forecast_days": 3,
              "current": "temperature_2m,weather_code", "daily":
              "temperature_2m_min,temperature_2m_max,precipitation_probability_max,weather_code"}
    url = URL + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "EWA-voice/2.0"})
    with urllib.request.urlopen(req, timeout=5) as response:
        raw = response.read(131073)
    if len(raw) > 131072:
        raise ValueError("Zbyt duża odpowiedź pogodowa")
    return json.loads(raw)


def number(value):
    if type(value) not in (float, int) or not math.isfinite(value):
        raise ValueError("Brak wartości w prognozie")
    return round(value)


def describe(data, period, now):
    if period == "current":
        cur = data["current"]
        stamp = datetime.fromisoformat(cur["time"])
        # Open-Meteo zwraca miejscowy czas modelu. Nie odczytuj starej próbki jako bieżącej.
        if abs((now.replace(tzinfo=None) - stamp).total_seconds()) > 3600:
            raise ValueError("Nieaktualna próbka")
        temp = number(cur["temperature_2m"])
        condition = CODES.get(cur.get("weather_code"))
        return "Teraz we Wrocławiu " + (condition + ", " if condition else "") + f"temperatura {temp} °C."
    day, offset = {"today": ("Dzisiaj", 0), "tomorrow": ("Jutro", 1), "later": ("Pojutrze", 2)}[period]
    daily = data["daily"]
    index = daily["time"].index((now.date() + timedelta(days=offset)).isoformat())
    low = number(daily["temperature_2m_min"][index])
    high = number(daily["temperature_2m_max"][index])
    condition = CODES.get(daily["weather_code"][index])
    text = f"{day} we Wrocławiu " + (condition + ", " if condition else "") + f"od {low} do {high} °C."
    probability = daily["precipitation_probability_max"][index]
    if type(probability) in (int, float) and 0 <= probability <= 100:
        text += f" Najwyższe prawdopodobieństwo opadów w ciągu dnia wynosi {round(probability)} procent."
    return text


class Weather:
    def __init__(self, fetch=fetch_forecast, clock=time.monotonic, now=None):
        self.fetch, self.clock = fetch, clock
        self.now = now or (lambda: datetime.now(ZONE))
        self.data = None
        self.saved_at = 0.0

    def answer(self, period):
        result = {"type": "answer", "source": "weather", "provider": "Open-Meteo"}
        if period == "unsupported":
            return {**result, "type": "clarify", "text": "Podaję pogodę dla Wrocławia. Zapytaj o teraz, dziś, jutro lub pojutrze."}
        now = self.now()
        if self.data is not None and self.clock() - self.saved_at < 600:
            try:
                return {**result, "text": describe(self.data, period, now), "cached": True}
            except (KeyError, IndexError, TypeError, ValueError):
                pass
        try:
            data = self.fetch()
            text = describe(data, period, now)
        except (OSError, UnicodeError, KeyError, IndexError, TypeError, ValueError):
            return {**result, "text": "Nie udało się pobrać prognozy dla Wrocławia z Open-Meteo. Spróbuj ponownie za chwilę.",
                    "available": False}
        self.data, self.saved_at = data, self.clock()
        return {**result, "text": text, "cached": False}

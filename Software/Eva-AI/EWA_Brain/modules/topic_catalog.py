"""Mapa nazw głosowych, typów wartości i dokładnych tematów MQTT z repozytorium."""
from __future__ import annotations

import json
import math
import os
import re
from pathlib import Path

from .calculator import integer
from .light_commands import can_change_lights, normalize, percent_from, raw_brightness, request_text

DEFAULT_FILE = Path(__file__).resolve().parents[1] / "config" / "mqtt_topics.json"
COLORS = {
    "czerwony": "FF0000", "zielony": "00FF00", "niebieski": "0000FF", "biały": "FFFFFF",
    "żółty": "FFFF00", "pomarańczowy": "FF8000", "fioletowy": "8000FF", "różowy": "FF0080",
    "turkusowy": "00FFFF", "czarny": "000000",
}
COLOR_WORDS = {form: rgb for name, rgb in COLORS.items()
               for form in (normalize(name), normalize(name)[:-1] + "o",
                            normalize(name)[:-1] + "e")}
KINDS = {"switch", "level", "integer", "number", "rgb", "enum"}
KEY = re.compile(r"[a-z][a-z0-9_]{0,79}")
TOPIC = re.compile(r"[^\s+#/\x00-\x1f]+(?:/[^\s+#/\x00-\x1f]+)*")
READ = r"(?:odczytaj|podaj|sprawdz|pokaz)(?: (?:stan|wartosc))?|stan|status|jaki jest|jaka jest|jaki|jaka|ile wynosi|czy dziala"
LEGACY = {f"{target}_{feature}" for target in ("shelf", "bed") for feature in ("power", "brightness")}


def locate_catalog(source=None):
    path = Path(source or os.environ.get("EVA_MQTT_CATALOG") or DEFAULT_FILE).expanduser()
    if path.is_dir():
        candidates = sorted(path.rglob(DEFAULT_FILE.name))
        if len(candidates) != 1:
            raise ValueError(f"W {path} znaleziono {len(candidates)} plików mqtt_topics.json. Wskaż jeden plik.")
        path = candidates[0]
    return path


def finite(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def decode_value(entry, payload):
    """Kanoniczna wartość otrzymana od urządzenia. Błędne dane nie zmieniają stanu."""
    kind = entry["type"]
    if kind == "rgb" and re.fullmatch(r"#?[0-9a-fA-F]{6}", payload):
        return payload.lstrip("#").upper()
    if kind == "enum" and payload in entry["values"]:
        return payload
    if kind == "switch" and payload in ("0", "1"):
        return int(payload)
    if kind in ("level", "integer", "number"):
        pattern = r"-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?" if kind == "number" else r"-?[0-9]+"
        if re.fullmatch(pattern, payload):
            value = float(payload) if kind == "number" else int(payload)
            low, high = (0, 255) if kind == "level" else (entry["min"], entry["max"])
            if low <= value <= high:
                return value
    raise ValueError(f"Nieprawidłowa wartość dla {entry['name']}.")


def spoken_value(entry, value):
    kind = entry["type"]
    if kind == "switch":
        return "włączone" if value else "wyłączone"
    if kind == "level":
        return f"{round(value * 100 / 255)} procent"
    if kind == "rgb":
        return next((name for name, rgb in COLORS.items() if rgb == value), "#" + value)
    if kind == "enum":
        return entry["values"][value]
    return f"{value:g} {entry.get('unit', '')}".strip()


def user_value(entry, text):
    kind = entry["type"]
    if kind == "level":
        return raw_brightness(percent_from(text))
    if kind == "rgb":
        text = COLOR_WORDS.get(text, text)
    elif kind == "switch":
        text = {"wlaczone": "1", "wylaczone": "0"}.get(text, text)
    elif kind == "enum":
        text = next((key for key, label in entry["values"].items() if text == normalize(label)), text)
    elif kind in ("integer", "number"):
        unit = entry.get("unit", "")
        suffix = r"(?:s|sekund(?:a|e|y)?)" if unit == "s" else re.escape(normalize(unit))
        if suffix:
            text = re.sub(r"\s*" + suffix + "$", "", text).strip()
        if re.fullmatch(r"[a-z ]+", text):
            text = str(integer(text.replace("dwie", "dwa").replace("jedna", "jeden").split()))
        text = text.replace(",", ".")
    return decode_value(entry, text)


class TopicCatalog:
    def __init__(self, path=None):
        self.path = locate_catalog(path)
        data = json.loads(self.path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1:
            raise ValueError("Katalog MQTT wymaga version=1.")
        self.entries = data.get("entries")
        if not isinstance(self.entries, dict) or not self.entries:
            raise ValueError("Brak entries w katalogu MQTT.")
        self.states, self.aliases = {}, {}
        used = set()
        for key, entry in self.entries.items():
            if (not KEY.fullmatch(key) or not isinstance(entry, dict) or not isinstance(entry.get("type"), str)
                    or entry["type"] not in KINDS or set(entry) - {
                        "name", "type", "aliases", "state", "set", "online", "min", "max", "unit", "values", "light_target"
                    }):
                raise ValueError(f"Niepoprawny wpis MQTT {key}.")
            if "light_target" in entry and entry["light_target"] not in ("bed", "shelf"):
                raise ValueError(f"Nieznany obwód LED w {key}.")
            names = entry.get("aliases", [])
            if not isinstance(names, list):
                raise ValueError(f"Pole aliases w {key} musi być listą.")
            for name in [entry.get("name"), *names]:
                if not isinstance(name, str) or not normalize(name):
                    raise ValueError(f"Pusta nazwa w {key}.")
                if self.aliases.setdefault(normalize(name), key) != key:
                    raise ValueError(f"Niejednoznaczna nazwa MQTT {name}.")
            for field in (("state", "set") if "set" in entry else ("state",)):
                topic = entry.get(field)
                if not isinstance(topic, str) or not TOPIC.fullmatch(topic) or topic in used:
                    raise ValueError(f"Niepoprawny lub powtórzony temat {key}.{field}.")
                used.add(topic)
            self.states[entry["state"]] = key
            if entry["type"] in ("integer", "number"):
                if not all(finite(entry.get(k)) for k in ("min", "max")) or entry["min"] > entry["max"]:
                    raise ValueError(f"Sprawdź zakres {key}.")
            if entry["type"] == "enum":
                values = entry.get("values")
                if not isinstance(values, dict) or not values or any(
                    not isinstance(v, str) or not v or not k or not k.isascii() for k, v in values.items()
                ):
                    raise ValueError(f"Brak poprawnych values dla {key}.")
            if not isinstance(entry.get("unit", ""), str):
                raise ValueError(f"Niepoprawna jednostka w {key}.")
        for key, entry in self.entries.items():
            if "online" in entry:
                if not isinstance(entry["online"], str):
                    raise ValueError(f"Niepoprawny odsyłacz online w {key}.")
                other = self.entries.get(entry["online"], {})
                if (other.get("type") != "enum" or not {"online", "offline"} <= other["values"].keys()
                        or other.get("online") or "set" in other):
                    raise ValueError(f"Sprawdź odsyłacz online w {key}.")
        self.online_keys = {e["online"] for e in self.entries.values() if "online" in e}
        self.special_names = tuple(name for name, key in self.aliases.items() if key not in LEGACY)

    def parse(self, utterance):
        text = request_text(utterance)
        if text in {"lista tematow mqtt", "pokaz tematy mqtt", "co obsluguje smartroom"}:
            return {"action": "list"}
        request = re.fullmatch(r"(?:" + READ + r") (.+)", text)
        question = re.fullmatch(r"czy (.+?) jest (?:wlaczon[aye]|aktywn[aye]|online)", text)
        setting = re.fullmatch(r"(?:ustaw|zmien) (.+) na (.+)", text)
        switch = re.fullmatch(r"(wlacz|wylacz|zapal|zgas|uruchom) (.+)", text)
        if request or question:
            name = (request or question)[1]
            if name in self.aliases:
                return {"action": "read", "key": self.aliases[name]}
        if (setting or switch) and can_change_lights(text):
            # Nazwa z przyimkiem „na półce” może sama zawierać separator.
            if setting:
                name, amount = setting.groups()
            else:
                name, amount = switch[2], "0" if switch[1] in ("wylacz", "zgas") else "1"
            key = self.aliases.get(name)
            if key:
                entry = self.entries[key]
                if "set" not in entry:
                    return {"error": f"{entry['name']} obsługuje tylko odczyt."}
                if switch and entry["type"] != "switch":
                    return {"error": f"Podaj wartość dla pozycji {entry['name']}."}
                try:
                    value = user_value(entry, amount)
                except ValueError:
                    detail = {"level": "0–100 procent", "rgb": "nazwę koloru albo sześć cyfr RGB",
                              "switch": "0 albo 1", "enum": ", ".join(entry.get("values", {}))}.get(entry["type"])
                    if detail is None:
                        detail = f"wartość od {entry['min']} do {entry['max']} {entry.get('unit', '')}".strip()
                    return {"error": f"{entry['name']}. Podaj {detail}."}
                return {"action": "write", "key": key, "value": value}
        # Nie pozwól, aby np. „wyłącz efekt tęczy jutro” stało się zwykłym „wyłącz półkę”.
        specific = (re.search(r"\b(?:kolor\w*|efekt\w*|oddychania|sterownik\w*)\b", text)
                    or any(f" {name} " in f" {text} " for name in self.special_names))
        if specific and re.search(r"\b(?:wlacz|wylacz|zgas|zapal|ustaw|zmien|podaj|odczytaj|sprawdz|uruchom)\b", text):
            return {"error": "Podaj jedno pełne polecenie z nazwą z katalogu, np. „odczytaj aktualny efekt”."}
        return None

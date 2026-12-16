"""Mapa nazw głosowych, typów wartości i dokładnych tematów MQTT z repozytorium."""
from __future__ import annotations

import json
import math
import os
import re
from pathlib import Path

from .calculator import integer
from .mqtt_phrases import COLORS, color_value, light_phrase
from .light_commands import can_change_lights, normalize, percent_from, raw_brightness, request_text

DEFAULT_FILE = Path(__file__).resolve().parents[1] / "config" / "mqtt_topics.json"
KINDS = {"switch", "button", "level", "integer", "number", "rgb", "enum"}
KEY = re.compile(r"[a-z][a-z0-9_]{0,79}")
TOPIC = re.compile(r"[^\s+#/\x00-\x1f]+(?:/[^\s+#/\x00-\x1f]+)*")
READ = r"(?:odczytaj|podaj|sprawdz|pokaz)(?: (?:stan|wartosc))?|stan|status|jaki jest|jaka jest|jaki|jaka|ile wynosi|czy dziala|czy jest wlaczon[aye]|czy jest aktywn[aye]"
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
    if kind == "button" and payload in ("0", "1"):
        return int(payload)
    if kind == "rgb" and re.fullmatch(r"#?[0-9a-fA-F]{6}", payload):
        return payload.lstrip("#").upper()
    if kind == "enum" and payload in entry["values"]:
        return payload
    if kind == "switch":
        for logical, wire in entry.get("payloads", {"0": "0", "1": "1"}).items():
            if payload == wire:
                return int(logical)
    if kind in ("level", "integer", "number"):
        pattern = r"-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?" if kind == "number" else r"-?[0-9]+"
        if re.fullmatch(pattern, payload):
            value = float(payload) if kind == "number" else int(payload)
            low, high = (0, 255) if kind == "level" else (entry["min"], entry["max"])
            if low <= value <= high:
                return value
    raise ValueError(f"Nieprawidłowa wartość dla {entry['name']}.")


def encode_value(entry, value):
    """Sprawdź wartość logiczną i wybierz dokładny payload z pliku JSON."""
    if entry["type"] == "button":
        if type(value) is not int or value != 1:
            raise ValueError("Przycisk wymaga pojedynczego impulsu 1; reset wykonuje sterownik.")
        return "1"
    if entry["type"] == "switch":
        if type(value) is not int or value not in (0, 1):
            raise ValueError("Przełącznik wymaga 0 lub 1.")
        return entry.get("payloads", {}).get(str(value), str(value))
    return str(decode_value(entry, str(value)))


def spoken_value(entry, value):
    kind = entry["type"]
    if kind == "button":
        return "cykl naciśnięcia trwa" if value else "cykl naciśnięcia zakończony"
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
    if kind == "button":
        if text in ("1", "jeden"):
            return 1
        raise ValueError("Przycisk przyjmuje tylko impuls 1.")
    if kind == "level":
        return raw_brightness(percent_from(text))
    if kind == "rgb":
        return color_value(text)
    elif kind == "switch":
        if text in ("1", "wlaczone", "wlaczony", "wlaczona", "on"):
            return 1
        if text in ("0", "wylaczone", "wylaczony", "wylaczona", "off"):
            return 0
        raise ValueError("Podaj stan przełącznika.")
    elif kind == "enum":
        text = next((key for key, label in entry["values"].items() if text in (normalize(label), normalize(key))), text)
    elif kind in ("integer", "number"):
        unit = entry.get("unit", "")
        if unit == "°":
            text = re.sub(r"\s*stop(?:ni|ien|nie|nia)$", "", text)
        suffix = r"(?:s|sekund(?:a|e|y)?)" if unit == "s" else re.escape(normalize(unit))
        if suffix:
            text = re.sub(r"\s*" + suffix + "$", "", text).strip()
        if re.fullmatch(r"[a-z ]+", text):
            text = str(integer(text.replace("dwie", "dwa").replace("jedna", "jeden").split()))
        text = text.replace(",", ".")
    return decode_value(entry, text)


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Powtórzony klucz w JSON MQTT: {key}.")
        result[key] = value
    return result


def entries_from(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_fields)
    if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1:
        raise ValueError("Katalog MQTT wymaga version=1.")
    if not isinstance(data.get("entries"), dict) or not data["entries"]:
        raise ValueError(f"Brak entries w {path.name}.")
    return data["entries"]


class TopicCatalog:
    def __init__(self, path=None):
        self.path = locate_catalog(path)
        self.entries = entries_from(self.path)
        self.extra_path = self.path.with_name("mqtt_extra.local.json")
        if self.path != self.extra_path and self.extra_path.exists():
            extra = entries_from(self.extra_path)
            if extra.keys() & self.entries.keys():
                raise ValueError("mqtt_extra.local.json zawiera klucz istniejący w głównym katalogu.")
            self.entries.update(extra)
        self.states, self.aliases, self.roles, self.groups = {}, {}, {}, {}
        used = set()
        for key, entry in self.entries.items():
            if (not KEY.fullmatch(key) or not isinstance(entry, dict) or not isinstance(entry.get("type"), str)
                    or entry["type"] not in KINDS or set(entry) - {
                        "name", "type", "aliases", "state", "set", "online", "min", "max", "unit", "values", "light_target",
                        "light_role", "payloads", "keep_one"
                    }):
                raise ValueError(f"Niepoprawny wpis MQTT {key}.")
            target = entry.get("light_target")
            if entry["type"] == "button" and ("set" not in entry or "light_target" in entry):
                raise ValueError(f"Przycisk {key} wymaga set i nie może należeć do grupy świateł.")
            if "light_target" in entry and (not isinstance(target, str) or not KEY.fullmatch(target) or target == "all"):
                raise ValueError(f"Nieznany obwód LED w {key}.")
            role = entry.get("light_role")
            if role is None and key in LEGACY and target == key.split("_")[0]:
                role = key.split("_")[1]  # zgodność z konfiguracją 2.0
            if role is not None:
                kinds = {"power": "switch", "brightness": "level", "color": "rgb"}
                if not target or not isinstance(role, str) or kinds.get(role) != entry["type"]:
                    raise ValueError(f"Sprawdź light_role i light_target w {key}.")
                slots = self.roles.setdefault(target, {})
                if role in slots:
                    raise ValueError(f"Powtórzona funkcja {role} w {target}.")
                slots[role] = key
            if "keep_one" in entry:
                group = entry["keep_one"]
                if not isinstance(group, str) or not KEY.fullmatch(group) or entry["type"] != "switch":
                    raise ValueError(f"Niepoprawna grupa w {key}.")
                self.groups.setdefault(group, []).append(key)
            if "payloads" in entry:
                wires = entry["payloads"]
                if (entry["type"] != "switch" or not isinstance(wires, dict) or set(wires) != {"0", "1"}
                        or wires["0"] == wires["1"] or any(not isinstance(v, str) or not v.isascii()
                        or not v.isprintable() or not 1 <= len(v) <= 128 for v in wires.values())):
                    raise ValueError(f"Niepoprawne payloads w {key}.")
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
        self.light_keys = {key for slots in self.roles.values() for role, key in slots.items()
                           if role in ("power", "brightness")}
        self.online_keys = {e["online"] for e in self.entries.values() if "online" in e}
        self.special_names = tuple(name for name, key in self.aliases.items() if key not in self.light_keys)

    def parse(self, utterance):
        text = request_text(utterance)
        if text in {"lista tematow mqtt", "pokaz tematy mqtt", "co obsluguje smartroom"}:
            return {"action": "list"}
        text = re.sub(r"^(wlacz|wylacz|zapal|zgas|ustaw|zmien) (?:mi )?(?:tylko|wylacznie) ", r"\1 ", text)
        request = re.fullmatch(r"(?:" + READ + r") (.+)", text)
        question = re.fullmatch(r"czy (.+?) (?:jest|sa) (?:wlaczon[aye]|wylaczon[aye]|aktywn[aye]|online|offline)", text)
        setting = re.fullmatch(r"(?:ustaw|zmien) (.+) na (.+)", text)
        switch = re.fullmatch(r"(wlacz|wylacz|zapal|zgas|uruchom|zaswiec|odpal)(?: mi)? (.+)", text)
        press = re.fullmatch(r"(?:przelacz|nacisnij|wcisnij)(?: mi)? (.+)", text)
        shining = re.fullmatch(r"czy (?:(.+?) (?:swieci|jest zapalon[ay])|swieci (.+))", text)
        if shining:
            key = self.aliases.get(shining[1] or shining[2])
            if key and self.entries[key]["type"] == "button":
                return {"action": "read", "key": key}
        if press and can_change_lights(text):
            key = self.aliases.get(press[1])
            if key and self.entries[key]["type"] == "button":
                return {"action": "write", "key": key, "value": 1}
        if request or question:
            name = (request or question)[1]
            if name in self.aliases:
                return {"action": "read", "key": self.aliases[name]}
            name = re.sub(r"^(?:stan|status|wartosc) ", "", name)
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
                if entry["type"] == "level" and re.search(r" (?:z|na) 255$| w skali ", amount):
                    raw = light_phrase(text, self.roles)
                    if raw:
                        return raw
                if "set" not in entry:
                    return {"error": f"{entry['name']} obsługuje tylko odczyt."}
                if switch and entry["type"] == "button":
                    return {"error": "Nie znam stanu światła tej lampki. Mogę nacisnąć jej przycisk. "
                            "Użyj komendy „przełącz” z nazwą lampki."}
                if switch and entry["type"] != "switch":
                    return {"error": f"Podaj wartość dla pozycji {entry['name']}."}
                try:
                    value = user_value(entry, amount)
                except ValueError:
                    detail = {"button": "1, aby wykonać jedno naciśnięcie", "level": "0–100 procent", "rgb": "nazwę koloru albo sześć cyfr RGB",
                              "switch": "0 albo 1", "enum": ", ".join(entry.get("values", {}))}.get(entry["type"])
                    if detail is None:
                        detail = f"wartość od {entry['min']} do {entry['max']} {entry.get('unit', '')}".strip()
                    return {"error": f"{entry['name']}. Podaj {detail}."}
                return {"action": "write", "key": key, "value": value}
        command = light_phrase(text, self.roles)
        if command:
            return command
        # Nie pozwól, aby np. „wyłącz efekt tęczy jutro” stało się zwykłym „wyłącz półkę”.
        specific = (re.search(r"\b(?:kolor\w*|efekt\w*|oddychania|sterownik\w*)\b", text)
                    or any(f" {name} " in f" {text} " for name in self.special_names))
        if specific and re.search(r"\b(?:wlacz|wylacz|zgas|zapal|zaswiec|odpal|ustaw|zmien|podaj|odczytaj|sprawdz|uruchom|przelacz|nacisnij|wcisnij)\b", text):
            return {"error": "Podaj jedno pełne polecenie z nazwą z katalogu, np. „odczytaj aktualny efekt”."}
        return None


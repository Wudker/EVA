"""Lokalna interpretacja barwy i surowej jasności. Tematy wybiera wyłącznie katalog."""
from __future__ import annotations

import re

from .calculator import integer
from .light_commands import can_change_lights, normalize, target_from

COLORS = {
    "czerwony": "FF0000", "zielony": "00FF00", "niebieski": "0000FF", "biały": "FFFFFF",
    "żółty": "FFFF00", "pomarańczowy": "FF8000", "fioletowy": "8000FF", "różowy": "FF0080",
    "turkusowy": "00FFFF", "czarny": "000000", "błękitny": "00BFFF", "granatowy": "000080",
    "limonkowy": "80FF00", "złoty": "FFD700", "purpurowy": "FF00FF", "ciepły biały": "FFD6A3",
    "zimny biały": "CBE2FF",
}
COLOR_WORDS = {normalize(name)[:-1] + ending: rgb for name, rgb in COLORS.items()
               for ending in ("y", "o", "e", "a", "ego") if not name.endswith("i")}
COLOR_WORDS.update({"niebieski": "0000FF", "niebieska": "0000FF", "niebieskie": "0000FF",
                    "niebiesko": "0000FF", "niebieskiego": "0000FF", "czerwien": "FF0000",
                    "zielen": "00FF00", "blekit": "00BFFF", "biel": "FFFFFF", "fiolet": "8000FF",
                    "roz": "FF0080", "turkus": "00FFFF", "zolc": "FFFF00", "granat": "000080",
                    "pomarancz": "FF8000", "magenta": "FF00FF", "cyjan": "00FFFF"})
HEX = re.compile(r"#?[a-f0-9]{6}")


def color_value(text):
    text = re.sub(r"^(?:kolor|kolorze|barwe|barwie) ", "", text)
    if text in COLOR_WORDS:
        return COLOR_WORDS[text]
    if HEX.fullmatch(text):
        return text.lstrip("#").upper()
    if text.startswith(("rgb ", "r g b ")):
        data = text.split("b ", 1)[1]
        if HEX.fullmatch(data):
            return data.lstrip("#").upper()
        # Wielowyrazowe liczby wymagają separatorów, np. „sto dwa, zero, sto”.
        parts = re.split(r"\s*,\s*| i ", data) if "," in data or " i " in data else data.split()
        if len(parts) == 3:
            channels = [integer(p.split()) for p in parts]
            if all(0 <= n <= 255 for n in channels):
                return "".join(f"{n:02X}" for n in channels)
    raise ValueError("Podaj nazwę koloru, kod HEX lub trzy liczby RGB od 0 do 255.")


def light_phrase(text, roles):
    """Obsłuż tylko rozpoznane kształty fraz. Nie wybieraj celu z historii."""
    reading = re.fullmatch(r"(?:jaki(?: jest)?|jaka(?: jest)?|odczytaj|podaj|sprawdz|pokaz) "
                           r"(kolor|barwe|jasnosc)(?: ma| maja| jest)? (.+)", text)
    if reading:
        role = "brightness" if reading[1] == "jasnosc" else "color"
        key = roles.get(target_from(reading[2]), {}).get(role)
        if key:
            return {"action": "read", "key": key}
    if not can_change_lights(text):
        return None
    match = re.fullmatch(r"(?:ustaw|zmien|daj|zrob|podswietl|zaswiec|zapal)(?: mi)? (.+)", text)
    if not match:
        return None
    body = match[1]
    raw = re.fullmatch(r"jasnosc (.+) (?:na|do) (?:surowo |wartosc |raw )?(.+?)"
                       r"(?: z 255| na 255| w skali (?:od )?0 (?:do )?255)", body)
    if raw:
        key = roles.get(target_from(raw[1]), {}).get("brightness")
        if key:
            try:
                value = integer(raw[2].split())
                if value <= 255:
                    return {"action": "write", "key": key, "value": value}
            except ValueError:
                pass
        return {"error": "Wskaż jeden pasek i podaj jasność od 0 do 255."}
    body = re.sub(r"\b(?:tylko|wylacznie) ", "", body)
    body = re.sub(r"^(?:(?:kolor|barwe) )?na (?!(?:pasku|tasmie|polce|szafce|lozku)\b)", "", body)
    # Dwa szyki: „kolor paska łóżka na czerwony” i „czerwony tylko na pasku łóżka”.
    pairs = []
    for split in re.finditer(r" (?:na|w kolorze|kolor na|kolor|barwe na|barwe) ", body):
        left, right = body[:split.start()], body[split.end():]
        pairs.append((left, right))
    words = body.split()
    for i in range(1, min(len(words), 7)):
        pairs.append((" ".join(words[i:]), " ".join(words[:i])))
        pairs.append((" ".join(words[:-i]), " ".join(words[-i:])))
    matched_color = False
    for label, amount in pairs:
        label = re.sub(r"^(?:kolor|barwe) | (?:kolor|barwe)$", "", label)
        amount = re.sub(r" (?:kolor|barwe)$", "", amount)
        try:
            rgb = color_value(amount)
        except ValueError:
            continue
        target = target_from(label)
        key = roles.get(target, {}).get("color")
        matched_color = True
        if key:
            return {"action": "write", "key": key, "value": rgb}
    if matched_color:
        return {"error": "Wskaż jeden pasek z obsługą koloru, np. „ustaw kolor przy łóżku na niebieski”."}
    # Nie pozwól modelowi zamienić wadliwego polecenia koloru w zmianę zasilania.
    if (re.search(r"\b(?:kolor\w*|barw\w*|rgb)\b|#|(?:^| )[0-9a-f]{6}(?: |$)", body)
            or any(t in COLOR_WORDS for t in words)):
        return {"error": "Podaj jeden pasek i kolor, np. „ustaw pasek przy łóżku na zielony”."}
    return None

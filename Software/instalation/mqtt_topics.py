#!/usr/bin/env python3
"""Wyświetl katalog MQTT lub porównaj tematy SmartRoom z literałami w jego MQTT.cpp."""
import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Eva-AI/EWA_Brain"))
from modules.topic_catalog import TopicCatalog, encode_value
from modules.light_commands import parse_command


def preview(catalog, text):
    """Podgląd deterministycznego parsera bez brokera, historii rozmowy i Ollamy."""
    cmd = catalog.parse(text) or parse_command(text)
    if not cmd or "error" in cmd:
        print((cmd or {}).get("error", "Brak kompletnego lokalnego polecenia MQTT."))
        return 1
    action = cmd["action"]
    if action == "list":
        print(", ".join(catalog.entries))
        return 0
    if "key" in cmd:
        keys = [cmd["key"]]
    else:
        target = cmd.get("target")
        role = "power" if action in ("power", "status") else "brightness"
        keys = [slots[role] for name, slots in catalog.roles.items()
                if target in ("all", name) and role in slots]
    if not keys or (action not in ("read", "status") and cmd.get("value") is None):
        print("Brakuje urządzenia lub wartości.")
        return 1
    for key in keys:
        entry = catalog.entries[key]
        if action in ("read", "status"):
            print("ODCZYT", entry["state"])
        elif "set" not in entry:
            print("Tylko odczyt", key)
            return 1
        elif action == "adjust_brightness":
            print("ZMIANA", entry["set"], f'{cmd["value"]:+} p.p. względem odczytu')
        else:
            print("ZAPIS", entry["set"], "→", encode_value(entry, cmd["value"]), "(retain=false)")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", nargs="?", help="plik lub lokalny katalog repozytorium z jednym mqtt_topics.json")
    parser.add_argument("--firmware", type=Path, action="append", help="Plik MQTT.cpp. Opcję można powtarzać.")
    parser.add_argument("--say", help="Pokaż plan polecenia offline bez połączenia MQTT.")
    args = parser.parse_args()
    catalog = TopicCatalog(args.source)
    declared = set()
    print(catalog.path)
    if catalog.extra_path.is_file() and catalog.extra_path != catalog.path:
        print("Rozszerzenie:", catalog.extra_path)
    if args.say is not None:
        print("Symulacja bez publikacji. Rzeczywista wysyłka zależy od stanu urządzenia.")
        return preview(catalog, args.say)
    for key, entry in catalog.entries.items():
        print(f"{key:23} {entry['name']}")
        for field in ("state", "set"):
            if field in entry:
                print(f"  {field:5} {entry[field]}")
                declared.add(entry[field])
    print(f"{len(declared)} tematów, {len(catalog.states)} odczytów, {len(declared)-len(catalog.states)} zapisów.")
    if args.firmware:
        source = "\n".join(f.read_text(encoding="utf-8-sig") for f in args.firmware)
        implemented = set(re.findall(r'"(smartroom/[^"\s]+)"', source))
        declared = {t for t in declared if t.startswith("smartroom/")}
        for topic in sorted(implemented - declared):
            print("Brak w katalogu:", topic)
        for topic in sorted(declared - implemented):
            print("Brak w firmware:", topic)
        if not implemented or declared != implemented:
            return 1
        print("Tematy smartroom/ zgodne z firmware.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError) as exc:
        print(f"Błąd katalogu MQTT: {exc}", file=sys.stderr)
        raise SystemExit(1)

#!/usr/bin/env python3
"""Wyświetl katalog MQTT lub porównaj tematy SmartRoom z literałami w jego MQTT.cpp."""
import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Eva-AI/EWA_Brain"))
from modules.topic_catalog import TopicCatalog


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", nargs="?", help="plik lub lokalny katalog repozytorium z jednym mqtt_topics.json")
    parser.add_argument("--firmware", type=Path, help="SmartRoom_Led_Strip/src/MQTT.cpp do porównania")
    args = parser.parse_args()
    catalog = TopicCatalog(args.source)
    declared = set()
    print(catalog.path)
    for key, entry in catalog.entries.items():
        print(f"{key:23} {entry['name']}")
        for field in ("state", "set"):
            if field in entry:
                print(f"  {field:5} {entry[field]}")
                declared.add(entry[field])
    print(f"{len(declared)} tematów, {len(catalog.states)} odczytów, {len(declared)-len(catalog.states)} zapisów.")
    if args.firmware:
        source = args.firmware.read_text(encoding="utf-8-sig")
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

#!/usr/bin/env python3
"""Update generated Ewa nodes by stable IDs; preserve unrelated flows and MQTT credentials."""
import argparse
import json
import os
from pathlib import Path
import tempfile
from datetime import datetime

from build_flow import build, uid
from modules.topic_catalog import TopicCatalog


def merge(existing, generated):
    if not isinstance(existing, list) or any(not isinstance(n, dict) or not isinstance(n.get("id"), str) for n in existing):
        raise ValueError("Niepoprawny plik przepływów Node-RED.")
    if len({n["id"] for n in existing}) != len(existing):
        raise ValueError("Powtórzone identyfikatory węzłów Node-RED.")
    new = {n["id"]: n for n in generated}
    routes = {(n["method"], n["url"]) for n in generated if n["type"] == "http in"}
    for n in existing:
        if n["id"] in new and n.get("type") != new[n["id"]]["type"]:
            raise ValueError("Konflikt typu węzła: " + n["id"])
        if n["id"] not in new and n.get("type") == "http in" and (n.get("method"), n.get("url")) in routes:
            raise ValueError("Inny przepływ zajmuje adres panelu: " + n["url"])
    result = []
    for n in existing:
        replacement = new.pop(n["id"], None)
        # Node-RED credentials refer to this broker ID; keep local broker settings.
        result.append(n if n["id"] == uid("broker") else replacement or n)
    result.extend(new.values())
    return result


def update(path, catalog=None):
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError("Wskaż istniejący zwykły plik flows.json.")
    before = path.read_bytes()
    data = merge(json.loads(before), build(catalog or TopicCatalog()))
    payload = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode()
    if before == payload:
        return None
    backup = path.with_name(path.name + ".before-remote-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    with backup.open("xb") as stream:
        os.fchmod(stream.fileno(), 0o600)
        stream.write(before)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        stream.write(payload)
    os.replace(stream.name, path)
    return backup


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("flows", type=Path)
    args = parser.parse_args()
    try:
        backup = update(args.flows)
        print("Panel zaktualizowany. Kopia:", backup) if backup else print("Panel jest aktualny.")
    except (ValueError, OSError) as exc:
        parser.exit(1, str(exc) + "\n")

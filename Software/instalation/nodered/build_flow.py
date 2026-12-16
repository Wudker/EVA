#!/usr/bin/env python3
"""Generuj importowalny przepływ z wbudowanych węzłów Node-RED i katalogu E.W.A."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "Eva-AI/EWA_Brain"))
from modules.topic_catalog import TopicCatalog


def uid(label):
    return hashlib.sha256(("ewa21/" + label).encode()).hexdigest()[:16]


def build(catalog):
    tab, broker = uid("tab"), uid("broker")
    nodes = [
        {"id": tab, "type": "tab", "label": "E.W.A. • SmartRoom", "disabled": False,
         "info": "Panel /ewa. Edytuj mqtt_topics.json i wygeneruj ponownie. Wysyłka bez retain."},
        {"id": broker, "type": "mqtt-broker", "name": "Mosquitto • Pi 3", "broker": "127.0.0.1",
         "port": "1883", "clientid": "", "autoConnect": True, "usetls": False, "protocolVersion": "4",
         "keepalive": "30", "cleansession": True, "autoUnsubscribe": True, "birthTopic": "", "closeTopic": "",
         "willTopic": "", "birthQos": "0", "closeQos": "0", "willQos": "0", "birthPayload": "",
         "closePayload": "", "willPayload": ""},
    ]

    def add(key, kind, name, x, y, wires=(), **props):
        nodes.append({"id": uid(key), "type": kind, "z": tab, "name": name, "x": x, "y": y,
                      "wires": [[uid(out)] for out in wires], **props})

    for i, (key, entry) in enumerate(catalog.entries.items()):
        add("in/" + key, "mqtt in", entry["name"], 180, 260 + 40 * i, ["router"], broker=broker,
            topic=entry["state"], qos="0", datatype="utf8", inputs=0, nl=False, rap=False, rh=0)
    add("status", "status", "Łączność MQTT", 180, 200, ["router"], scope=[uid("in/" + next(iter(catalog.entries)))])
    for url, method, name, target, y in (("/ewa", "get", "Panel", "page", 50),
                                       ("/ewa/data", "get", "Stany", "router", 100),
                                       ("/ewa/set", "post", "Polecenie", "router", 150)):
        add(url, "http in", name, 180, y, [target], url=url, method=method, upload=False, swaggerDoc="")
    html = (HERE / "panel.html").read_text(encoding="utf-8")
    page = ('msg.headers = {"Content-Type":"text/html; charset=utf-8","Cache-Control":"no-store",'
            '"X-Frame-Options":"DENY","X-Content-Type-Options":"nosniff"};\nmsg.payload = '
            + json.dumps(html, ensure_ascii=False) + ';\nreturn msg;')
    entries = {k: {a: b for a, b in v.items() if a != "aliases"} for k, v in catalog.entries.items()}
    router = "const entries = " + json.dumps(entries, ensure_ascii=False) + ";\n"
    router += (HERE / "router.js").read_text(encoding="utf-8")
    add("page", "function", "SmartRoom", 480, 50, ["reply"], func=page, outputs=1, libs=[])
    add("router", "function", "Katalog, stany i walidacja", 490, 260, ["reply", "publish"],
        func=router, outputs=2, initialize='context.set("states", {}); context.set("connected", false);', libs=[])
    add("reply", "http response", "Odpowiedź", 800, 100, statusCode="", headers={})
    add("publish", "mqtt out", "Wyślij polecenie", 800, 320, broker=broker, topic="", qos="0", retain="false")
    voice_y = 300 + 40 * len(catalog.entries)
    for method in ("get", "post"):
        add("voice/" + method, "http in", "Nasłuch " + method.upper(), 180, voice_y if method == "get" else voice_y + 40,
            ["voice/router"], url="/ewa/voice", method=method, upload=False, swaggerDoc="")
    add("voice/router", "function", "Polecenia nasłuchu", 470, voice_y + 20, ["reply", "voice/http"],
        func=(HERE / "voice_router.js").read_text(encoding="utf-8"), outputs=2, libs=[])
    add("voice/http", "http request", "Klient głosowy na Pi 3", 740, voice_y + 20, ["voice/reply"],
        method="use", ret="obj", paytoqs="ignore", url="http://127.0.0.1:8765/control", tls="",
        persist=False, proxy="", insecureHTTPParser=False, authType="", senderr=True, headers=[])
    add("voice/reply", "function", "Stan nasłuchu", 980, voice_y + 20, ["reply"],
        func=(HERE / "voice_reply.js").read_text(encoding="utf-8"), outputs=1, libs=[])
    add("voice/error", "catch", "Brak usługi głosowej", 740, voice_y + 80, ["voice/reply"],
        scope=[uid("voice/http")], uncaught=False)
    return nodes


def write_output(path, data, managed=False):
    """Przy automatycznej instalacji ruszaj tylko własną, nieedytowaną wersję."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tag = path.with_name(".ewa-flow.sha256")
    if managed and (path.exists() or path.is_symlink()):
        if path.is_symlink() or not tag.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != tag.read_text().strip():
            print("Pozostawiam obecne przepływy Node-RED. Import ręczny z pliku smartroom.json.")
            return False
    payload = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode()
    if path.exists() and path.read_bytes() == payload:
        return False
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
        output.write(payload)
    os.replace(output.name, path)
    if managed:
        tag.write_text(hashlib.sha256(payload).hexdigest() + "\n")
    print("Zapisano przepływ", path)
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--catalog", type=Path)
    parser.add_argument("--managed", action="store_true")
    args = parser.parse_args()
    write_output(args.output, build(TopicCatalog(args.catalog)), args.managed)


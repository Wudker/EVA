"""Przenoszenie lokalnych ustawień po przeniesieniu programów do Software/."""
import argparse
import json
import os
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

SOFTWARE = Path(__file__).resolve().parents[2]
HAND = "Eva-hand/"
BRAIN = "Eva-AI/EWA_Brain/"
FILES = {
    "pi3": [HAND + "audio.local.json", HAND + "api.key"],
    "pi5": [BRAIN + name for name in ("config/api.key", "config/mqtt.local.json", "config/Modelfile",
                                       "memory/projects.json", "memory/projects.json.bak", "memory/conversations.db")],
}


def migrate(role, software=SOFTWARE):
    for name in FILES[role]:
        old, new = software.parent / name, software / name
        if new.exists() or not old.is_file():
            continue
        new.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=new.parent) as stage:
            if name.endswith(".db"):
                with closing(sqlite3.connect(old.resolve().as_uri() + "?mode=ro", uri=True)) as src:
                    with closing(sqlite3.connect(stage.name)) as dst:
                        src.backup(dst)
            else:
                with old.open("rb") as source:
                    shutil.copyfileobj(source, stage)
                stage.flush()
            os.link(stage.name, new)
        print("Skopiowano lokalny plik:", name)
    if role == "pi3":
        name = "models/vosk-model-small-pl-0.22"
        old, new = software.parent / HAND / name, software / HAND / name
        if (old / "am/final.mdl").is_file() and (old / "conf/mfcc.conf").is_file() and not new.exists():
            new.parent.mkdir(exist_ok=True)
            with tempfile.TemporaryDirectory(dir=new.parent) as tmp:
                stage = Path(tmp) / "model"
                shutil.copytree(old, stage)
                stage.rename(new)


def audio_config():
    path = SOFTWARE / HAND / "audio.local.json"
    if not path.exists():
        device = "plughw:CARD=seeed2micvoicec,DEV=0"
        with path.open("x") as stream:
            json.dump({"device": device, "output_device": device}, stream, indent=2)
            stream.write("\n")


def mqtt_config():
    import sys
    sys.path.insert(0, str(SOFTWARE / "instalation"))
    from configure_mqtt import read_key, read_config, save_private, validate_config
    import secrets
    import socket
    config_dir = SOFTWARE / BRAIN / "config"
    path = config_dir / "mqtt.local.json"
    if not path.exists():
        values = validate_config({"host": "10.77.77.2", "port": 1883, "username": "", "password": ""})
        save_private(path, json.dumps(values, indent=2) + "\n")
    else:
        values = read_config(path)
        if not values:
            raise ValueError("Sprawdź istniejący mqtt.local.json.")
        if values["host"] == "192.168.0.34":
            try:
                with socket.create_connection(("10.77.77.2", values["port"]), timeout=2):
                    pass
            except OSError:
                pass
            else:
                values["host"] = "10.77.77.2"
                save_private(path, json.dumps(values, indent=2) + "\n")
        if values["host"] != "10.77.77.2":
            print("Pi 5 używa dotychczasowego adresu brokera:", values["host"],
                  "(na nowej sieci wybierz 10.77.77.2 przez configure_mqtt.py).")
    key = config_dir / "api.key"
    if not read_key(key):
        save_private(key, secrets.token_urlsafe(32) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("role", choices=("pi3", "pi5"))
    parser.add_argument("--defaults", action="store_true")
    args = parser.parse_args()
    migrate(args.role)
    if args.defaults:
        (audio_config if args.role == "pi3" else mqtt_config)()

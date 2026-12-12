#!/usr/bin/env python3
"""Prywatna, szyfrowana kopia konfiguracji jednej malinki."""
import argparse
import io
import os
import secrets
import subprocess
import sys
import tempfile
import zipfile
import node_files
from contextlib import contextmanager, nullcontext
from datetime import datetime
from pathlib import Path

from app_files import BRAIN, HAND, SOFTWARE, migrate
from system_state import destination, unpack

sys.path.insert(0, str(SOFTWARE / "instalation"))
import state

SYSTEM_TOOL = Path(__file__).with_name("system_state.py")
BACKUPS = Path.home() / "ewa-backups"
PRIVATE = {"pi3": {"audio.json": SOFTWARE / HAND / "audio.local.json", "api.key": SOFTWARE / HAND / "api.key"},
           "pi5": {"mqtt.json": SOFTWARE / BRAIN / "config/mqtt.local.json", "api.key": SOFTWARE / BRAIN / "config/api.key",
                   "google.json": Path.home() / ".config/ewa/google/token.json"}}


for mapping in PRIVATE.values():
    mapping["mqtt_extra.json"] = SOFTWARE / BRAIN / "config/mqtt_extra.local.json"


@contextmanager
def pause_brain():
    active = subprocess.run(["systemctl", "is-active", "--quiet", "ewa-brain"]).returncode == 0
    try:
        if active:
            subprocess.run(["sudo", "systemctl", "stop", "ewa-brain"], check=True)
        yield
    finally:
        if active:
            subprocess.run(["sudo", "systemctl", "start", "ewa-brain"], check=True)


def backup(role, tmp):
    raw = tmp / "snapshot.zip"
    with (tmp / "system.zip").open("wb") as target:
        subprocess.run(["sudo", "/usr/bin/python3", SYSTEM_TOOL, "backup", role], stdout=target, check=True)
    with zipfile.ZipFile(raw, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("role", role)
        archive.write(tmp / "system.zip", "system.zip")
        if role == "pi3":
            node_files.collect(archive)
        for name, path in PRIVATE[role].items():
            if path.is_file():
                archive.write(path, name)
        if role == "pi5":
            archive.write(state.backup(SOFTWARE, tmp), "brain.tar.gz")
    # Check that our own size bounds admit the full snapshot before encrypting it.
    with raw.open("rb") as stream:
        limit = 340 * 1024 * 1024
        with zipfile.ZipFile(stream) as archive:
            if sum(entry.file_size for entry in archive.infolist()) > limit:
                raise ValueError("Kopia przekracza 340 MiB.")
    BACKUPS.mkdir(mode=0o700, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = BACKUPS / f"ewa-recovery-{role}-{stamp}-{secrets.token_hex(3)}.gpg"
    with tempfile.TemporaryDirectory(dir=BACKUPS) as stage:
        encrypted = Path(stage) / "backup.gpg"
        subprocess.run(["gpg", "--symmetric", "--cipher-algo", "AES256", "--output", encrypted, raw], check=True)
        encrypted.chmod(0o600)
        os.replace(encrypted, dest)
    print("Zaszyfrowana kopia:", dest, flush=True)
    return dest


def restore(role, source, tmp):
    raw = tmp / "restore.zip"
    subprocess.run(["gpg", "--output", raw, "--decrypt", source], check=True)
    with raw.open("rb") as stream:
        files = unpack(stream, limit=340 * 1024 * 1024)
    flows = node_files.checked(files, role)
    for name in flows:
        del files[node_files.PREFIX + name]
    required = {"system.zip", "role"} | ({"brain.tar.gz"} if role == "pi5" else set())
    if (files.get("role") != role.encode() or not required <= files.keys()
            or files.keys() - (required | PRIVATE[role].keys())):
        raise ValueError("Kopia jest uszkodzona lub pochodzi z drugiej malinki.")
    system_path = tmp / "from-system.zip"
    system_path.write_bytes(files["system.zip"])
    for name in unpack(io.BytesIO(files["system.zip"])):
        destination(role, name)
    if role == "pi5":
        brain = tmp / "from-brain.tar.gz"
        brain.write_bytes(files["brain.tar.gz"])
        state.verified_payload(brain)
    print("Przed przywróceniem zapisuję bieżące ustawienia.", flush=True)
    with tempfile.TemporaryDirectory(dir=tmp) as pre:
        backup(role, Path(pre))
    with system_path.open("rb") as sysfiles:
        subprocess.run(["sudo", "/usr/bin/python3", SYSTEM_TOOL, "restore", role], stdin=sysfiles, check=True)
    with pause_brain() if role == "pi5" else nullcontext():
        if role == "pi5":
            state.restore(SOFTWARE, brain)
        for name, path in PRIVATE[role].items():
            if name in files:
                path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                fd, stage = tempfile.mkstemp(dir=path.parent)
                try:
                    with os.fdopen(fd, "wb") as stream:
                        stream.write(files[name])
                    os.replace(stage, path)
                finally:
                    Path(stage).unlink(missing_ok=True)
    if flows:
        node_files.restore(flows)
    print("Przywrócono konfigurację", role, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("backup", "restore"))
    parser.add_argument("role", choices=("pi3", "pi5"))
    parser.add_argument("archive", nargs="?", type=Path)
    args = parser.parse_args()
    if (args.action == "restore") != bool(args.archive):
        parser.error("Podaj plik .gpg tylko przy przywracaniu.")
    os.umask(0o077)
    if os.isatty(0):
        os.environ["GPG_TTY"] = os.ttyname(0)
    migrate(args.role)
    with tempfile.TemporaryDirectory(prefix="ewa-recovery-") as temp:
        if args.action == "backup":
            backup(args.role, Path(temp))
        else:
            restore(args.role, args.archive, Path(temp))


if __name__ == "__main__":
    main()

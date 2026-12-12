"""Wyłącznie pliki użytkownika Node-RED. Bez node_modules, dowiązań i obcych ścieżek."""
from pathlib import Path
import os
import re
import tempfile

DATA = Path.home() / ".node-red"
FIXED = {"settings.js", ".config.runtime.json", "package.json", "package-lock.json",
         ".ewa-managed", ".ewa-flow.sha256"}
PREFIX = "node-red/"


def supported(name):
    return name in FIXED or bool(re.fullmatch(r"flows(?:_[A-Za-z0-9._-]+)?\.json", name))


def collect(archive, directory=DATA):
    if not directory.is_dir() or directory.is_symlink():
        return
    for path in directory.iterdir():
        if supported(path.name) and not path.is_symlink() and path.is_file():
            archive.write(path, PREFIX + path.name)


def checked(files, role):
    result = {}
    for key, data in files.items():
        if key.startswith(PREFIX):
            name = key.removeprefix(PREFIX)
            if role != "pi3" or not supported(name):
                raise ValueError("Niedozwolony plik Node-RED w kopii.")
            result[name] = data
    return result


def restore(files, directory=DATA):
    if not files:
        return
    # Własne przepływy mogą zawierać kod. Nie aktywuj ich w obcej lub zajętej instalacji.
    empty = not directory.is_symlink() and (not directory.exists() or
                                            (directory.is_dir() and not any(directory.iterdir())))
    managed = empty and ".ewa-managed" in files
    if managed:
        directory.mkdir(mode=0o700, exist_ok=True)
    else:
        directory = Path(tempfile.mkdtemp(prefix="ewa-node-red-restore-", dir=directory.parent))
        print("Zachowano bieżącą instalację. Pliki Node-RED do ręcznego importu:", directory)
    for name, data in files.items():
        if not supported(name):
            raise ValueError("Nieznany plik Node-RED.")
        with (directory / name).open("xb") as target:
            os.fchmod(target.fileno(), 0o600)
            target.write(data)
    if "package.json" in files:
        print("Jeżeli używasz dodatkowych węzłów, odtwórz ich zależności npm w", directory)
    return directory

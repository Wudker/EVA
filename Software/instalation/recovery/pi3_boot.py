"""Przygotuj konfigurację startową Pi 3 A+ na Raspberry Pi OS."""
import argparse
import os
import shutil
import stat
import tempfile
from pathlib import Path


def add_overlays(path, entries):
    original = path.read_text()
    section = "all"
    present = set()
    for line in original.splitlines():
        content = line.partition("#")[0].strip()
        if content.startswith("[") and content.endswith("]"):
            section = content[1:-1]
        elif section in ("all", "pi3", "pi3+"):
            present.add(content)
    missing = [entry for entry in entries if entry not in present]
    if not missing:
        return
    backup = path.with_name("config.txt.before-ewa")
    if not backup.exists():
        shutil.copyfile(path, backup)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".ewa-config-")
    try:
        with os.fdopen(fd, "w") as stream:
            stream.write(original.rstrip("\n") + "\n\n[all]\n# E.W.A. recovery\n" + "\n".join(missing) + "\n")
        os.chmod(name, stat.S_IMODE(path.stat().st_mode))
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("boot", type=Path)
    parser.add_argument("overlays", nargs="+")
    args = parser.parse_args()
    add_overlays(args.boot / "config.txt", args.overlays)

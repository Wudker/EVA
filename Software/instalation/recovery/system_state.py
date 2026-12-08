"""Uprzywilejowana część kopii. Czyta i zapisuje tylko pliki z listy dla danej roli."""
import io
import os
import pwd
import re
import stat
import subprocess
import sys
import tempfile
import zipfile
from contextlib import contextmanager
from pathlib import Path, PurePosixPath

ETC = Path("/etc")
BROKER_DB = Path("/var/lib/mosquitto/mosquitto.db")
LIMIT = 192 * 1024 * 1024


def destination(role, name):
    parts = PurePosixPath(name).parts
    if not parts or name != "/".join(parts) or name.startswith("/") or ".." in parts:
        raise ValueError("Niepoprawna ścieżka w kopii systemowej.")
    if len(parts) == 2 and parts[0] == "wifi" and parts[1].endswith(".nmconnection"):
        return ETC / "NetworkManager/system-connections" / parts[1], "root"
    if role == "pi3" and len(parts) >= 2 and parts[0] == "broker" and all(
            re.fullmatch(r"[a-zA-Z0-9._ -]+", p) for p in parts[1:]):
        return ETC.joinpath("mosquitto", *parts[1:]), "broker-config"
    if role == "pi3" and name == "broker-db":
        return BROKER_DB, "broker-db"
    private = {"pi3": {"mixer.state", "home-ssid"}, "pi5": {"ap.pass"}}
    if name in private[role]:
        return ETC / "ewa-recovery" / name, "root"
    raise ValueError("Nieznany składnik kopii: " + name)


def unpack(stream, limit=LIMIT):
    result = {}
    total = 0
    with zipfile.ZipFile(stream) as archive:
        for info in archive.infolist():
            total += info.file_size
            if (info.filename in result or info.is_dir() or total > limit or
                    stat.S_ISLNK(info.external_attr >> 16)):
                raise ValueError("Uszkodzona lub zbyt duża kopia.")
            result[info.filename] = archive.read(info)
    return result


@contextmanager
def paused(unit, resume=True):
    active = subprocess.run(["systemctl", "is-active", "--quiet", unit]).returncode == 0
    try:
        if active:
            subprocess.run(["systemctl", "stop", unit], check=True)
        yield
    finally:
        if active and resume:
            subprocess.run(["systemctl", "start", unit], check=True)


def safe_path(path):
    if path.resolve() != path:
        raise ValueError("Plik lub jego katalog jest dowiązaniem: " + str(path))


def collect(role):
    names = [("wifi/" + p.name, p) for p in (ETC / "NetworkManager/system-connections").glob("*.nmconnection")]
    # Netplan on some Pi images generates keyfiles in /run. On a clean
    # install, NetworkManager can load the same profile from /etc.
    existing = {name for name, _ in names}
    for path in Path("/run/NetworkManager/system-connections").glob("netplan-*.nmconnection"):
        name = "wifi/" + path.name
        if name not in existing:
            names.append((name, path))
    if role == "pi3":
        root = ETC / "mosquitto"
        names.extend(("broker/" + p.relative_to(root).as_posix(), p) for p in root.rglob("*")
                     if p.is_file() and not p.is_symlink())
        names.append(("broker-db", BROKER_DB))
    for name in (("mixer.state", "home-ssid") if role == "pi3" else ("ap.pass",)):
        names.append((name, ETC / "ewa-recovery" / name))
    result = {}
    total = 0
    for name, path in names:
        if path.is_file():
            destination(role, name)
            safe_path(path)
            total += path.stat().st_size
            if total > LIMIT:
                raise ValueError("Pliki systemowe przekraczają 192 MiB.")
            result[name] = path.read_bytes()
    if role == "pi3" and Path("/proc/asound/seeed2micvoicec").exists():
        with tempfile.TemporaryDirectory() as tmp:
            snapshot = Path(tmp) / "alsa.state"
            subprocess.run(["alsactl", "-f", str(snapshot), "store", "seeed2micvoicec"], check=True)
            result["mixer.state"] = snapshot.read_bytes()
    return result


def install_file(path, data, kind):
    safe_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, filename = tempfile.mkstemp(dir=path.parent, prefix=".ewa-")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            if kind.startswith("broker"):
                account = pwd.getpwnam("mosquitto")
                os.fchown(stream.fileno(), account.pw_uid if kind == "broker-db" else 0, account.pw_gid)
                os.fchmod(stream.fileno(), 0o600 if kind == "broker-db" else 0o640)
        os.replace(filename, path)
    finally:
        Path(filename).unlink(missing_ok=True)


def main(action, role):
    from contextlib import nullcontext
    if role not in ("pi5", "pi3") or os.geteuid() != 0:
        raise ValueError("Wymagana rola pi3/pi5 i sudo.")
    if action == "backup":
        with paused("mosquitto") if role == "pi3" else nullcontext():
            contents = collect(role)
        with zipfile.ZipFile(sys.stdout.buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, data in contents.items():
                archive.writestr(name, data)
    elif action == "restore":
        contents = unpack(sys.stdin.buffer)
        paths = {name: destination(role, name) for name in contents}
        for path, _ in paths.values():
            safe_path(path)
        # When restoring before first install, a previous managed listener would
        # conflict with a restored custom listener. Preserve all unrelated files.
        managed = ETC / "mosquitto/conf.d/50-ewa-recovery.conf"
        restore_managed = contents.get("broker/conf.d/50-ewa-recovery.conf", b"").startswith(b"# EWA recovery\n")
        guarded = Path("/etc/systemd/system/mosquitto.service.d/ewa-lan.conf").is_file()
        with paused("mosquitto", resume=not restore_managed or guarded) if role == "pi3" else nullcontext():
            if (role == "pi3" and "broker/mosquitto.conf" in contents and
                    "broker/conf.d/50-ewa-recovery.conf" not in contents and managed.exists()
                    and managed.read_bytes().startswith(b"# EWA recovery\n")):
                managed.unlink()
            for name, (path, kind) in paths.items():
                install_file(path, contents[name], kind)
        if "mixer.state" in contents:
            Path("/var/lib/ewa-recovery/mixer-loaded").unlink(missing_ok=True)
        subprocess.run(["nmcli", "connection", "reload"], check=True)
    else:
        raise ValueError("Nieznana operacja.")


if __name__ == "__main__":
    main(*sys.argv[1:])

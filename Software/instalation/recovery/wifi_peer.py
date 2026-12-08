"""Jedna próba połączenia na Pi 3 przez prywatny kabel USB."""
import base64
import hashlib
import json
import os
import secrets
import socket
import sys
import subprocess
from pathlib import Path

from wifi_nm import TIMEOUT, Wifi, validate

USB5, USB3, PORT = "10.77.77.1", "10.77.77.2", 8772
PAIR_KEY = Path(os.environ.get("EWA_WIFI_KEY", "/etc/ewa-recovery/pair.key"))


def cipher():
    from cryptography.fernet import Fernet
    key = PAIR_KEY.read_bytes().strip()
    if len(key) < 32:
        raise ValueError("Brak wspólnego klucza.")
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(b"EWA/WiFi/v1\0" + key).digest()))


def line(stream):
    data = stream.readline(4097)
    if len(data) > 4096 or not data.endswith(b"\n"):
        raise ValueError("Niekompletna wiadomość.")
    return data[:-1]


def send(stream, box, message):
    stream.write(box.encrypt(json.dumps(message).encode()) + b"\n")


def receive(stream, box):
    return json.loads(box.decrypt(line(stream)))


def provision(ssid, password):
    """ok / rejected / unavailable. A missing Pi 3 never blocks local recovery."""
    from cryptography.fernet import InvalidToken
    try:
        box = cipher()
        with socket.create_connection((USB3, PORT), timeout=3, source_address=(USB5, 0)) as conn:
            conn.settimeout(TIMEOUT + 25)
            with conn.makefile("rwb", buffering=0) as stream:
                challenge = line(stream).decode("ascii")
                if len(challenge) != 48:
                    return "unavailable"
                send(stream, box, [challenge, ssid, password])
                nonce, result = receive(stream, box)
                if nonce == challenge and result in ("ok", "rejected"):
                    return result
    except (OSError, ValueError, InvalidToken):
        pass
    return "unavailable"


def serve():
    import fcntl
    # StandardInput=socket supplies the already accepted systemd connection.
    with socket.socket(fileno=0) as conn:
        if conn.getpeername()[0] != USB5 or conn.getsockname()[0] != USB3:
            return
        conn.settimeout(8)
        box = cipher()
        with conn.makefile("rwb", buffering=0) as stream:
            challenge = secrets.token_hex(24)
            stream.write(challenge.encode("ascii") + b"\n")
            nonce, ssid, password = receive(stream, box)
            if not secrets.compare_digest(challenge, nonce):
                return
            validate(ssid, password)
            with open("/run/ewa-wifi-peer.lock", "a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                try:
                    Wifi().trial(ssid, password)
                    result = "ok"
                    try:
                        subprocess.run(["/etc/NetworkManager/dispatcher.d/90-ewa-smartroom",
                                        "wlan0", "up", "--enroll"], timeout=12, check=False)
                    except (OSError, subprocess.SubprocessError):
                        print("Sprawdź stały adres SmartRoom na Pi 3.", file=sys.stderr)
                except Exception:
                    result = "rejected"
                send(stream, box, [challenge, result])


if __name__ == "__main__":
    try:
        serve()
    except Exception as exc:
        # Keep PSKs, tokens and D-Bus payloads out of the system journal.
        print("Żądanie USB zakończone:", type(exc).__name__, file=sys.stderr)
        sys.exit(1)

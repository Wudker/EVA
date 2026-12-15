"""Private status pipe and one-shot recording trigger for the Pi 3 panel service."""
import fcntl
import json
import os
import signal

_trigger = False


def managed():
    return "EWA_VOICE_STATUS_FD" in os.environ


def configure():
    if managed():
        signal.signal(signal.SIGUSR1, _requested)


def _requested(signum, frame):
    global _trigger
    _trigger = True


def take_trigger():
    global _trigger
    value, _trigger = _trigger, False
    return value


def report(state, detail=""):
    if not managed():
        return
    try:
        data = json.dumps({"state": state, "detail": str(detail)[:300]}, ensure_ascii=True) + "\n"
        os.write(int(os.environ["EWA_VOICE_STATUS_FD"]), data.encode("ascii"))
    except (OSError, ValueError):
        pass


def microphone_lock(path):
    handle = path.open("a")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        raise RuntimeError("Mikrofon jest już używany przez inną uruchomioną Ewę. Zakończ poprzedni program.")
    return handle

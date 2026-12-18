#!/usr/bin/env python3
"""Samodzielny budzik świetlny E.W.A. dla Pi 5. Bez nasłuchu i bez modelu AI."""
from __future__ import annotations

import argparse
from dataclasses import asdict, replace
from datetime import date, datetime, timedelta
import fcntl
import json
import os
from pathlib import Path
import sys
import tempfile
import time

BRAIN = Path(__file__).resolve().parent / "Software/Eva-AI/EWA_Brain"
sys.path.insert(0, str(BRAIN))
from modules.calendar_auth import CalendarError, LoginRequired
from modules.morning_plan import LEAD, UTC, ZONE, Plan, make_plan, scene
from modules.smartroom import MQTTLights, read_config

STATE = Path.home() / ".local/state/ewa/wake_alarm.json"
MQTT = BRAIN / "config/mqtt.local.json"
RECHECK = timedelta(minutes=15)
FINAL_CHECK = timedelta(minutes=2)
GRACE = timedelta(minutes=3)
ERRORS = (CalendarError, OSError, ValueError, KeyError, TypeError, IndexError, AttributeError)
RESULTS = {
    "confirmed": "Sterownik przyjął sekwencję.",
    "sent_unconfirmed": "Wysłano bez potwierdzenia ESP. Nie powtarzam, żeby nie zacząć od nowa.",
    "rejected": "Sterownik odrzucił sekwencję. Sprawdź firmware SmartRoom.",
    "offline": "Brak łączności z MQTT lub ESP.",
    "failed": "Nie udało się wysłać sekwencji.",
    "missed": "Minęło okno startu alarmu.",
    "sending": "Wysyłka rozpoczęta. Po restarcie nie ponawiam niepewnej transmisji.",
}


def save(plan, path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".wake-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(asdict(plan), file, default=lambda v: v.isoformat())
            file.flush()
            os.fsync(file.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def load(path):
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))

    def stamp(key):
        value = datetime.fromisoformat(data[key])
        if value.tzinfo is None:
            raise ValueError("Brak strefy czasu.")
        return value.astimezone(UTC)

    plan = Plan(date.fromisoformat(data["day"]), stamp("sun"), data["source"],
                stamp("event") if data["event"] else None, stamp("checked"), data["result"])
    if (plan.sun.astimezone(ZONE).date() != plan.day
            or (plan.event and (plan.event >= plan.sun or plan.event.astimezone(ZONE).date() != plan.day))
            or plan.result not in {"", *RESULTS}):
        raise ValueError("Niepoprawny plan.")
    return plan


def send(test=False):
    config = read_config(MQTT)
    if not config:
        raise ValueError("Brak mqtt.local.json.")
    lights = MQTTLights(config, timeout=5.0)
    try:
        return lights.execute({"action": "scene", "scene": scene(test)})["device_status"]
    finally:
        lights.close()


def target_day(now):
    local = now.astimezone(ZONE)
    if local.hour >= 20:
        return local.date() + timedelta(days=1)
    if local.hour < 9:
        return local.date()
    return None


def now_utc():
    return datetime.now(UTC)


class Alarm:
    def __init__(self, path=STATE):
        self.path = path
        self.plan = load(path)
        self.retry_after = None

    def remember(self, plan):
        save(plan, self.path)
        self.plan = plan

    def refresh(self, day, now):
        try:
            fresh = make_plan(day, now, self.plan)
        except ERRORS as exc:
            self.retry_after = now + (RECHECK if isinstance(exc, LoginRequired) else FINAL_CHECK)
            detail = str(exc) if isinstance(exc, CalendarError) else "Sprawdź sieć i zegar Pi 5."
            print("Błąd odczytu kalendarza.", detail,
                  "Zachowuję plan na tę noc." if self.plan else "Brak zapisanego planu na tę noc.")
            return
        self.retry_after = None
        if not self.plan or (fresh.event, fresh.sun, fresh.source) != (
                self.plan.event, self.plan.sun, self.plan.source):
            print(fresh.summary())
        self.remember(fresh)

    def publish(self):
        plan = self.plan
        # Zapis przed MQTT zabezpiecza przed podwójnym startem po restarcie.
        self.remember(replace(plan, result="sending"))
        try:
            status = send()
        except (OSError, ValueError, ImportError, RuntimeError):
            status = "failed"
        print(RESULTS[status])
        if status in ("offline", "failed"):
            self.remember(plan)
            return 15
        self.remember(replace(plan, result=status))
        return 60

    def tick(self):
        """Zwróć czas do kolejnego sprawdzenia. Żadnego czekania na koniec sceny."""
        now = now_utc()
        day = target_day(now)
        if day is None:
            return 60
        if self.plan and self.plan.day != day:
            self.plan = None
            self.retry_after = None
        plan = self.plan
        if plan and (plan.result or (not plan.start and now > plan.sun - LEAD + GRACE)):
            return 60
        # Ostatnia kontrola dwie minuty wcześniej. Przy starcie używamy gotowego planu.
        due = plan.start if plan else None
        final = due and plan.checked < due - FINAL_CHECK <= now
        regular = not plan or now - plan.checked >= RECHECK or now < plan.checked
        if (regular or final) and (not self.retry_after or now >= self.retry_after):
            if not due or due - now > timedelta(seconds=20) or now - plan.checked >= RECHECK:
                self.refresh(day, now)
                plan = self.plan
                now = now_utc()
        if not plan or not plan.start:
            return 60
        remaining = (plan.start - now).total_seconds()
        if remaining > 0:
            return min(60, remaining)
        if remaining < -GRACE.total_seconds():
            self.remember(replace(plan, result="missed"))
            print(RESULTS["missed"])
            return 60
        return self.publish()


def run():
    STATE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with STATE.with_suffix(".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("Budzik E.W.A. już działa.") from None
        alarm = Alarm()
        print("Budzik aktywny. Planowanie od 20:00 czasu polskiego.")
        while True:
            time.sleep(alarm.tick())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preview", nargs="?", const="jutro", choices=["dzis", "jutro"],
                      help="Sprawdź kalendarz bez włączania LED i zmiany planu.")
    mode.add_argument("--test", action="store_true", help="Włącz LED łóżka na 30 + 10 sekund.")
    mode.add_argument("--status", action="store_true", help="Pokaż ostatni zapis bez połączenia z siecią.")
    mode.add_argument("--run", action="store_true", help="Tryb usługi systemd.")
    args = parser.parse_args()
    try:
        if args.preview:
            now = now_utc()
            day = now.astimezone(ZONE).date() + timedelta(days=int(args.preview == "jutro"))
            print(make_plan(day, now).summary())
        elif args.status:
            plan = load(STATE)
            print(plan.summary() if plan else "Brak zapisanego planu. Pierwsze sprawdzenie od 20:00.")
            if plan and plan.result:
                print(RESULTS[plan.result])
        elif args.test:
            result = send(test=True)
            print(RESULTS[result])
            if result != "confirmed":
                raise SystemExit(1)
        elif args.run:
            run()
    except CalendarError as exc:
        parser.exit(2, str(exc) + "\n")
    except ImportError:
        parser.exit(1, "Sprawdź pakiet python3-paho-mqtt na Pi 5.\n")
    except ERRORS as exc:
        parser.exit(1, f"Błąd {type(exc).__name__}. Sprawdź sieć, mqtt.local.json i {STATE}.\n")
    except KeyboardInterrupt:
        raise SystemExit(130) from None


if __name__ == "__main__":
    main()

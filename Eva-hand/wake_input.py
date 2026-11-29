"""Jeden strumień ALSA dla słowa „Ewa”, klawiatury i następującego po nich pytania."""
from __future__ import annotations

import json
import os
import re
import select
import subprocess
import sys
import tempfile
import time
from collections import deque
from contextlib import contextmanager

RATE = 16000
BLOCK = 3200  # 100 ms, 16-bit mono
QUIT = {"q", "quit", "exit", "/exit"}


class WakeError(Exception):
    pass


class WakeDetector:
    def __init__(self, model, factory):
        # [unk] daje modelowi możliwość odrzucenia rozmowy w tle.
        lookup = getattr(model, "vosk_model_find_word", None)
        if lookup and lookup("ewa") < 0:
            raise WakeError("W słowniku tego modelu Vosk nie ma słowa „ewa”.")
        self.rec = factory(model, RATE, json.dumps(["ewa", "[unk]"]))
        self.rec.SetWords(True)
        self.rec.SetPartialWords(True)
        self.buffer = deque(maxlen=30)
        self.byte_count = 0
        self.last_partial = False

    def feed(self, block):
        self.buffer.append(block)
        self.byte_count += len(block)
        final = self.rec.AcceptWaveform(block)
        result = json.loads(self.rec.Result() if final else self.rec.PartialResult())
        words = result.get("result" if final else "partial_result", [])
        for word in words:
            if word.get("word", "").casefold() == "ewa" and word.get("conf", 1) >= 0.78:
                end = round(word["end"] * RATE) * 2
                tail = self.byte_count - end
                buffer = b"".join(self.buffer)
                if 0 <= tail <= len(buffer):
                    return buffer[len(buffer) - tail:]
        # Niektóre wersje zwracają częściowy tekst wcześniej niż czasy słów.
        plain = result.get("text" if final else "partial", "").casefold().strip()
        match = plain == "ewa" and not words
        trigger = match and (final or self.last_partial)
        self.last_partial = match
        return b"".join(self.buffer)[-3 * BLOCK:] if trigger else None


@contextmanager
def microphone(device):
    cmd = ["arecord", "-q", "-D", device, "-t", "raw", "-f", "S16_LE", "-r", str(RATE), "-c", "1"]
    # Osobny plik na diagnostykę ALSA nie blokuje procesu, gdy sterownik wypisze wiele komunikatów.
    with tempfile.TemporaryFile() as errors:
        try:
            process = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                       stderr=errors, bufsize=0)
        except OSError as exc:
            raise WakeError(f"Nie udało się uruchomić arecord: {exc}") from exc
        try:
            yield process.stdout, errors
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    process.kill()
            process.wait()
            process.stdout.close()


def wait_for_question(audio, errors, detector, seconds, keyboard, announce=print):
    """Zwraca (PCM, czy wybudzone głosem) albo None po q/EOF. select działa na Pi OS."""
    fd = audio.fileno()
    command = None
    by_voice = False
    size = seconds * RATE * 2
    last_audio = time.monotonic()
    while command is None or len(command) < size:
        ready, _, _ = select.select([fd, keyboard], [], [], 1)
        if keyboard in ready:
            line = keyboard.readline()
            if not line or line.strip().lower() in QUIT:
                return None
            if command is None and not line.strip():
                command = bytearray()
                announce(f"Mów teraz — nagrywam przez {seconds} s.", flush=True)
            elif command is None:
                announce("Naciśnij Enter albo powiedz „Ewa”.", flush=True)
        if fd not in ready:
            if time.monotonic() - last_audio >= 6:
                raise WakeError("Mikrofon przez 6 s nie dostarczył próbek. Sprawdź urządzenie ALSA.")
            continue
        block = os.read(fd, BLOCK)
        if not block:
            errors.seek(0)
            detail = errors.read(1024).decode(errors="replace").strip()
            raise WakeError("Strumień ALSA został zamknięty. " + detail)
        last_audio = time.monotonic()
        if command is not None:
            command.extend(block)
        else:
            try:
                tail = detector.feed(block)
            except Exception as exc:
                raise WakeError(f"Detektor Vosk przerwał nasłuch: {exc}") from exc
            if tail is not None:
                command, by_voice = bytearray(tail), True
                announce(f"Słucham — nagrywam przez {seconds} s.", flush=True)
    return bytes(command[:size]), by_voice


def capture_question(device, seconds, model, factory):
    try:
        detector = WakeDetector(model, factory)
    except Exception as exc:
        raise WakeError(f"Nie udało się uruchomić detektora Vosk: {exc}") from exc
    with microphone(device) as (audio, errors):
        print('Powiedz „Ewa” lub wciśnij Enter. q + Enter kończy program.', flush=True)
        return wait_for_question(audio, errors, detector, seconds, sys.stdin)


def without_wake(text):
    return re.sub(r"^(?:(?:hej\s+)?(?:ewa|eva)\b[\s,!.?-]*)+", "", text.strip(), flags=re.IGNORECASE)

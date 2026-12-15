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
from array import array
from collections import deque
from contextlib import contextmanager
import voice_status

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


def pcm_power(block):
    """Średnia moc zmiennej części PCM16LE. Stały offset mikrofonu nie jest mową."""
    samples = array("h", block[:len(block) // 2 * 2])
    if not samples:
        return 0
    if sys.byteorder != "little":
        samples.byteswap()
    mean = sum(samples) / len(samples)
    return sum(v * v for v in samples) / len(samples) - mean * mean


class QuestionAudio:
    """Liczy ciszę w kolejnych ramkach PCM, niezależnie od granic odczytu ALSA."""
    def __init__(self, seconds, background=()):
        # Cichsza ćwiartka próbek sprzed „Ewa” pozwala pominąć samo słowo wybudzające.
        floor = sorted(background)[len(background) // 4] if len(background) >= 8 else 0
        self.threshold = max(120 ** 2, min(floor * 4, 800 ** 2))
        self.reason = "limit czasu"
        self.data = bytearray()
        self.limit = seconds * RATE * 2
        self.frame = max(1, RATE // 50) * 2  # 20 ms
        self.checked = 0
        self.last_sound = 0
        self.deadline = time.monotonic() + seconds

    def feed(self, block):
        self.data.extend(block[:self.limit - len(self.data)])
        while self.checked + self.frame <= len(self.data):
            frame = self.data[self.checked:self.checked + self.frame]
            self.checked += self.frame
            if pcm_power(frame) >= self.threshold:
                self.last_sound = self.checked
            if self.checked - self.last_sound >= 3 * RATE * 2:
                # Vosk potrzebuje końcówki słowa, ale nie całych trzech sekund ciszy.
                self.reason = "3 s ciszy"
                tail_bytes = (RATE // 4) * 2
                keep = self.last_sound + tail_bytes if self.last_sound else 0
                del self.data[keep:]
                return True
        return len(self.data) >= self.limit

    def result(self):
        return bytes(self.data[:len(self.data) // 2 * 2])


def wait_for_question(audio, errors, detector, seconds, keyboard, announce=print):
    """Bez detektora nagrywa od razu (Enter w trybie ręcznym)."""
    fd = audio.fileno()
    background = deque(maxlen=32)
    inputs = [fd] if keyboard is None else [fd, keyboard]
    command = QuestionAudio(seconds) if detector is None else None
    by_voice = False
    last_audio = time.monotonic()
    while True:
        if voice_status.take_trigger() and command is None:
            command = QuestionAudio(seconds, background)
            voice_status.report("recording")
            announce("Mów teraz.", flush=True)
        timeout = 1
        if command is not None:
            remaining = command.deadline - time.monotonic()
            if remaining <= 0:
                break
            timeout = min(timeout, remaining)
        ready, _, _ = select.select(inputs, [], [], timeout)
        if keyboard in ready:
            line = keyboard.readline()
            if not line or line.strip().lower() in QUIT:
                return None
            if command is None and not line.strip():
                command = QuestionAudio(seconds, background)
                voice_status.report("recording")
                announce("Mów teraz.", flush=True)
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
        if command is None:
            try:
                tail = detector.feed(block)
            except Exception as exc:
                raise WakeError(f"Detektor Vosk przerwał nasłuch: {exc}") from exc
            if tail is None:
                background.append(pcm_power(block))
                continue
            command, by_voice = QuestionAudio(seconds, background), True
            voice_status.report("recording")
            block = tail
            announce("Słucham.", flush=True)
        if command.feed(block):
            break
    length = command.checked / (RATE * 2)
    announce(f"[nagranie: {length:.1f} s, koniec: {command.reason}]", flush=True)
    return command.result(), by_voice


def capture_question(device, seconds, model, factory):
    voice_status.take_trigger()  # Never queue a panel click across an earlier utterance.
    try:
        detector = WakeDetector(model, factory)
    except Exception as exc:
        raise WakeError(f"Nie udało się uruchomić detektora Vosk: {exc}") from exc
    with microphone(device) as (audio, errors):
        print('Powiedz „Ewa” lub wciśnij Enter. q + Enter kończy program.', flush=True)
        voice_status.report("waiting")
        return wait_for_question(audio, errors, detector, seconds, None if voice_status.managed() else sys.stdin)


def without_wake(text):
    return re.sub(r"^(?:(?:hej\s+)?(?:ewa|eva)\b[\s,!.?-]*)+", "", text.strip(), flags=re.IGNORECASE)


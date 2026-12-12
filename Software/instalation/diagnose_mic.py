#!/usr/bin/env python3
"""Krótki pomiar wejścia ALSA bez tworzenia nagrania na dysku."""
import argparse
import math
import subprocess
import sys
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Eva-hand"))
from wake_input import pcm_power, RATE

DEVICE = "plughw:CARD=seeed2micvoicec,DEV=0"


def analyze(data):
    if len(data) < RATE * 2 or len(data) % 2:
        raise ValueError("Za mało danych z arecord.")
    samples = array("h", data)
    if sys.byteorder != "little":
        samples.byteswap()
    frame = RATE // 50 * 2
    peak = math.sqrt(max(pcm_power(data[i:i+frame]) for i in range(0, len(data)-frame+1, frame)))
    return sum(samples) / len(samples), peak, sum(abs(x) >= 32760 for x in samples) / len(samples)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", default=DEVICE)
    args = parser.parse_args()
    print("Mów teraz przez 4 sekundy, np. „Ewa, co mam w kalendarzu?”", flush=True)
    data = subprocess.run(["arecord", "-q", "-D", args.device, "-f", "S16_LE", "-r", str(RATE),
                           "-c", "1", "-d", "4", "-t", "raw"], stdout=subprocess.PIPE, check=True, timeout=9).stdout
    dc, peak, clipped = analyze(data)
    print(f"Offset {dc:.0f}   |   Najwyższy RMS po usunięciu offsetu {peak:.0f}   |   Nasycenie {clipped:.2%}")
    if peak < 120:
        print("Brak głosu powyżej minimalnego progu VAD. Sprawdź Line1L/R, PGA i ewa-mixer.")
        return 1
    if clipped > .01:
        print("Dużo próbek blisko granicy zakresu. Zmniejsz PGA.")
        return 1
    print("Wejście rejestruje zmienny sygnał. Rozpoznawanie sprawdź przez Ewa_demo.py.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"Problem z mikrofonem. Zamknij klienta głosowego i sprawdź arecord -l. {exc}", file=sys.stderr)
        raise SystemExit(2)

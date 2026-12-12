#!/bin/bash
# ReSpeaker 2-Mics v2 (TLV320AIC3104). Uruchamiany przez systemd przy KAŻDYM starcie.
set -euo pipefail
umask 077
card=seeed2micvoicec
dir=/etc/ewa-recovery
case "$#" in
    0) mode=boot ;;
    1) case "$1" in --save|--repair) mode=$1 ;; *) exit 2 ;; esac ;;
    *) exit 2 ;;
esac
for _ in {1..30}; do
    if amixer -c "$card" info >/dev/null 2>&1; then break; fi
    sleep 1
done
amixer -c "$card" info >/dev/null || { echo "ReSpeaker nie jest widoczny. Sprawdź overlay i moduł tlv320aic3x-i2c." >&2; exit 1; }

snapshot() (
    local temp
    temp="$(mktemp -d "$dir/.mixer.XXXXXX")"
    trap 'rm -rf -- "$temp"' EXIT
    alsactl -f "$temp/mixer.state" store "$card"
    test -s "$temp/mixer.state"
    chmod 0600 "$temp/mixer.state"
    if [[ -s "$dir/mixer.state" ]]; then cp -p "$dir/mixer.state" "$dir/mixer.previous"; fi
    mv -f "$temp/mixer.state" "$dir/mixer.state"
)

if [[ $mode == --save ]]; then
    # Po ręcznym strojeniu zapisz bieżące poziomy bez wczytywania poprzedniej kopii.
    snapshot
    alsactl store "$card"
    exit 0
fi
new=0
if [[ $mode == --repair ]]; then
    new=1
elif [[ -s "$dir/mixer.state" ]]; then
    alsactl -F -f "$dir/mixer.state" restore "$card"
else
    if [[ -s "$dir/factory.state" ]]; then
        alsactl -F -f "$dir/factory.state" restore "$card"
        amixer -q -c "$card" sset PCM 65%
    fi
    new=1
fi

# W profilu Seeed „Mic2” nagrywało samą składową stałą.
control() { amixer -q -c "$card" cset "name=$1" "$2"; }
for side in Left Right; do
    control "$side PGA Mixer Mic2L Switch" off
    control "$side PGA Mixer Mic2R Switch" off
done
control "Left PGA Mixer Line1L Switch" on
control "Right PGA Mixer Line1R Switch" on
control "PGA Capture Switch" on,on
if (( new )); then
    control "PGA Capture Volume" 40,40
    snapshot
fi
alsactl store "$card"

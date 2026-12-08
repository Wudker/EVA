#!/bin/bash
set -euo pipefail
card=seeed2micvoicec
dir=/etc/ewa-recovery
for _ in {1..30}; do
    if amixer -c "$card" info >/dev/null 2>&1; then break; fi
    sleep 1
done
amixer -c "$card" info >/dev/null || { echo "ReSpeaker nie jest widoczny. Sprawdź overlay i moduł tlv320aic3x-i2c." >&2; exit 1; }
if [[ -f "$dir/mixer.state" ]]; then
    alsactl -F -f "$dir/mixer.state" restore "$card"
else
    alsactl -F -f "$dir/factory.state" restore "$card"
    amixer -q -c "$card" sset PCM 65%
    amixer -q -c "$card" sset PGA 30% cap
fi
alsactl store "$card"
touch /var/lib/ewa-recovery/mixer-loaded

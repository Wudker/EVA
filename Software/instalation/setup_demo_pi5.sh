#!/usr/bin/env bash
# Jeden sygnał po USB pozwala systemd uruchomić istniejący Brain, Ollamę i Pipera.
set -euo pipefail
source "$(dirname -- "$0")/common.sh"
if [[ ${1:-} == --help ]]; then
    echo 'Użycie: bash instalation/setup_demo_pi5.sh [--dry-run]'
    echo 'Opcjonalnie EWA_TTS_UNIT=nazwa.service dla istniejącej usługi Pipera.'
    exit 0
fi
if [[ ${1:-} == --dry-run ]]; then EWA_DRY_RUN=1; shift; fi
(( $# == 0 )) || die 'Nieznany argument.'
check_user
tts_unit=${EWA_TTS_UNIT:-ewa-tts.service}
[[ "$tts_unit" =~ ^[a-zA-Z0-9_-]+\.service$ ]] || die 'Niepoprawna nazwa usługi Piper.'
tts_python="$HOME/ewa-tts/.venv/bin/python"
tts_model="$HOME/ewa-tts/pl_PL-gosia-medium.onnx"
account="$(id -un)"
if (( ! EWA_DRY_RUN )); then
    for unit in ollama.service ewa-brain.service; do
        systemctl cat "$unit" >/dev/null || die "Brak $unit. Wymagany jest działający poprzedni etap na Pi 5."
    done
    if ! systemctl is-active --quiet "$tts_unit" && ss -Hltn 'sport = :8001' | grep -q .; then
        die "Port 8001 jest już zajęty. Zakończ ręcznie uruchomiony serwer Pipera (Ctrl+C w jego terminalu) albo podaj jego EWA_TTS_UNIT."
    fi
fi
old_server="$(dirname -- "$EWA_REPO_DIR")/Eva-AI/EWA_TTS/server.py"
old_tts=0
if [[ "$tts_unit" == ewa-tts.service ]] && systemctl cat "$tts_unit" 2>/dev/null | grep -F -- "$old_server" >/dev/null; then
    old_tts=1
fi
if (( old_tts )) || ! systemctl cat "$tts_unit" >/dev/null 2>&1; then
    [[ "$tts_unit" == ewa-tts.service ]] || die "Nie znaleziono $tts_unit."
    if (( ! EWA_DRY_RUN )); then
        [[ -x "$tts_python" && -r "$tts_model" && -r "$tts_model.json" ]] || die 'Brak działającego Pipera/Gosi w ~/ewa-tts. Sprawdź instalację poprzedniego etapu.'
    fi
    write_root_file "/etc/systemd/system/$tts_unit" <<EOF
[Unit]
Description=Głos E.W.A. na Pi 5
After=network-online.target
Wants=network-online.target

[Service]
User=$account
ExecStart="$tts_python" "$EWA_REPO_DIR/Eva-AI/EWA_TTS/server.py" --host 10.77.77.1 --port 8001 --model "$tts_model"
Restart=on-failure
RestartSec=3
NoNewPrivileges=true
EOF
fi
write_root_file /etc/systemd/system/ewa-start.socket <<'EOF'
[Unit]
Description=Sygnał uruchomienia E.W.A. z Pi 3 po USB

[Socket]
ListenStream=10.77.77.1:8010
FreeBind=yes
Accept=yes
MaxConnections=4

[Install]
WantedBy=sockets.target
EOF
write_root_file /etc/systemd/system/ewa-start@.service <<EOF
[Unit]
Description=Start usług E.W.A. dla połączenia z Pi 3
Requires=ollama.service ewa-brain.service $tts_unit
After=ollama.service ewa-brain.service $tts_unit

[Service]
Type=oneshot
ExecStart=/usr/bin/true
StandardInput=socket
StandardOutput=null
DynamicUser=yes
NoNewPrivileges=true
EOF
run sudo systemctl daemon-reload
if (( old_tts )); then run sudo systemctl try-restart "$tts_unit"; fi
run sudo systemctl enable --now ewa-start.socket
# Jednorazowo wczytaj kod z tego etapu. Codzienny start nie restartuje gotowych usług.
run sudo systemctl restart ewa-brain.service
echo 'Gotowe. Na Pi 3 uruchom python3 Ewa_demo.py.'

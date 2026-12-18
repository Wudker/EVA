#!/usr/bin/env bash
# Instaluj osobną usługę na Pi 5 bez przeładowywania ewa-brain, Node-RED i audio.
set -euo pipefail
source "$(dirname -- "$0")/common.sh"
[[ $# == 0 || ( $# == 1 && $1 == --dry-run ) ]] || die 'Użycie: bash Software/instalation/install_wake_alarm.sh [--dry-run]'
if [[ ${1:-} == --dry-run ]]; then EWA_DRY_RUN=1; fi
check_user
check_python
repo="$(dirname -- "$EWA_REPO_DIR")"
user="$(id -un)"
[[ $user =~ ^[a-zA-Z_][a-zA-Z0-9_-]*$ && $HOME =~ ^/[a-zA-Z0-9_./-]+$ ]] || die 'Sprawdź konto i ścieżkę HOME.'
service=/etc/systemd/system/ewa-wake-alarm.service
[[ -f $repo/wake_alarm.py ]] || die 'Brak wake_alarm.py w katalogu EVA.'
if (( ! EWA_DRY_RUN )); then
    [[ $(systemctl show -p User --value ewa-brain.service) == "$user" ]] ||
        die 'Uruchom na Pi 5 z konta usługi ewa-brain, bez sudo.'
    [[ ! -L $service ]] && { [[ ! -e $service ]] || grep -Fxq '# Managed by EWA wake alarm' "$service"; } ||
        die "Istnieje inny plik $service."
    if ! /usr/bin/python3 -c 'import requests, paho.mqtt.client' 2>/dev/null; then
        sudo apt-get update
        sudo apt-get install -y python3-requests python3-paho-mqtt
    fi
    cd "$repo"
    /usr/bin/python3 - <<'PY'
import wake_alarm as alarm
from modules.google_token import TOKEN_PATH
from modules.calendar_auth import read, CalendarError
from modules.topic_catalog import TopicCatalog
if not alarm.read_config(alarm.MQTT):
    raise SystemExit("Brak konfiguracji MQTT na Pi 5. Sprawdź Software/instalation/configure_mqtt.py.")
TopicCatalog()
try:
    if not read(TOKEN_PATH).get("refresh_token"):
        raise SystemExit("Brak refresh_token. Zaloguj się przez python3 refresh_token.py --login.")
except CalendarError as exc:
    raise SystemExit(str(exc))
PY
fi
write_root_file "$service" <<UNIT
# Managed by EWA wake alarm
[Unit]
Description=E.W.A. Calendar sunrise alarm on the bed LED strip
Wants=network-online.target time-sync.target
After=network-online.target time-sync.target

[Service]
Type=simple
User=$user
Environment=HOME=$HOME
WorkingDirectory=$repo
ExecStart=/usr/bin/python3 -u $repo/wake_alarm.py --run
Restart=on-failure
RestartSec=20s
UMask=0077
NoNewPrivileges=yes
PrivateTmp=yes

[Install]
WantedBy=multi-user.target
UNIT
run sudo systemctl daemon-reload
run sudo systemctl enable ewa-wake-alarm.service
run sudo systemctl restart ewa-wake-alarm.service
run systemctl is-active ewa-wake-alarm.service

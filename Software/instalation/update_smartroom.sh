#!/usr/bin/env bash
# Aktualizacja działającej E.W.A. 2.1, bez instalowania modelu i ponownej konfiguracji audio.
set -euo pipefail
source "$(dirname -- "$0")/common.sh"
role="${1:-}"
[[ $role == pi3 || $role == pi5 ]] || die 'Użycie: bash Software/instalation/update_smartroom.sh pi3|pi5 [--dry-run]'
[[ $# == 1 || ( $# == 2 && $2 == --dry-run ) ]] || die 'Dozwolony dodatkowy parametr to --dry-run.'
if [[ ${2:-} == --dry-run ]]; then EWA_DRY_RUN=1; fi
check_user
check_python
repo="$(dirname -- "$EWA_REPO_DIR")"
user="$(id -un)"
[[ $user =~ ^[a-zA-Z_][a-zA-Z0-9_-]*$ && $HOME =~ ^/[a-zA-Z0-9_./-]+$ ]] || die 'Sprawdź nazwę użytkownika i ścieżkę HOME.'
brain="$EWA_REPO_DIR/Eva-AI/EWA_Brain"
(cd "$brain" && python3 -c 'from modules.topic_catalog import TopicCatalog; print("Katalog MQTT OK.", len(TopicCatalog().entries), "pozycji.")')
if [[ $role == pi3 ]]; then
    flows="$HOME/.node-red/flows.json"
    if (( ! EWA_DRY_RUN )); then
        [[ -f $flows && ! -L $flows ]] || die 'Brak standardowego flows.json. Sprawdź instrukcję ręcznego importu.'
        systemctl is-active --quiet nodered.service || die 'Brak działającego nodered.service. Sprawdź instrukcję dla starszego panelu.'
    fi
    run sudo systemctl stop nodered.service
    if (( ! EWA_DRY_RUN )); then trap 'sudo systemctl start nodered.service' EXIT; fi
    run python3 "$EWA_INSTALL_DIR/nodered/update_flow.py" "$flows"
    run sudo systemctl start nodered.service
    trap - EXIT
    if (( ! EWA_DRY_RUN )); then
        for i in {1..40}; do
            if python3 -c 'from urllib.request import urlopen; import json; assert "lamp_angle" in json.load(urlopen("http://127.0.0.1:1880/ewa/data",timeout=2))["entries"]' 2>/dev/null; then
                echo 'Nowy panel działa. Odśwież /ewa w przeglądarce.'
                exit 0
            fi
            sleep 1
        done
        die 'Sprawdź journalctl -u nodered -n 40 --no-pager.'
    fi
    exit 0
fi
if (( ! EWA_DRY_RUN )); then
    [[ $(systemctl show -p User --value ewa-brain.service) == "$user" ]] ||
        die 'Zaloguj się jako użytkownik usługi ewa-brain na Pi 5.'
    if ! /usr/bin/python3 -c 'import requests' 2>/dev/null; then
        sudo apt-get update
        sudo apt-get install -y python3-requests
    fi
    for ext in service timer; do
        file=/etc/systemd/system/ewa-google-refresh.$ext
        [[ ! -L $file ]] && { [[ ! -e $file ]] || grep -Fxq '# Managed by EWA SmartRoom' "$file"; } || die "Obcy plik $file."
    done
    (cd "$brain" && /usr/bin/python3 -c 'from modules.brain import Brain; from modules.calendar_auth import access')
fi
write_root_file /etc/systemd/system/ewa-google-refresh.service <<UNIT
# Managed by EWA SmartRoom
[Unit]
Description=E.W.A. Google Calendar access refresh
Wants=network-online.target
After=network-online.target
StartLimitIntervalSec=3h
StartLimitBurst=3

[Service]
Type=oneshot
User=$user
Environment=HOME=$HOME
WorkingDirectory=$repo
ExecStart=/usr/bin/python3 $repo/refresh_token.py --daily
TimeoutStartSec=45
Restart=on-failure
RestartSec=20min
RestartPreventExitStatus=2
NoNewPrivileges=yes
UMask=0077
UNIT
write_root_file /etc/systemd/system/ewa-google-refresh.timer <<UNIT
# Managed by EWA SmartRoom
[Unit]
Description=E.W.A. Daily Google Calendar access refresh

[Timer]
OnCalendar=*-*-* 04:15:00 Europe/Warsaw
Persistent=true
Unit=ewa-google-refresh.service

[Install]
WantedBy=timers.target
UNIT
run sudo systemctl daemon-reload
run sudo systemctl enable ewa-google-refresh.timer
run sudo systemctl restart ewa-google-refresh.timer
run sudo systemctl restart ewa-brain
run systemctl list-timers ewa-google-refresh.timer --no-pager
if ! run sudo systemctl start ewa-google-refresh.service; then
    echo 'Pierwsze odświeżenie nie powiodło się. Sprawdź journalctl -u ewa-google-refresh -n 12 --no-pager. Przy invalid_grant użyj logowania przez SSH.' >&2
    exit 1
fi

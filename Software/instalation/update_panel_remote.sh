#!/usr/bin/env bash
# Pi 3: panel lampki, zdalny start mikrofonu i dostęp z telefonu w domowym Wi-Fi.
source "$(dirname -- "$0")/common.sh"
plan=()
for opt in "$@"; do
    case "$opt" in
        --dry-run) EWA_DRY_RUN=1; plan=(--dry-run) ;;
        --help) echo 'bash Software/instalation/update_panel_remote.sh [--dry-run]'; exit 0 ;;
        *) die "Nieznany parametr $opt." ;;
    esac
done
check_user
check_python
user="$(id -un)"
hand="$EWA_REPO_DIR/Eva-hand"
repo="$(dirname -- "$EWA_REPO_DIR")"
unit=/etc/systemd/system/ewa-voice-control.service
[[ $user =~ ^[a-zA-Z_][a-zA-Z0-9_-]*$ && $HOME =~ ^/[a-zA-Z0-9_./-]+$ ]] || die 'Sprawdź nazwę użytkownika i ścieżkę HOME.'
if (( ! EWA_DRY_RUN )); then
    [[ -x $hand/.venv/bin/python && -f $repo/Ewa_demo.py ]] || die 'Brak środowiska głosowego Pi 3. Najpierw skonfiguruj działającą Ewę.'
    [[ -f $hand/models/vosk-model-small-pl-0.22/am/final.mdl ]] || die 'Brak modelu Vosk na Pi 3.'
    if [[ -e $unit || -L $unit ]]; then
        [[ ! -L $unit ]] && grep -Fxq '# EWA voice panel' "$unit" || die 'Istniejąca jednostka głosowa pochodzi z innej instalacji.'
    fi
fi
write_root_file "$unit" <<EOF
# EWA voice panel
[Unit]
Description=E.W.A. - sterowanie nasluchem z panelu
After=network.target sound.target ewa-mixer.service

[Service]
Type=simple
User=$user
WorkingDirectory=$repo
Environment=HOME=$HOME
Environment=PYTHONUNBUFFERED=1
ExecStart=$hand/.venv/bin/python $hand/voice_control.py
Restart=on-failure
RestartSec=5
KillMode=control-group
TimeoutStopSec=8
NoNewPrivileges=yes
UMask=0077

[Install]
WantedBy=multi-user.target
EOF
run sudo systemctl daemon-reload
run sudo systemctl enable ewa-voice-control.service
run sudo systemctl restart ewa-voice-control.service
bash "$EWA_INSTALL_DIR/install_nodered.sh" "${plan[@]}"
if (( ! EWA_DRY_RUN )); then
    [[ -f $HOME/.node-red/flows.json && ! -L $HOME/.node-red/flows.json ]] ||
        die 'Wskaż swój plik flows.json narzędziu nodered/update_flow.py; zewnętrzna instalacja Node-RED nie została nadpisana.'
fi
# Stop runtime while replacing its file. Always restore it if validation fails.
run sudo systemctl stop nodered.service
if (( ! EWA_DRY_RUN )); then trap 'sudo systemctl start nodered.service' EXIT; fi
run python3 "$EWA_INSTALL_DIR/nodered/update_flow.py" "$HOME/.node-red/flows.json"
run sudo systemctl start nodered.service
trap - EXIT
if (( ! EWA_DRY_RUN )); then
    ready=0
    for _ in {1..45}; do
        if python3 -c 'import urllib.request; urllib.request.build_opener(urllib.request.ProxyHandler({})).open("http://127.0.0.1:1880/ewa/voice",timeout=2).close()' 2>/dev/null; then ready=1; break; fi
        sleep 1
    done
    (( ready )) || die 'Sprawdź journalctl -u nodered -u ewa-voice-control -n 40 --no-pager.'
fi
bash "$EWA_INSTALL_DIR/install_panel_lan.sh" "${plan[@]}" --home
echo 'Panel z telefonu w domowym Wi-Fi: http://192.168.0.34:1880/ewa'
echo 'Usługa panelu startuje z Pi 3. Mikrofon włączasz i wyłączasz przyciskami na stronie.'

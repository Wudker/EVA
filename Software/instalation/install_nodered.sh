#!/usr/bin/env bash
# Pi 3. Oddzielny npm prefix, bez globalnej aktualizacji Node.js i bez nadpisywania cudzych przepływów.
source "$(dirname -- "$0")/common.sh"
case "$*" in
    --dry-run) EWA_DRY_RUN=1 ;;
    --help) echo 'bash Software/instalation/install_nodered.sh [--dry-run]'; exit 0 ;;
    "") ;;
    *) die 'Dozwolony parametr to --dry-run.' ;;
esac
check_user
check_python
runtime="$HOME/.local/share/ewa-node-red"
data="$HOME/.node-red"
unit=/etc/systemd/system/nodered.service
script="$EWA_INSTALL_DIR/nodered/build_flow.py"
user="$(id -un)"
[[ $user =~ ^[a-zA-Z_][a-zA-Z0-9_-]*$ && $HOME =~ ^/[a-zA-Z0-9_./-]+$ ]] || die 'Sprawdź nazwę użytkownika i katalog domowy.'
umask 077
run mkdir -p "$runtime"
run python3 "$script" "$runtime/smartroom.json"
if (( ! EWA_DRY_RUN )); then
    # Usługa może pochodzić z instalatora Node-RED lub mieć inną nazwę.
    existing="$(systemctl show -p FragmentPath --value nodered.service 2>/dev/null || true)"
    other="$(systemctl show -p FragmentPath --value node-red.service 2>/dev/null || true)"
    if [[ -n $other || -L $data || -L $unit ]] ||
       { [[ -n $existing || -e $unit ]] && ! grep -Fxq "# EWA 2.1 Node-RED ($user)" "$unit" 2>/dev/null; } ||
       { [[ ! -e $data/.ewa-managed ]] && { command -v node-red >/dev/null || [[ -d $data && -n $(ls -A -- "$data") ]]; }; }; then
        echo "Zachowuję zewnętrzną instalację lub dane Node-RED. Importuj ręcznie $runtime/smartroom.json"
        exit 0
    fi
fi
if (( EWA_DRY_RUN )) || ! command -v node >/dev/null || ! command -v npm >/dev/null; then
    run sudo apt-get update
    run sudo apt-get install -y --no-install-recommends nodejs npm ca-certificates
fi
nodebin=/usr/bin/node
if (( ! EWA_DRY_RUN )); then
    nodebin="$(command -v node)"
    [[ $nodebin =~ ^/[a-zA-Z0-9_./-]+$ ]] || die 'Nieobsługiwana ścieżka Node.js.'
    "$nodebin" -e 'process.exit(Number(process.versions.node.split(".")[0]) >= 18 ? 0 : 1)' ||
        die 'Node-RED 4 wymaga Node.js od 18. Zaktualizuj Node.js na Pi 3.'
fi
red="$runtime/node_modules/node-red/red.js"
if [[ ! -s $red ]]; then
    run npm install --prefix "$runtime" --no-audit --no-fund --omit=dev node-red@4
fi
run mkdir -p "$data"
run touch "$data/.ewa-managed"
if [[ ! -e $data/settings.js ]]; then
    run install -m 0600 "$EWA_INSTALL_DIR/nodered/settings.js" "$data/settings.js"
fi
run python3 "$script" "$data/flows.json" --managed
write_root_file "$unit" <<EOF
# EWA 2.1 Node-RED ($user)
[Unit]
Description=E.W.A. SmartRoom - Node-RED
After=network.target mosquitto.service
Wants=mosquitto.service

[Service]
Type=simple
User=$user
WorkingDirectory=$data
Environment=HOME=$HOME
ExecStart=$nodebin --max-old-space-size=160 $red --userDir $data --settings $data/settings.js
Restart=on-failure
RestartSec=10
Nice=5
NoNewPrivileges=yes
PrivateTmp=yes
UMask=0077

[Install]
WantedBy=multi-user.target
EOF
run sudo systemctl daemon-reload
run sudo systemctl enable nodered.service
run sudo systemctl restart nodered.service
if (( ! EWA_DRY_RUN )); then
    for _ in {1..45}; do
        if python3 -c 'import urllib.request; urllib.request.build_opener(urllib.request.ProxyHandler({})).open("http://127.0.0.1:1880/", timeout=2).close()' 2>/dev/null; then
            echo "Node-RED działa. Tunel z PC: ssh -N -L 1880:127.0.0.1:1880 $user@192.168.0.34"
            echo 'Panel domyślny: http://127.0.0.1:1880/ewa'
            exit 0
        fi
        sleep 1
    done
    die 'Nie potwierdzono startu Node-RED. Sprawdź journalctl -u nodered -n 40 --no-pager oraz własne settings.js.'
fi

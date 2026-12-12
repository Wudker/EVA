#!/usr/bin/env bash
# Uruchom jako użytkownik Pi 3. Zmienia tylko własne pliki i jednostki systemd.
set -euo pipefail
source "$(dirname -- "$0")/common.sh"
dir="$EWA_INSTALL_DIR/panel_lan"
unit=ewa-panel-lan
system=/etc/systemd/system
dest=/usr/local/lib/ewa-panel-lan/panel.cjs
if [[ ${1:-} == --dry-run ]]; then EWA_DRY_RUN=1; shift; fi
case "${1:---pc}" in
    --help) echo "bash Software/instalation/install_panel_lan.sh [--dry-run] [--pc | --allow IP [IP ...] | --home | --off]"; exit 0 ;;
    --off) mode=off ;;
    --pc) mode=ip; allow="${SSH_CONNECTION:-}"; allow="${allow%% *}"
          [[ -n $allow ]] || die 'Uruchom w sesji SSH z komputera albo wskaż adres komputera przez --allow IP.' ;;
    --allow) mode=ip; shift; (( $# )) || die 'Podaj adresy IP oddzielone spacjami.'
             for addr in "$@"; do [[ $addr =~ ^[0-9.]+$ ]] || die "Podaj adres IPv4 komputera lub telefonu."; done
             allow=$(IFS=,; echo "$*"); set -- ;;
    --home) mode=home; allow=home ;;
    *) die 'Sprawdź opcje przez --help.' ;;
esac
(( $# <= 1 )) || die 'Wybierz jeden tryb. Zobacz --help.'
check_user
if (( ! EWA_DRY_RUN )); then
    for name in "$unit.socket" "$unit.service"; do
        current=$(systemctl show -p FragmentPath --value "$name" 2>/dev/null || true)
        [[ -z $current || $current == "$system/$name" ]] || die "Istnieje zewnętrzna jednostka $name."
        if [[ -e $system/$name || -L $system/$name ]]; then
            [[ ! -L $system/$name ]] && grep -Fxq '# EWA 2.1 Wireless Panel' "$system/$name" ||
                die "Pozostawiam istniejący plik $name."
        fi
    done
fi
if [[ $mode == off ]]; then
    run sudo systemctl disable --now "$unit.socket"
    run sudo systemctl stop "$unit.service"
    echo "Wyłączono dostęp przez Wi-Fi. Node-RED nadal działa lokalnie."
    exit 0
fi
if (( EWA_DRY_RUN )); then nodebin=$(command -v node); else nodebin=/usr/bin/node; fi
[[ -x $nodebin ]] || die 'Brak /usr/bin/node. Sprawdź instalację Node-RED na Pi 3.'
"$nodebin" --check "$dir/panel.cjs"
"$nodebin" -e 'if (+process.versions.node.split(".")[0] < 18) process.exit(1); require(process.argv[1]).access(process.argv[2])' \
    "$dir/panel.cjs" "$allow" 2>/dev/null || die 'Użyj Node.js 18+ i adresu IPv4 klienta z sieci 192.168.0.0/24. Przy SSH połącz się z 192.168.0.34.'
if (( ! EWA_DRY_RUN )); then
    ip -4 -o addr show dev wlan0 | grep -Eq ' inet 192\.168\.0\.34/24 ' ||
        die 'Na wlan0 brakuje 192.168.0.34/24. Sprawdź adres domowy Pi 3.'
    active=no
    if systemctl is-active --quiet "$unit.socket"; then active=yes; fi
    python3 - "$active" <<'PY'
import http.client
import json
import subprocess
import sys

allowed = {"127.0.0.1:1880", "[::1]:1880"}
if sys.argv[1] == "yes":
    allowed.update({"192.168.0.34%wlan0:1880", "192.168.0.34:1880"})
sockets = subprocess.check_output(["ss", "-H", "-ltn", "sport = :1880"], text=True)
# ss drukuje stan, kolejki odbioru i wysyłania, a potem adres lokalny.
if any(line.split()[3] not in allowed for line in sockets.splitlines() if line.strip()):
    sys.exit("Port 1880 jest już dostępny poza localhost. Sprawdź własną konfigurację Node-RED. Nic nie zmieniono.")
try:
    for path in ("/ewa", "/ewa/data"):
        conn = http.client.HTTPConnection("127.0.0.1", 1880, timeout=4)
        conn.request("GET", path)
        response = conn.getresponse()
        data = response.read(1024 * 1024)
        conn.close()
        if response.status != 200 or (path == "/ewa" and b"/ewa/set" not in data):
            raise ValueError()
        if path.endswith("data") and not isinstance(json.loads(data)["entries"], dict):
            raise ValueError()
except (OSError, http.client.HTTPException, ValueError, TypeError, KeyError):
    sys.exit("Brak działającego panelu 2.1 na Pi 3. Sprawdź nodered.service i przepływ SmartRoom.")
PY
fi
write_root_file "$dest" < "$dir/panel.cjs"
write_root_file "/etc/$unit.conf" <<< "EWA_ALLOW=$allow"
for name in "$unit.socket" "$unit.service"; do write_root_file "$system/$name" < "$dir/$name"; done
run sudo systemctl daemon-reload
# Zatrzymaj poprzedni proces także przy zawężeniu listy klientów.
run sudo systemctl stop "$unit.socket" "$unit.service"
run sudo systemctl enable --now "$unit.socket"
if (( ! EWA_DRY_RUN )); then
    run sudo systemctl start "$unit.service"
    sleep 1
    systemctl is-active --quiet "$unit.service" || die 'Sprawdź sudo journalctl -u ewa-panel-lan.service -n 25.'
fi
if [[ $mode == home ]]; then
    echo 'Każde urządzenie w 192.168.0.0/24 po stronie wlan0 może sterować panelem bez hasła.'
else
    echo "Dozwolone adresy IP: $allow"
fi
echo 'Panel z dozwolonego urządzenia: http://192.168.0.34:1880/ewa'

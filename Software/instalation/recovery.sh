#!/usr/bin/env bash
# Uruchom z repozytorium: bash Software/instalation/recovery.sh pi3|pi5
source "$(dirname -- "${BASH_SOURCE[0]}")/common.sh"
src="$EWA_INSTALL_DIR/recovery"
source "$src/hardware.sh"
usage() {
    echo 'bash Software/instalation/recovery.sh pi3|pi5 [--restore /ścieżka/kopia.gpg] [--dry-run] [--skip-node-red]'
    echo 'bash Software/instalation/recovery.sh backup pi3|pi5'
}
case ${1:-} in
    --help|-h) usage; exit 0 ;;
    backup)
        [[ $# == 2 && ( $2 == pi3 || $2 == pi5 ) ]] || { usage; exit 2; }
        check_user
        exec /usr/bin/python3 "$src/archive.py" backup "$2" ;;
    pi3|pi5) role=$1; shift ;;
    *) usage; exit 2 ;;
esac
archive=
node_red=1
while (( $# )); do
    case $1 in
        --restore) [[ $# -ge 2 && -f $2 ]] || die 'Podaj istniejący plik .gpg.'; archive="$(realpath -- "$2")"; shift 2 ;;
        --skip-node-red) [[ $role == pi3 ]] || die 'Node-RED działa na Pi 3.'; node_red=0; shift ;;
        --dry-run) EWA_DRY_RUN=1; shift ;;
        *) die "Nieznany argument: $1" ;;
    esac
done
plan=()
if (( EWA_DRY_RUN )); then plan=(--dry-run); fi
check_user
check_python
boot=/boot/firmware
if (( ! EWA_DRY_RUN )); then
    [[ -f $boot/config.txt && -r /proc/device-tree/model ]] || die 'Wymagany Raspberry Pi OS Bookworm/Trixie z NetworkManagerem i /boot/firmware.'
    model="$(tr -d '\0' </proc/device-tree/model)"
    case "$role:$model" in
        "pi5:Raspberry Pi 5"*|"pi3:Raspberry Pi 3 Model A Plus"*|"pi3:Raspberry Pi 3 Model A+"*) ;;
        *) die "Rola $role nie pasuje do sprzętu $model." ;;
    esac
    systemctl is-active --quiet NetworkManager || die 'Włącz NetworkManager w Raspberry Pi OS przed instalacją.'
fi
common_pkgs=(network-manager python3-dbus python3-cryptography gnupg alsa-utils)
if [[ $role == pi3 ]]; then
    pkgs=(mosquitto mosquitto-clients nftables iputils-arping device-tree-compiler curl)
else
    pkgs=(dnsmasq-base iw python3-venv python3-paho-mqtt)
fi
run sudo apt-get update
run sudo apt-get install -y "${common_pkgs[@]}" "${pkgs[@]}"
run sudo install -d -m 0700 /etc/ewa-recovery /var/lib/ewa-recovery
run sudo install -d -m 0755 /usr/local/lib/ewa-recovery
run sudo install -m 0644 "$src/wifi_nm.py" "$src/wifi_peer.py" "$src/wifi_portal.py" /usr/local/lib/ewa-recovery/
run /usr/bin/python3 "$src/app_files.py" "$role"
if [[ -n $archive ]]; then
    run /usr/bin/python3 "$src/archive.py" restore "$role" "$archive"
fi
prepare_usb
run /usr/bin/python3 "$src/app_files.py" "$role" --defaults
audio_failed=0
if [[ $role == pi3 ]]; then
    prepare_broker
    prepare_audio
    install_wifi
    bash "$EWA_INSTALL_DIR/install_pi3.sh" "${plan[@]}"
    if (( node_red )); then
        bash "$EWA_INSTALL_DIR/install_nodered.sh" "${plan[@]}" || die 'Usługi E.W.A. przygotowane. Ponów osobno bash Software/instalation/install_nodered.sh.'
    fi
    echo 'Po odbudowie nowej karty zrestartuj Pi 3 i sprawdź arecord -l oraz ip -4 -br addr.'
else
    install_wifi
    bash "$EWA_INSTALL_DIR/install_pi5.sh" --defer-health "${plan[@]}"
    if [[ ! -x $HOME/ewa-tts/.venv/bin/python || ! -s $HOME/ewa-tts/pl_PL-gosia-medium.onnx || ! -s $HOME/ewa-tts/pl_PL-gosia-medium.onnx.json ]]; then
        run bash "$EWA_INSTALL_DIR/install_piper.sh"
    fi
    bash "$EWA_INSTALL_DIR/setup_demo_pi5.sh" "${plan[@]}"
    pair_if_trusted
    echo 'Po uruchomieniu USB sprawdź: python3 Software/instalation/doctor.py --role pi5'
fi

if (( audio_failed )); then die 'Pozostałe usługi są przygotowane. Sprawdź komunikat o sterowniku ReSpeaker i ponów recovery pi3.'; fi

#!/usr/bin/env bash
# Tylko aktualizacja audio i Node-RED na działającej Pi 3 z recovery 2.0.
source "$(dirname -- "$0")/common.sh"
src="$EWA_INSTALL_DIR/recovery"
source "$src/hardware.sh"
plan=()
node_red=1
for opt in "$@"; do
    case "$opt" in
        --dry-run) EWA_DRY_RUN=1; plan=(--dry-run) ;;
        --skip-node-red) node_red=0 ;;
        --help) echo 'bash Software/instalation/update_pi3_21.sh [--dry-run] [--skip-node-red]'; exit 0 ;;
        *) die "Nieznany parametr $opt." ;;
    esac
done
check_user
check_python
if (( ! EWA_DRY_RUN )); then
    [[ -e /proc/asound/seeed2micvoicec ]] ||
        die 'Nie wykryto karty seeed2micvoicec. Przy odbudowie użyj recovery.sh pi3.'
fi
run sudo install -d -m 0700 /etc/ewa-recovery
run sudo install -d -m 0755 /usr/local/lib/ewa-recovery
if (( ! EWA_DRY_RUN )) && ! sudo test -s /etc/ewa-recovery/mixer.state; then
    sudo bash "$src/alsa_init.sh" --save
fi
install_mixer_service
if (( node_red )); then bash "$EWA_INSTALL_DIR/install_nodered.sh" "${plan[@]}"; fi
echo 'Test wejścia: python3 Software/instalation/diagnose_mic.py'

# Wczytywany przez recovery.sh po instalacji pakietów.
prepare_usb() {
    local interface=usb0 address=10.77.77.2 candidate sys driver saved usbdev product mac
    if [[ $role == pi5 ]]; then address=10.77.77.1; fi
    if (( ! EWA_DRY_RUN )); then
        saved="$(nmcli -g connection.interface-name connection show id ewa-usb 2>/dev/null || true)"
        if [[ $saved =~ ^(usb[0-9]+|enx[[:xdigit:]]{12}|ewa-usb[0-9]*)$ ]]; then interface=$saved; fi
        for sys in /sys/class/net/*; do
            candidate=${sys##*/}
            driver="$(basename "$(readlink -f "$sys/device/driver" || true)")"
            [[ $candidate == usb0 || $driver == cdc_ether || $driver == rndis_host ]] || continue
            if ip -o -4 addr show dev "$candidate" | awk -v ip="$address" '$4 == ip "/24" || $4 == ip "/30" {found=1} END {exit !found}'; then
                interface=$candidate; break
            fi
            if [[ $role == pi5 ]]; then
                usbdev="$(readlink -f "$sys/device/.." || true)"
                product="$(cat "$usbdev/product" 2>/dev/null || true)"
                mac="$(cat "$sys/address")"
                if [[ $mac == 02:77:77:00:00:01 || $product == *'Ethernet Gadget'* ]]; then
                    interface=$candidate; break
                fi
                [[ $candidate != "$interface" || -n $saved ]] || interface=ewa-usb0
            fi
        done
    fi
    if [[ $role == pi3 ]]; then
        # A functioning custom gadget can use configfs instead of g_ether.
        if (( EWA_DRY_RUN )) || [[ ! -e /sys/class/net/$interface ]]; then
            if (( ! EWA_DRY_RUN )); then
                local model
                model="$(tr -d '\0' </proc/device-tree/model)"
                [[ $model == *'Raspberry Pi 3 Model A Plus'* || $model == *'Raspberry Pi 3 Model A+'* ]] ||
                    die "Automatyczne OTG przygotowano dla Pi 3 A+. Wykryto: $model."
            fi
            run sudo /usr/bin/python3 "$src/pi3_boot.py" "$boot" dtoverlay=dwc2,dr_mode=peripheral
            write_root_file /etc/modules-load.d/ewa-gadget.conf <<'EOF'
dwc2
g_ether
EOF
            write_root_file /etc/modprobe.d/ewa-gadget.conf <<'EOF'
options g_ether dev_addr=02:77:77:00:00:02 host_addr=02:77:77:00:00:01
EOF
        fi
    else
        # Match only EWA's gadget MAC, including when it is plugged in after boot.
        write_root_file /etc/systemd/network/10-ewa-usb.link <<EOF
[Match]
MACAddress=02:77:77:00:00:01
[Link]
NamePolicy=
Name=$interface
EOF
        run sudo udevadm control --reload
    fi
    bash "$EWA_INSTALL_DIR/configure_usb.sh" --role "$role" --interface "$interface" --prepare "${plan[@]}"
    usb_iface=$interface
}

prepare_audio() {
    local card=seeed2micvoicec vendor_url temp
    vendor_url=https://raw.githubusercontent.com/Seeed-Studio/seeed-linux-dtoverlays/b020dd87b8a61c861a0afd0c42d2dd2cf03201c4
    if (( EWA_DRY_RUN )); then
        echo '[plan] ReSpeaker 2-Mics HAT v2: zachowaj działający mikser lub przygotuj overlay i profil startowy.'
    elif [[ -e /proc/asound/$card ]]; then
        if ! sudo test -e /etc/ewa-recovery/mixer.state; then
            sudo alsactl -f /etc/ewa-recovery/mixer.state store "$card"
            sudo chmod 0600 /etc/ewa-recovery/mixer.state
        fi
    else
        temp="$(mktemp -d)"
        if ! (set -e
            trap 'rm -rf -- "$temp"' EXIT
            if [[ ! -s "$boot/overlays/respeaker-2mic-v2_0.dtbo" ]]; then
                curl -fsSL --retry 2 "$vendor_url/overlays/rpi/respeaker-2mic-v2_0-overlay.dts" -o "$temp/hat.dts"
                dtc -q -@ -I dts -O dtb -o "$temp/hat.dtbo" "$temp/hat.dts" || exit 1
                sudo install -m 0644 "$temp/hat.dtbo" "$boot/overlays/respeaker-2mic-v2_0.dtbo" || exit 1
            fi
            if ! sudo test -e /etc/ewa-recovery/mixer.state; then
                curl -fsSL --retry 2 "$vendor_url/extras/tlv320aic3104.state.txt" -o "$temp/vendor.state" || exit 1
                sed -E 's/^[[:space:]]*state\.Audio[[:space:]]*\{/state.seeed2micvoicec {/' "$temp/vendor.state" > "$temp/alsa.state"
                grep -q '^state.seeed2micvoicec {' "$temp/alsa.state" || exit 1
                sudo install -m 0600 "$temp/alsa.state" /etc/ewa-recovery/factory.state || exit 1
            fi
        ); then die 'Nie udało się przygotować sterownika lub ustawień Seeed.'; fi
        sudo /usr/bin/python3 "$src/pi3_boot.py" "$boot" dtoverlay=respeaker-2mic-v2_0
        if ! bash "$src/install_codec.sh"; then
            audio_failed=1
            echo 'ReSpeaker wymaga dokończenia instalacji sterownika. Kontynuuję instalację pozostałych usług.' >&2
        fi
    fi
    install_mixer_service
}

install_mixer_service() {
    local card=seeed2micvoicec
    run sudo install -m 0644 "$src/alsa_init.sh" /usr/local/lib/ewa-recovery/alsa_init.sh
    write_root_file /etc/systemd/system/ewa-mixer.service <<'EOF'
[Unit]
Description=Przywrócenie ustawień ReSpeaker EWA
After=alsa-restore.service alsa-state.service sound.target

[Service]
Type=oneshot
RemainAfterExit=yes
TimeoutStartSec=50
ExecStart=/bin/bash /usr/local/lib/ewa-recovery/alsa_init.sh

[Install]
WantedBy=multi-user.target
EOF
    # Migracja ręcznej poprawki z grudnia. Zachowaj inne, własne drop-iny.
    local patch=/etc/systemd/system/ewa-mixer.service.d/override.conf
    if (( ! EWA_DRY_RUN )) && sudo test -f "$patch"; then
        if sudo grep -Eq '^ExecStart=(/usr/sbin/|/sbin/)?alsactl (-F )?-f /etc/ewa-recovery/mixer.state restore seeed2micvoicec[[:space:]]*$' "$patch" &&
           ! sudo grep -Evq '^[[:space:]]*($|[#;]|\[(Unit|Service)\]$|ConditionPathExists=$|ExecStart=$|ExecStart=(/usr/sbin/|/sbin/)?alsactl (-F )?-f /etc/ewa-recovery/mixer.state restore seeed2micvoicec[[:space:]]*$)' "$patch"; then
            run sudo mv -- "$patch" "$patch.bak.$(date +%Y%m%d-%H%M%S)"
        else
            echo "Pozostawiam własny $patch. Sprawdź systemctl cat ewa-mixer."
        fi
    fi
    run sudo systemctl daemon-reload
    run sudo systemctl enable ewa-mixer.service
    if [[ -e /proc/asound/$card ]]; then run sudo systemctl restart ewa-mixer.service; fi
}

prepare_broker() {
    local conf=/etc/mosquitto/conf.d/50-ewa-recovery.conf
    if (( ! EWA_DRY_RUN )) && ! sudo grep -Fqx '# EWA recovery' "$conf" 2>/dev/null; then
        local custom
        custom="$(sudo /usr/bin/python3 - "$conf" <<'PYCONF'
import sys
from pathlib import Path
managed = Path(sys.argv[1])
root = managed.parents[1]
sensitive = {"listener", "port", "bind_address", "bind_interface", "allow_anonymous", "password_file",
             "acl_file", "plugin", "global_plugin", "auth_plugin", "per_listener_settings"}
custom = managed.exists()
includes_standard_dir = False
for path in [root / "mosquitto.conf", *managed.parent.glob("*.conf")]:
    for line in path.read_text().splitlines():
        words = line.split()
        if words and words[0] in sensitive:
            custom = True
        if words[:1] == ["include_dir"]:
            if len(words) == 2 and Path(words[1]) == managed.parent:
                includes_standard_dir = True
            else:
                custom = True
print(int(custom or not includes_standard_dir))
PYCONF
)"
        if [[ $custom == 1 ]]; then
            echo 'Mosquitto ma własną konfigurację. Uruchamiam istniejący broker.'
            run sudo systemctl enable --now mosquitto
            return
        fi
    fi
    # Default matches the anonymous PubSubClient in Wudker/SmartRoom.
    write_root_file /etc/ewa-recovery/mqtt.nft <<EOF
add table inet ewa_mqtt
add chain inet ewa_mqtt input { type filter hook input priority -5; policy accept; }
flush chain inet ewa_mqtt input
add rule inet ewa_mqtt input iifname "lo" tcp dport 1883 accept
add rule inet ewa_mqtt input iifname "$usb_iface" ip saddr 10.77.77.1 tcp dport 1883 accept
add rule inet ewa_mqtt input iifname "wlan0" ip saddr { 192.168.0.0/16, 10.0.0.0/8, 172.16.0.0/12 } tcp dport 1883 accept
add rule inet ewa_mqtt input tcp dport 1883 drop
EOF
    write_root_file /etc/systemd/system/ewa-mqtt-lan.service <<'EOF'
[Unit]
Description=Dostęp do Mosquitto EWA przez LAN i USB
After=nftables.service
Before=mosquitto.service
[Service]
Type=oneshot
ExecStart=/usr/sbin/nft -f /etc/ewa-recovery/mqtt.nft
RemainAfterExit=yes
EOF
    write_root_file /etc/systemd/system/mosquitto.service.d/ewa-lan.conf <<'EOF'
[Unit]
Requires=ewa-mqtt-lan.service
After=ewa-mqtt-lan.service
EOF
    write_root_file "$conf" <<'EOF'
# EWA recovery
listener 1883 0.0.0.0
socket_domain ipv4
allow_anonymous true
EOF
    run sudo systemctl daemon-reload
    run sudo systemctl restart ewa-mqtt-lan.service
    run sudo systemctl enable mosquitto
    run sudo systemctl restart mosquitto
}

install_wifi() {
    local key
    if [[ $role == pi3 ]]; then
        key="$EWA_REPO_DIR/Eva-hand/api.key"
        write_root_file /etc/systemd/system/ewa-wifi-peer.socket <<'EOF'
[Unit]
Description=Konfiguracja Wi-Fi Pi 3 z Pi 5 przez USB
[Socket]
ListenStream=10.77.77.2:8772
FreeBind=yes
Accept=yes
MaxConnections=2
[Install]
WantedBy=sockets.target
EOF
        write_root_file /etc/systemd/system/ewa-wifi-peer@.service <<EOF
[Unit]
Description=Próba połączenia Wi-Fi na Pi 3
After=NetworkManager.service
[Service]
ExecStart=/usr/bin/python3 /usr/local/lib/ewa-recovery/wifi_peer.py
Environment=EWA_WIFI_KEY=$key
StandardInput=socket
StandardOutput=journal
StandardError=journal
NoNewPrivileges=yes
PrivateTmp=yes
UMask=0077
RuntimeMaxSec=75
EOF
        run sudo install -m 0755 "$src/smartroom_ip.py" /etc/NetworkManager/dispatcher.d/90-ewa-smartroom
        run sudo systemctl daemon-reload
        run sudo systemctl enable --now ewa-wifi-peer.socket
        run sudo /etc/NetworkManager/dispatcher.d/90-ewa-smartroom wlan0 up
    else
        key="$EWA_REPO_DIR/Eva-AI/EWA_Brain/config/api.key"
        if (( ! EWA_DRY_RUN )) && ! sudo test -s /etc/ewa-recovery/ap.pass; then
            sudo /usr/bin/python3 -c 'from pathlib import Path; import os,secrets; os.umask(0o077); Path("/etc/ewa-recovery/ap.pass").write_text(secrets.token_urlsafe(15)+"\n")'
        fi
        write_root_file /etc/systemd/system/ewa-wifi.service <<EOF
[Unit]
Description=Awaryjne Wi-Fi EWA po 10 minutach bez połączenia
Wants=NetworkManager.service
After=NetworkManager.service
[Service]
ExecStart=/usr/bin/python3 /usr/local/lib/ewa-recovery/wifi_portal.py
Environment=EWA_WIFI_KEY=$key
Restart=always
RestartSec=8
NoNewPrivileges=yes
PrivateTmp=yes
UMask=0077
[Install]
WantedBy=multi-user.target
EOF
        run sudo systemctl daemon-reload
        run sudo systemctl enable ewa-wifi.service
        run sudo systemctl restart ewa-wifi.service
        echo 'Hasło do EWA-Setup: sudo cat /etc/ewa-recovery/ap.pass'
    fi
}

pair_if_trusted() {
    local relative key peer remote
    relative="${EWA_REPO_DIR#"$HOME/"}"/Eva-hand
    key="$EWA_REPO_DIR/Eva-AI/EWA_Brain/config/api.key"
    peer="$(id -un)@10.77.77.2"
    if (( EWA_DRY_RUN )); then echo '[plan] Uzgodnij brakujący klucz Pi 3 przez istniejące zaufane SSH.'; return; fi
    if [[ $relative != /* && $relative =~ ^[a-zA-Z0-9_./-]+$ ]]; then
        # The path is scoped to the peer's home. link(2) prevents overwriting an existing key.
        remote="cd './$relative' && umask 077 && tmp=\$(mktemp .pair-XXXXXX) || exit 1
trap 'rm -f -- \"\$tmp\"' EXIT
cat > \"\$tmp\" && { cmp -s \"\$tmp\" api.key || { test ! -e api.key && ln -- \"\$tmp\" api.key; }; }"
        if ssh -T -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=3 -b 10.77.77.1 \
                "$peer" "$remote" < "$key"; then
            echo 'Klucze obu malin zgodne.'
            return
        fi
    fi
    echo 'Jeśli klucze Pi 3 i Pi 5 są różne lub nowa Pi 3 nie ma api.key, skopiuj go przez SCP zgodnie z RECOVERY.md.'
}

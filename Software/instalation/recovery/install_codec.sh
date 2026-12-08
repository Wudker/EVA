#!/bin/bash
# Called only on a fresh Pi 3 with no in-tree TLV320AIC3x I2C driver.
set -euo pipefail
release="$(uname -r)"
if modinfo snd_soc_tlv320aic3x_i2c >/dev/null 2>&1 || [[ -d /sys/module/snd_soc_tlv320aic3x_i2c ]]; then exit 0; fi
version=${release%%[-+]*}
[[ $version =~ ^[0-9]+\.[0-9]+(\.[0-9]+)?$ ]] || { echo "Nie rozpoznano wersji kernela: $release" >&2; exit 1; }
sudo apt-get install -y dkms build-essential
if [[ ! -e /lib/modules/$release/build/Makefile ]]; then
    sudo apt-get install -y "linux-headers-$release" || {
        echo 'Potrzebne są nagłówki działającego kernela. Zaktualizuj system, uruchom go ponownie i powtórz recovery pi3.' >&2
        exit 1
    }
fi
temp="$(mktemp -d)"
trap 'rm -rf -- "$temp"' EXIT
tag=v${version%.0}
if [[ $version != *.0 ]]; then tag=v$version; fi
upstream="https://raw.githubusercontent.com/gregkh/linux/$tag/sound/soc/codecs"
for file in tlv320aic3x.c tlv320aic3x-i2c.c tlv320aic3x.h; do
    curl -fsSL --retry 2 "$upstream/$file" --output "$temp/$file"
done
cat > "$temp/Makefile" <<'EOF'
obj-m += snd-soc-tlv320aic3x.o snd-soc-tlv320aic3x-i2c.o
snd-soc-tlv320aic3x-y := tlv320aic3x.o
snd-soc-tlv320aic3x-i2c-y := tlv320aic3x-i2c.o
EOF
cat > "$temp/dkms.conf" <<EOF
PACKAGE_NAME="ewa-tlv320aic3x"
PACKAGE_VERSION="$version"
BUILT_MODULE_NAME[0]="snd-soc-tlv320aic3x"
BUILT_MODULE_NAME[1]="snd-soc-tlv320aic3x-i2c"
DEST_MODULE_LOCATION[0]="/updates/dkms"
DEST_MODULE_LOCATION[1]="/updates/dkms"
AUTOINSTALL="yes"
EOF
cat >> "$temp/dkms.conf" <<'EOF'
MAKE[0]="make -C /lib/modules/${kernelver}/build M=${dkms_tree}/${PACKAGE_NAME}/${PACKAGE_VERSION}/build modules"
EOF
dest="/usr/src/ewa-tlv320aic3x-$version"
sudo install -d -m 0755 "$dest"
sudo install -m 0644 "$temp"/* "$dest/"
sudo dkms install -m ewa-tlv320aic3x -v "$version" -k "$release"
sudo depmod -a "$release"
sudo modprobe snd_soc_tlv320aic3x_i2c

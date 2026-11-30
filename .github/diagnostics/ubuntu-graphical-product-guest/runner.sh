#!/bin/bash
set -euo pipefail
name=ubuntu-24.04.5.1-desktop-amd64.iso
base=https://releases.ubuntu.com/24.04.5/
digest=4da4a0c9035da8e68a59a838674f403f0a54472c78a83b4fb7f78d03588f85a7
fingerprint=843938DF228D22F7B3742BC0D94AA3F0EFE21092
test "$(uname -m)" = x86_64 && test -c /dev/kvm
echo 'KERNEL=="kvm", GROUP="kvm", MODE="0666", OPTIONS+="static_node=kvm"' | sudo tee /etc/udev/rules.d/99-kvm4all.rules
sudo udevadm control --reload-rules
sudo udevadm trigger --name-match=kvm
sudo udevadm settle
sudo chmod 0666 /dev/kvm
stage=$(mktemp -d)
seed="$stage/seed"
mkdir -m 700 "$seed" "$stage/prep" "$stage/cd"
input="$PWD/.github/diagnostics/ubuntu-installed-package"
product="$PWD/.github/diagnostics/ubuntu-graphical-product-guest"
test "$#" -eq 2
feed=$(realpath "$1")
feedhash="$2"
[[ "$feedhash" =~ ^[0-9a-f]{64}$ ]]
curl -fsSL --proto '=https' --max-time 30 "$base/SHA256SUMS" -o "$stage/SHA256SUMS"
curl -fsSL --proto '=https' --max-time 30 "$base/SHA256SUMS.gpg" -o "$stage/SHA256SUMS.gpg"
gpgv --status-fd=1 --keyring /usr/share/keyrings/ubuntu-archive-keyring.gpg "$stage/SHA256SUMS.gpg" "$stage/SHA256SUMS" >"$stage/verification.txt"
grep -F "VALIDSIG $fingerprint " "$stage/verification.txt"
grep -Fx "$digest *$name" "$stage/SHA256SUMS"
curl -fsSL --proto '=https' --max-time 240 "$base/$name" -o "$stage/desktop.iso"
echo "$digest  $stage/desktop.iso" | sha256sum -c -
sudo mount -o loop,ro "$stage/desktop.iso" "$stage/cd"
cat "$stage/cd/.disk/info"
cp "$stage/cd/casper/vmlinuz" "$stage/vmlinuz"
cp "$stage/cd/casper/initrd" "$stage/initrd"
# The mounted original supplies the live session's own package database; APT on this
# ephemeral native host authenticates every Ubuntu dependency before the offline boot.
mkdir -m 700 "$stage/status"
while IFS= read -r -d '' layer; do
    statusfile="$stage/status/$(basename "$layer").status"
    unsquashfs -cat "$layer" var/lib/dpkg/status >"$statusfile" 2>/dev/null || true
done < <(find "$stage/cd/casper" -maxdepth 1 -name '*.squashfs' -print0)
python -I -S -B "$input/select_desktop_status.py" "$stage/status" "$stage/live.status"
sudo umount "$stage/cd"
printf '%s  %s\n' "$feedhash" "$feed" | sha256sum -c -
python -I -S -B "$product/frozen_feed.py" "$feed" "$product/selected-feed.json" "$seed"
cp "$product/selected-feed.json" "$seed/selected-feed.json"
debsha=$(python -I -S -B -c 'import json,sys; print(json.load(open(sys.argv[1]))["debSha256"])' "$product/selected-feed.json")
deb="$seed/transfer/public/production/apt/ubuntu/24.04/x86_64/pool/$debsha.deb"
test -f "$deb"
mkdir "$stage/archives" "$stage/archives/partial" "$seed/ubuntu-dependencies"
sudo apt-get -o Dir::State::status="$stage/live.status" -o Debug::NoLocking=true -o Dir::Cache::archives="$stage/archives" -o APT::Get::AllowUnauthenticated=false --download-only --no-remove --no-install-recommends -y install "$deb" xdotool wmctrl x11-utils tesseract-ocr tesseract-ocr-eng python3-gi python3-tk gir1.2-gtk-3.0
# The public distribution packages are verified by Ubuntu's signed indexes.
find "$stage/archives" -maxdepth 1 -type f -name '*.deb' ! -name 'branespace_*' -exec cp -t "$seed/ubuntu-dependencies" '{}' +
(cd "$seed/ubuntu-dependencies" && find . -type f -name '*.deb' -print0 | sort -z | xargs -0 -r sha256sum > SHA256SUMS)
cat "$seed/ubuntu-dependencies/SHA256SUMS"
cp "$input/guest_x86_install.sh" "$seed/"
cp "$product"/{guest.sh,autostart.sh,browser_flow.py,browser_apis.py,native_controls.py,native_observer.py,process_observer.py,tk_geometry.py,installed_cli_probe.py,pointer_target.py} "$seed/"
cp .github/diagnostics/ubuntu-desktop-guest/user-data "$seed/"
cp .github/diagnostics/distro-guest/{meta-data,network-config} "$seed/"
truncate -s 10G "$stage/scratch.raw"
mkfs.ext4 -q -L BRANEWORK "$stage/scratch.raw"
genisoimage -quiet -volid cidata -joliet -rational-rock -o "$stage/seed.iso" "$seed"
set +e
timeout -k 5 780 /usr/bin/qemu-system-x86_64 -accel kvm -machine q35 -cpu host -smp 2 -m 5512 -vnc unix:"$stage/private-vnc" -vga virtio -device qemu-xhci -device usb-kbd -device usb-tablet -no-reboot -nic none -monitor none -serial stdio \
  -device virtio-serial-pci -chardev file,id=proof,path="$stage/proof.log" -device virtconsole,chardev=proof \
  -kernel "$stage/vmlinuz" -initrd "$stage/initrd" \
  -append 'boot=casper noprompt noeject autoinstall ds=nocloud console=tty0 console=ttyS0,115200' \
  -drive media=cdrom,format=raw,readonly=on,file="$stage/desktop.iso" \
  -drive if=virtio,format=raw,readonly=on,file="$stage/seed.iso" -drive if=virtio,format=raw,file="$stage/scratch.raw" >"$stage/desktop.log" 2>&1
status=$?
set -e
# Retain the native artifact, login and browser evidence even when dependency output fills the tail.
tr -d '\r' <"$stage/proof.log" >"$stage/proof-public.log"
grep -E '^(SIGNED_DESKTOP |FROZEN_GUI_FEED |ORDINARY_GRAPHICAL_LOGIN |PRODUCT_ACTUAL_BROWSER |BROWSER_BINDING_(BEFORE|AFTER)_REOPEN |INSTALLED_CORE_STOP_CONFIRMED$|SQLITE_HOME_AND_ORIGIN_REUSED |INSTALLED_SHELL_AND_BROWSER_ROUTE_VERIFIED |INSTALLED_GRAPHICAL_SHELL_PAIRED_AND_REOPENED$|SAME_BROWSER_CLOSED_HOST_API_BEHAVIORS |OPTIONAL_BROWSER_OBSERVATION |BRANE_DESKTOP_GUEST_DONE )' "$stage/proof-public.log" || true
if ! tr -d '\r' <"$stage/proof.log" | grep -F 'BRANE_DESKTOP_GUEST_DONE 0' >/dev/null; then
    tail -170 "$stage/proof-public.log"
    tail -70 "$stage/desktop.log" | cut -c1-400
    exit 1
fi
tr -d '\r' <"$stage/proof.log" | grep -Fx 'INSTALLED_GRAPHICAL_SHELL_PAIRED_AND_REOPENED' >/dev/null
test "$status" = 0

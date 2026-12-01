#!/bin/bash
set -euo pipefail
name=ubuntu-26.04.1-desktop-amd64.iso
base=https://releases.ubuntu.com/26.04
digest=601e30fbf5d97759367c632e2c33630665039b7e2158fd068403da3ccf1bda1f
fingerprint=843938DF228D22F7B3742BC0D94AA3F0EFE21092
test "$(uname -m)" = x86_64 && test -c /dev/kvm
echo 'KERNEL=="kvm", GROUP="kvm", MODE="0666", OPTIONS+="static_node=kvm"' | sudo tee /etc/udev/rules.d/99-kvm4all.rules
sudo udevadm control --reload-rules
sudo udevadm trigger --name-match=kvm
sudo udevadm settle
sudo chmod 0666 /dev/kvm
stage=$(mktemp -d)
if test "$(df -B1 --output=avail "$stage" | tail -1)" -lt $((18*1024*1024*1024));then
  test "${RUNNER_ENVIRONMENT:-}" = github-hosted && test "${ImageOS:-}" = ubuntu24
  test -d /usr/local/lib/android/sdk && test ! -L /usr/local/lib/android/sdk
  test "$(realpath /usr/local/lib/android/sdk)" = /usr/local/lib/android/sdk
  sudo rm -rf --one-file-system -- /usr/local/lib/android/sdk
fi
test "$(df -B1 --output=avail "$stage" | tail -1)" -ge $((18*1024*1024*1024))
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
# The previously opened instance of this exact ISO selected this GNOME layer.
layer=minimal.standard.live.squashfs
unsquashfs -processors 1 -cat "$stage/cd/casper/$layer" var/lib/dpkg/status >"$stage/status/$layer.status"
python -I -S -B "$input/select_desktop_status.py" "$stage/status" "$stage/live.status"
sudo umount "$stage/cd"
printf '%s  %s\n' "$feedhash" "$feed" | sha256sum -c -
python -I -S -B "$product/frozen_feed.py" "$feed" "$product/selected-feed.json" "$seed"
cp "$product/selected-feed.json" "$seed/selected-feed.json"
debsha=$(python -I -S -B -c 'import json,sys; print(json.load(open(sys.argv[1]))["debSha256"])' "$product/selected-feed.json")
deb="$seed/transfer/public/production/apt/ubuntu/26.04/x86_64/pool/$debsha.deb"
test -f "$deb"
mkdir "$stage/archives" "$stage/archives/partial" "$seed/ubuntu-dependencies"
docker run --rm --platform linux/amd64 --cpus=2 --memory=1g \
  -v "$stage/live.status:/inputs/live.status:ro" -v "$stage/archives:/dest:rw" \
  -v "$deb:/inputs/branespace-apt.deb:ro" -v "$product/resolve_dependencies.sh:/tools/resolve.sh:ro" \
  ubuntu@sha256:d66b366dac61b575bee2aef07e9c26e8070096fbe84a3d4d3eb0da069b5d76db \
  /bin/bash /tools/resolve.sh ubuntu/26.04 amd64 /inputs/branespace-apt.deb
# The public distribution packages are verified by Ubuntu's signed indexes.
find "$stage/archives" -maxdepth 1 -type f -name '*.deb' ! -name 'branespace_*' -exec cp -t "$seed/ubuntu-dependencies" '{}' +
(cd "$seed/ubuntu-dependencies" && find . -type f -name '*.deb' -print0 | sort -z | xargs -0 -r sha256sum > SHA256SUMS)
cat "$seed/ubuntu-dependencies/SHA256SUMS"
cp "$product/guest_install.sh" "$seed/"
cp "$product"/{guest.sh,autostart.sh,browser_flow.py,browser_apis.py,native_controls.py,native_observer.py,process_observer.py,tk_geometry.py,installed_cli_probe.py,pointer_target.py,guest_tablet.py,active_seat.py,startup_observer.py,measure_ready.py,actual_host_imports.py} "$seed/"
cp .github/diagnostics/ubuntu-desktop-guest/user-data "$seed/"
cp .github/diagnostics/distro-guest/{meta-data,network-config} "$seed/"
truncate -s 10G "$stage/scratch.raw"
mkfs.ext4 -q -L BRANEWORK "$stage/scratch.raw"
genisoimage -quiet -volid cidata -joliet -rational-rock -o "$stage/seed.iso" "$seed"
set +e
python -I -S -B "$product/host_tablet.py" "$stage" >"$stage/tablet.log" 2>&1 &
tablet_pid=$!
/usr/bin/qemu-system-x86_64 -name branespace-ubuntu-gui-disposable -accel kvm -machine q35 -cpu host -smp 2 -m 5512 -vnc unix:"$stage/private-vnc" -vga virtio -device qemu-xhci -device usb-kbd -device usb-tablet -no-reboot -nic none -qmp unix:"$stage/qmp",server=on,wait=off -serial stdio \
  -device virtio-serial-pci -chardev file,id=proof,path="$stage/proof.log" -device virtconsole,chardev=proof \
  -chardev socket,id=seat,path="$stage/tablet",server=on,wait=off -device virtserialport,chardev=seat,name=org.branespace.rd.tablet \
  -kernel "$stage/vmlinuz" -initrd "$stage/initrd" \
  -append 'boot=casper noprompt noeject autoinstall ds=nocloud console=tty0 console=ttyS0,115200' \
  -drive media=cdrom,format=raw,readonly=on,file="$stage/desktop.iso" \
  -drive if=virtio,format=raw,readonly=on,file="$stage/seed.iso" -drive if=virtio,format=raw,file="$stage/scratch.raw" >"$stage/desktop.log" 2>&1 &
vm=$!
end=$((SECONDS+870))
while kill -0 "$vm" 2>/dev/null && test "$SECONDS" -lt "$end";do
  if test -f "$stage/proof.log" && grep -aFq 'BRANE_DESKTOP_GUEST_DONE ' "$stage/proof.log";then break;fi
  sleep 2
done
if kill -0 "$vm" 2>/dev/null;then kill -TERM "$vm";fi
wait "$vm"
wait "$tablet_pid"
set -e
grep -E '^GUEST_USB_(TABLET|KEYBOARD) ' "$stage/tablet.log" | tail -8 || true
# Retain the native artifact, login and browser evidence even when dependency output fills the tail.
tr -d '\r' <"$stage/proof.log" >"$stage/proof-public.log"
grep -E '^(UBUNTU_NATIVE_ENTRY_COMPARISON |UBUNTU_NATIVE_PHASE_OBSERVER |UBUNTU_NATIVE_CORE_STARTUP |UBUNTU_ISOLATED_READY_CONTROL |NORMAL_NATIVE_PROCESS |VIRTUAL_USB_TK_|SIGNED_DESKTOP |FROZEN_GUI_FEED |ORDINARY_GRAPHICAL_LOGIN |PRODUCT_ACTUAL_BROWSER |BROWSER_BINDING_(BEFORE|AFTER)_REOPEN |INSTALLED_CORE_STOP_CONFIRMED$|SQLITE_HOME_AND_ORIGIN_REUSED |INSTALLED_SHELL_AND_BROWSER_ROUTE_VERIFIED |INSTALLED_GRAPHICAL_SHELL_PAIRED_AND_REOPENED$|SAME_BROWSER_CLOSED_HOST_API_BEHAVIORS |OPTIONAL_BROWSER_OBSERVATION |BRANE_DESKTOP_GUEST_DONE )' "$stage/proof-public.log" || true
if ! tr -d '\r' <"$stage/proof.log" | grep -F 'BRANE_DESKTOP_GUEST_DONE 0' >/dev/null; then
    tail -170 "$stage/proof-public.log"
    tail -70 "$stage/desktop.log" | cut -c1-400
    exit 1
fi
tr -d '\r' <"$stage/proof.log" | grep -Fx 'INSTALLED_GRAPHICAL_SHELL_PAIRED_AND_REOPENED' >/dev/null
test "$(grep -c '^BRANE_DESKTOP_GUEST_DONE 0$' "$stage/proof-public.log")" = 1

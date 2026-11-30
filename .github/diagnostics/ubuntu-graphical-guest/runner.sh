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
sudo umount "$stage/cd"
git archive --format=tar.gz --output="$seed/coordinate-source.tgz" HEAD -- tools/release_foundation tools/web_shell_browser_support branespace/app/runtime/web_shell/runtime_support.py
python -I -S -B .github/diagnostics/distro-guest/prepare-runtime.py "$stage/prep" "$seed/runtime.tgz"
# Mozilla published both this primary key and its current signing subkey.
mozilla=https://archive.mozilla.org/pub/firefox/releases/155.0.1
mkdir -m 700 "$stage/mozilla"
for name in KEY SHA256SUMS SHA256SUMS.asc; do
  curl -fsSL --proto '=https' --max-time 35 "$mozilla/$name" -o "$stage/mozilla/$name"
done
gpg --batch --yes --dearmor --output "$stage/mozilla/keys.gpg" "$stage/mozilla/KEY"
gpgv --status-fd 1 --keyring "$stage/mozilla/keys.gpg" "$stage/mozilla/SHA256SUMS.asc" "$stage/mozilla/SHA256SUMS" > "$stage/mozilla/signed"
awk '$2=="VALIDSIG" && $3=="827E658608679618CD349F93678E455D76767AA3" && $NF=="14F26682D0916CDD81E37B6D61B7B526D98F0353"{verified=1;print} END{exit !verified}' "$stage/mozilla/signed"
mozpath=linux-x86_64/en-US/firefox-155.0.1.tar.xz
mozsum=$(awk -v file="$mozpath" '$2==file || $2=="*"file {print $1}' "$stage/mozilla/SHA256SUMS")
test "${#mozsum}" = 64
curl -fsSL --proto '=https' --max-time 105 "$mozilla/$mozpath" -o "$seed/firefox-vendor.tar.xz"
echo "$mozsum  $seed/firefox-vendor.tar.xz" | sha256sum -c -
echo "MOZILLA_FIREFOX_ARCHIVE_155 $mozsum"
curl -fsSL --proto '=https' --max-time 45 https://github.com/mozilla/geckodriver/releases/download/v0.37.1/geckodriver-v0.37.1-linux64.tar.gz -o "$seed/geckodriver-vendor.tgz"
echo "e815130ea95983e162ae91843b48d3a3ce991735635fce83a647afde21e09f7e  $seed/geckodriver-vendor.tgz" | sha256sum -c -
cp .github/diagnostics/ubuntu-graphical-guest/{guest.sh,autostart.sh,browser.py,coordinates.py} "$seed/"
cp .github/diagnostics/ubuntu-desktop-guest/user-data "$seed/"
cp .github/diagnostics/distro-guest/{meta-data,network-config} "$seed/"
genisoimage -quiet -volid cidata -joliet -rational-rock -o "$stage/seed.iso" "$seed"
set +e
timeout -k 5 340 /usr/bin/qemu-system-x86_64 -accel kvm -machine q35 -cpu host -smp 2 -m 5500 -vnc unix:"$stage/private-vnc" -vga virtio -device qemu-xhci -device usb-kbd -device usb-tablet -no-reboot -nic none -monitor none -serial stdio \
  -device virtio-serial-pci -chardev file,id=proof,path="$stage/proof.log" -device virtconsole,chardev=proof \
  -kernel "$stage/vmlinuz" -initrd "$stage/initrd" \
  -append 'boot=casper noprompt noeject autoinstall ds=nocloud console=tty0 console=ttyS0,115200' \
  -drive media=cdrom,format=raw,readonly=on,file="$stage/desktop.iso" \
  -drive if=virtio,format=raw,readonly=on,file="$stage/seed.iso" >"$stage/desktop.log" 2>&1
status=$?
set -e
tr -d '\r' <"$stage/proof.log" | tail -140
if ! tr -d '\r' <"$stage/proof.log" | grep -F 'BRANE_DESKTOP_GUEST_DONE 0' >/dev/null; then
    tail -70 "$stage/desktop.log" | cut -c1-400
    exit 1
fi
test "$status" = 0

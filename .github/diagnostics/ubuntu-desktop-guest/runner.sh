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
git archive --format=tar.gz --output="$seed/diag.tgz" HEAD -- branespace .github/diagnostics/linux-host-admission
cp .github/diagnostics/ubuntu-desktop-guest/{ordinary.sh,guest.sh,user-data} "$seed/"
cp .github/diagnostics/distro-guest/{meta-data,network-config} "$seed/"
python -I -S -B .github/diagnostics/distro-guest/prepare-runtime.py "$stage/prep" "$seed/runtime.tgz"
mkdir "$stage/wheels"
python -I -B -m pip wheel --disable-pip-version-check --no-deps --wheel-dir "$stage/wheels" . >/dev/null
tar -czf "$seed/core.tgz" -C "$stage/wheels" .
cp .github/diagnostics/distro-guest/{candidate.tgz,owner.py} "$seed/"
genisoimage -quiet -volid cidata -joliet -rational-rock -o "$stage/seed.iso" "$seed"
set +e
timeout -k 5 250 /usr/bin/qemu-system-x86_64 -accel kvm -machine q35 -cpu host -smp 2 -m 4096 -display none -vga virtio -no-reboot -nic none -monitor none -serial stdio \
  -device virtio-serial-pci -chardev file,id=proof,path="$stage/proof.log" -device virtconsole,chardev=proof \
  -kernel "$stage/vmlinuz" -initrd "$stage/initrd" \
  -append 'boot=casper noprompt noeject autoinstall ds=nocloud console=tty0 console=ttyS0,115200' \
  -drive media=cdrom,format=raw,readonly=on,file="$stage/desktop.iso" \
  -drive if=virtio,format=raw,readonly=on,file="$stage/seed.iso" >"$stage/desktop.log" 2>&1
status=$?
set -e
tr -d '\r' <"$stage/proof.log" | tail -45
if ! tr -d '\r' <"$stage/proof.log" | grep -F 'BRANE_DESKTOP_GUEST_DONE 0' >/dev/null; then
    tail -70 "$stage/desktop.log" | cut -c1-400
    exit 1
fi
test "$status" = 0

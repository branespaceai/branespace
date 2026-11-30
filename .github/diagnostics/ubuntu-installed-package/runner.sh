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
test "$(git -C packaging-source rev-parse HEAD)" = 1ddc06b564d0084e125ce5fd79ed05c829bce2fc
printf '%s  %s\n' 7a9c78d105ccfd4f017bf65a9565bf2c1972bfb2763845b9d891cb73aebf4e8e "$input/ubuntu-on-1ddc.patch" | sha256sum -c -
git -C packaging-source apply --index "$input/ubuntu-on-1ddc.patch"
test "$(git -C packaging-source write-tree)" = 602ae417d2a0ed9a08a5040f99f385ff3cf5abd9
python -I -S -B .github/diagnostics/distro-guest/prepare-runtime.py "$stage/prep" "$stage/runtime.tgz"
python -I -S -B "$input/fetch_x86_wheels.py" "$input/x86-wheelhouse.json" "$stage/wheelhouse"
output=$(mktemp -d /var/tmp/brane-ubuntu-build.XXXXXX)
python -I -S -B "$input/build_x86_package.py" --core "$PWD/packaging-source" --runtime "$stage/prep/runtime" --wheelhouse "$stage/wheelhouse" --core-wheel "$input/branespace-0.1.0-py3-none-any.whl" --core-wheel-sha256 950e3986cd459ab728e5fcb7834b0b9171ba39cdee923d9ace315698b69cbbbd --output "$output/pair" --manifest "$input/x86-wheelhouse.json"
cp -a "$output/pair/transfer" "$seed/transfer"
deb=$(find "$seed/transfer/staging/apt/x86_64/pool" -name '*.deb')
test -f "$deb"
mkdir "$stage/archives" "$stage/archives/partial" "$seed/ubuntu-dependencies"
sudo apt-get -o Dir::State::status="$stage/live.status" -o Debug::NoLocking=true -o Dir::Cache::archives="$stage/archives" -o APT::Get::AllowUnauthenticated=false --download-only --no-remove --no-install-recommends -y install "$deb"
# The public distribution packages are verified by Ubuntu's signed indexes.
find "$stage/archives" -maxdepth 1 -type f -name '*.deb' ! -name 'branespace_*' -exec cp -t "$seed/ubuntu-dependencies" '{}' +
(cd "$seed/ubuntu-dependencies" && find . -type f -name '*.deb' -print0 | sort -z | xargs -0 -r sha256sum > SHA256SUMS)
cat "$seed/ubuntu-dependencies/SHA256SUMS"
cp "$input"/{root.sh,ordinary.py,guest_x86_install.sh} "$seed/"
cp "$input/root.sh" "$seed/guest.sh"
cp .github/diagnostics/ubuntu-desktop-guest/user-data "$seed/"
cp .github/diagnostics/distro-guest/{meta-data,network-config} "$seed/"
genisoimage -quiet -volid cidata -joliet -rational-rock -o "$stage/seed.iso" "$seed"
set +e
timeout -k 5 295 /usr/bin/qemu-system-x86_64 -accel kvm -machine q35 -cpu host -smp 2 -m 5512 -display none -vga virtio -no-reboot -nic none -monitor none -serial stdio \
  -device virtio-serial-pci -chardev file,id=proof,path="$stage/proof.log" -device virtconsole,chardev=proof \
  -kernel "$stage/vmlinuz" -initrd "$stage/initrd" \
  -append 'boot=casper noprompt noeject autoinstall ds=nocloud console=tty0 console=ttyS0,115200' \
  -drive media=cdrom,format=raw,readonly=on,file="$stage/desktop.iso" \
  -drive if=virtio,format=raw,readonly=on,file="$stage/seed.iso" >"$stage/desktop.log" 2>&1
status=$?
set -e
tr -d '\r' <"$stage/proof.log" | tail -100
if ! tr -d '\r' <"$stage/proof.log" | grep -F 'BRANE_DESKTOP_GUEST_DONE 0' >/dev/null; then
    tail -70 "$stage/desktop.log" | cut -c1-400
    exit 1
fi
test "$status" = 0

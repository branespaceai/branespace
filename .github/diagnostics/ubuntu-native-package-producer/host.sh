#!/bin/bash
set -euo pipefail
export LC_ALL=C
fixture=$(realpath "$1")
product=$(realpath "$2")
# Verify the signed mirror before downloading the multi-gigabyte desktop media.
for suite in resolute resolute-updates resolute-backports resolute-security; do
  index=$(mktemp)
  curl --proto '=https' --cacert /etc/ssl/certs/ca-certificates.crt --connect-timeout 8 --max-time 25 -fsSL "https://azure.archive.ubuntu.com/ubuntu/dists/$suite/InRelease" -o "$index"
  gpgv --status-fd=1 --keyring /usr/share/keyrings/ubuntu-archive-keyring.gpg "$index" 2>/dev/null |
    grep -F '[GNUPG:] VALIDSIG F6ECB3762474EDA9D21B7022871920D1991BC93C ' >/dev/null
  rm -- "$index"
done
input=$(realpath "$3")
output=$(realpath -m "$4")
tools="$fixture/.github/diagnostics/ubuntu-native-package-producer"
core=7090bd59cf6956125ba3679070330ab82a862c18
test "$(uname -m)" = x86_64 && test -c /dev/kvm
test "$(git -C "$product" rev-parse HEAD)" = "$core"
test -z "$(git -C "$product" status --porcelain --ignored)"
test ! -e "$output"
python3 -I -S -B "$tools/read_inputs.py" "$input"
# Use the same public host roots with both curl and the pinned APT implementation.
docker run --rm --platform linux/amd64 --cpus=1 --memory=1g --security-opt=no-new-privileges \
  -v /etc/ssl/certs/ca-certificates.crt:/public-issuer-roots.crt:ro -v "$tools/dependencies.sh:/resolve.sh:ro" \
  ubuntu@sha256:d66b366dac61b575bee2aef07e9c26e8070096fbe84a3d4d3eb0da069b5d76db /bin/bash /resolve.sh --verify-archive
stage=$(mktemp -d)
# The standard hosted VM's root disk may be smaller than the selected ISO plus
# the whole offline build. Prefer its separate temporary filesystem if present.
available(){ df -B1 --output=avail "$1" | tail -1 | tr -d ' '; }
# Ten GiB bounds the writable guest volume. The optical and read-only seed
# occupy under nine GiB, leaving three GiB for the host and archive upload.
need=$((22*1024*1024*1024))
if test -d /mnt && test "$(stat -c %d /mnt)" != "$(stat -c %d "$stage")" && test "$(available /mnt)" -ge "$need";then
  sudo install -d -o "$(id -u)" -g "$(id -g)" -m 0700 /mnt/branespace-ubuntu-native-rd
  stage=$(mktemp -d /mnt/branespace-ubuntu-native-rd/guest.XXXXXX)
elif test "$(available "$stage")" -lt "$need";then
  # Only the preinstalled Android SDK is unused on this single private hosted VM.
  test "${RUNNER_ENVIRONMENT:-}" = github-hosted && test "${ImageOS:-}" = ubuntu24
  test -d /usr/local/lib/android/sdk && test ! -L /usr/local/lib/android/sdk
  test "$(realpath /usr/local/lib/android/sdk)" = /usr/local/lib/android/sdk
  printf 'NATIVE_RUNNER_SPACE_BEFORE %s\n' "$(available "$stage")"
  sudo rm -rf --one-file-system -- /usr/local/lib/android/sdk
fi
printf 'NATIVE_RUNNER_SPACE_READY %s\n' "$(available "$stage")"
test "$(available "$stage")" -ge "$need"
seed="$stage/seed"
mkdir -m 700 "$seed" "$stage/cd" "$stage/status" "$stage/deps" "$stage/deps/partial"
chmod 0755 "$stage/deps" "$stage/deps/partial"
base=https://releases.ubuntu.com/26.04
iso=ubuntu-26.04.1-desktop-amd64.iso
digest=601e30fbf5d97759367c632e2c33630665039b7e2158fd068403da3ccf1bda1f
curl -fsSL --proto '=https' --max-time 30 "$base/SHA256SUMS" -o "$stage/SHA256SUMS"
curl -fsSL --proto '=https' --max-time 30 "$base/SHA256SUMS.gpg" -o "$stage/SHA256SUMS.gpg"
gpgv --status-fd=1 --keyring /usr/share/keyrings/ubuntu-archive-keyring.gpg "$stage/SHA256SUMS.gpg" "$stage/SHA256SUMS" | grep -F 'VALIDSIG 843938DF228D22F7B3742BC0D94AA3F0EFE21092 '
grep -Fx "$digest *$iso" "$stage/SHA256SUMS"
curl -fsSL --proto '=https' --connect-timeout 20 --max-time 720 "$base/$iso" -o "$stage/media.iso"
printf '%s  %s\n' "$digest" "$stage/media.iso" | sha256sum --strict -c -
sudo mount -o loop,ro "$stage/media.iso" "$stage/cd"
cat "$stage/cd/.disk/info"
cp "$stage/cd/casper/vmlinuz" "$stage/vmlinuz"
cp "$stage/cd/casper/initrd" "$stage/initrd"
for layer in minimal minimal.en minimal.standard minimal.standard.en minimal.standard.live; do
  unsquashfs -processors 1 -cat "$stage/cd/casper/$layer.squashfs" var/lib/dpkg/status >"$stage/status/$layer.status" 2>/dev/null || true
done
sudo umount "$stage/cd"
python3 -I -S -B "$fixture/.github/diagnostics/ubuntu-installed-package/select_desktop_status.py" "$stage/status" "$stage/live.status"
docker run --rm --platform linux/amd64 --cpus=2 --memory=1g \
  -v /etc/ssl/certs/ca-certificates.crt:/public-issuer-roots.crt:ro -v "$stage/live.status:/inputs/live.status:ro" -v "$stage/deps:/dest:rw" -v "$tools/dependencies.sh:/resolve.sh:ro" \
  ubuntu@sha256:d66b366dac61b575bee2aef07e9c26e8070096fbe84a3d4d3eb0da069b5d76db /bin/bash /resolve.sh
mkdir -m 755 "$seed/deps"
find "$stage/deps" -maxdepth 1 -type f -name '*.deb' -exec cp -t "$seed/deps" -- '{}' +
cp "$stage/deps/SHA256SUMS" "$seed/deps/"
(cd "$seed/deps" && sha256sum --strict -c SHA256SUMS >/dev/null)
cp "$input" "$seed/input.tar"
git -C "$product" rev-parse 'HEAD^{tree}' > "$seed/source-tree.txt"
git -C "$product" rev-list --objects --no-object-names HEAD | git -C "$product" pack-objects --threads=2 --stdout > "$seed/source.pack"
cp "$tools"/{guest.sh,ordinary.sh,read_inputs.py,seal_unsigned_ubuntu.py,original_application.py} "$seed/"
cp "$fixture/.github/diagnostics/ubuntu-desktop-guest/user-data" "$seed/"
cp "$fixture/.github/diagnostics/distro-guest"/{meta-data,network-config} "$seed/"
genisoimage -quiet -volid cidata -joliet -rational-rock -o "$stage/seed.iso" "$seed"
test "$(available "$stage")" -ge $((12*1024*1024*1024))
truncate -s 10G "$stage/work.raw"
mkfs.ext4 -q -L BRANEWORK "$stage/work.raw"
sudo chmod 0666 /dev/kvm
df -h "$stage"
set +e
qemu-system-x86_64 -accel kvm -machine q35 -cpu host -smp 2 -m 5512 -vnc unix:"$stage/private-vnc" -vga virtio -device qemu-xhci -device usb-kbd -device usb-tablet -no-reboot -nic none -monitor none -serial stdio \
  -device virtio-serial-pci -chardev file,id=proof,path="$stage/proof.log" -device virtconsole,chardev=proof \
  -kernel "$stage/vmlinuz" -initrd "$stage/initrd" -append 'boot=casper noprompt noeject autoinstall ds=nocloud console=tty0 console=ttyS0,115200' \
  -drive media=cdrom,format=raw,readonly=on,file="$stage/media.iso" \
  -drive if=virtio,format=raw,readonly=on,file="$stage/seed.iso" -drive if=virtio,format=raw,file="$stage/work.raw" >"$stage/boot.log" 2>&1 &
vm=$!
end=$((SECONDS+660))
while kill -0 "$vm" 2>/dev/null && test "$SECONDS" -lt "$end";do
  if test -f "$stage/proof.log" && grep -aFq 'NATIVE_PRODUCER_FINISHED ' "$stage/proof.log";then break;fi
  sleep 2
done
# This is an offline media builder. The guest has closed, hashed, and synced
# both public exports before its final result marker. Some optical sessions
# wait for physical ejection, so terminate only this named job's child emulator.
if kill -0 "$vm" 2>/dev/null;then kill -TERM "$vm";fi
wait "$vm"
set -e
tr -d '\r' <"$stage/proof.log" >"$stage/markers"
grep -E '^(NATIVE_|PRIVATE_APT_PRESIGN |[A-Za-z.]+(Error|Exception):|E:)' "$stage/markers" | cut -c1-300 | tail -16 || true
test "$(grep -c '^NATIVE_PRODUCER_FINISHED 0$' "$stage/markers")" = 1
readback=$(awk '/^NATIVE_PRODUCER_PUBLIC_READBACK /{print $2 " " $3}' "$stage/markers")
[[ "$readback" =~ ^[a-f0-9]{64}\ [a-f0-9]{64}$ ]]
mkdir -m 700 "$output"
for name in unsigned.tar unsigned.json public.sha256; do
  debugfs -R "dump /public/$name $output/$name" "$stage/work.raw"
done
(cd "$output" && sha256sum --strict -c public.sha256)
host_readback=$(cd "$output" && printf '%s %s' "$(sha256sum unsigned.tar | cut -d' ' -f1)" "$(sha256sum unsigned.json | cut -d' ' -f1)")
test "$host_readback" = "$readback"
test "$(find "$output" -maxdepth 1 -type f | wc -l)" = 3


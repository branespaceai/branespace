#!/bin/bash
set -euo pipefail
export LC_ALL=C
ops=$(realpath "$1")
case_input=$(realpath "$2")
distribution=$3
case_sha=$4
proof_sha=$5
out=$(realpath -m "$6")
test "$(uname -m)" = x86_64 && test -c /dev/kvm
test "${RUNNER_ENVIRONMENT:-}" = github-hosted && test "${ImageOS:-}" = ubuntu24
test ! -e "$out"
case "$distribution" in
  ubuntu/24.04) iso=ubuntu-24.04.5.1-desktop-amd64.iso; url=https://releases.ubuntu.com/24.04.5; sha=4da4a0c9035da8e68a59a838674f403f0a54472c78a83b4fb7f78d03588f85a7;;
  ubuntu/26.04) iso=ubuntu-26.04.1-desktop-amd64.iso; url=https://releases.ubuntu.com/26.04; sha=601e30fbf5d97759367c632e2c33630665039b7e2158fd068403da3ccf1bda1f;;
  *) exit 2;;
esac
if test "$distribution" = ubuntu/26.04; then
  for suite in resolute resolute-updates resolute-backports resolute-security; do
    index=$(mktemp)
    curl --proto '=https' --connect-timeout 8 --max-time 25 -fsSL "https://azure.archive.ubuntu.com/ubuntu/dists/$suite/InRelease" -o "$index"
    gpgv --status-fd=1 --keyring /usr/share/keyrings/ubuntu-archive-keyring.gpg "$index" 2>/dev/null |
      grep -F '[GNUPG:] VALIDSIG F6ECB3762474EDA9D21B7022871920D1991BC93C ' >/dev/null
    rm -- "$index"
  done
fi
test "$(sha256sum "$case_input/case.tar" | cut -d' ' -f1)" = "$case_sha"
test "$(sha256sum "$case_input/transfer.json" | cut -d' ' -f1)" = "$proof_sha"
stage=$(mktemp -d)
available(){ df -B1 --output=avail "$1" | tail -1 | tr -d ' '; }
need=$((20*1024*1024*1024))
if test -d /mnt && test "$(stat -c %d /mnt)" != "$(stat -c %d "$stage")" && test "$(available /mnt)" -ge "$need";then
  sudo install -d -o "$(id -u)" -g "$(id -g)" -m 0700 /mnt/branespace-apt-proof
  stage=$(mktemp -d /mnt/branespace-apt-proof/guest.XXXXXX)
elif test "$(available "$stage")" -lt "$need";then
  # This is an exclusive disposable GitHub runner, with no Android workload.
  test -d /usr/local/lib/android/sdk && test ! -L /usr/local/lib/android/sdk
  test "$(realpath /usr/local/lib/android/sdk)" = /usr/local/lib/android/sdk
  sudo rm --recursive --force --one-file-system -- /usr/local/lib/android/sdk
fi
test "$(available "$stage")" -ge "$need"
mkdir -m 0700 "$stage/cd" "$stage/status" "$stage/deps" "$stage/deps/partial"
curl -fsSL --proto '=https' --max-time 40 "$url/SHA256SUMS" -o "$stage/SHA256SUMS"
curl -fsSL --proto '=https' --max-time 40 "$url/SHA256SUMS.gpg" -o "$stage/SHA256SUMS.gpg"
gpgv --status-fd=1 --keyring /usr/share/keyrings/ubuntu-archive-keyring.gpg "$stage/SHA256SUMS.gpg" "$stage/SHA256SUMS" >"$stage/media.sig"
grep -Fq 'VALIDSIG 843938DF228D22F7B3742BC0D94AA3F0EFE21092 ' "$stage/media.sig"
grep -Fxq "$sha *$iso" "$stage/SHA256SUMS"
curl -fsSL --proto '=https' --retry 2 --max-time 720 "$url/$iso" -o "$stage/media.iso"
test "$(sha256sum "$stage/media.iso" | cut -d' ' -f1)" = "$sha"
sudo mount -o loop,ro "$stage/media.iso" "$stage/cd"
cat "$stage/cd/.disk/info"
cp "$stage/cd/casper/vmlinuz" "$stage/vmlinuz"
cp "$stage/cd/casper/initrd" "$stage/initrd"
while IFS= read -r -d '' layer; do
  file_name=${layer##*/}
  unsquashfs -processors 1 -cat "$layer" var/lib/dpkg/status >"$stage/status/$file_name.status" 2>/dev/null || true
done < <(find "$stage/cd/casper" -maxdepth 1 -name '*.squashfs' -print0)
sudo umount "$stage/cd"
python3 -I -S -B "$ops/select_desktop_status.py" "$stage/status" "$stage/live.status"
if test "$distribution" = ubuntu/24.04; then
  sudo apt-get -o Dir::State::status="$stage/live.status" -o Dir::Cache::archives="$stage/deps" -o Debug::NoLocking=true -o APT::Get::AllowUnauthenticated=false --download-only --no-install-recommends --no-remove -y install git apt-utils dpkg dpkg-dev gnupg gpgv binutils xterm >"$stage/tools.log" 2>&1
  (cd "$stage/deps"; find . -maxdepth 1 -name '*.deb' -type f -print0 | sort -z | xargs -0 -r sha256sum > SHA256SUMS)
else
  docker run --rm --platform linux/amd64 --cpus=1 --memory=1g --security-opt no-new-privileges \
    --mount "type=bind,source=$stage/live.status,target=/inputs/live.status,readonly" \
    --mount "type=bind,source=$stage/deps,target=/dest" \
    --mount "type=bind,source=/etc/ssl/certs/ca-certificates.crt,target=/public-issuer-roots.crt,readonly" \
    --mount "type=bind,source=$ops/ubuntu_guest_dependencies.sh,target=/resolve.sh,readonly" \
    ubuntu@sha256:d66b366dac61b575bee2aef07e9c26e8070096fbe84a3d4d3eb0da069b5d76db /bin/bash /resolve.sh "$distribution" amd64 >"$stage/tools.log" 2>&1
fi
( cd "$stage/deps"; sha256sum --strict --quiet -c SHA256SUMS )
deps_sha=$(sha256sum "$stage/deps/SHA256SUMS" | cut -d' ' -f1)
python3 -I -S -B "$ops/apt_seed.py" --inputs "$case_input" --case-sha "$case_sha" --proof-sha "$proof_sha" --dependencies "$stage/deps" --deps-sha "$deps_sha" --distribution "$distribution" --architecture x86_64 --output "$stage/seed"
genisoimage -quiet -volid cidata -joliet -rational-rock -o "$stage/seed.iso" "$stage/seed"
truncate -s 10G "$stage/work.raw"
sudo chmod 0666 /dev/kvm
qemu-system-x86_64 -accel kvm -machine q35 -cpu host -smp 2 -m 5512 -vga virtio -display none -no-reboot -nic none -monitor none -serial file:"$stage/boot.log" \
  -device virtio-serial-pci -chardev file,id=proof,path="$stage/markers" -device virtconsole,chardev=proof \
  -kernel "$stage/vmlinuz" -initrd "$stage/initrd" -append 'boot=casper noprompt noeject autoinstall ds=nocloud console=tty0 console=ttyS0,115200' \
  -drive media=cdrom,format=raw,readonly=on,file="$stage/media.iso" -drive if=virtio,format=raw,readonly=on,file="$stage/seed.iso" \
  -drive if=none,id=rdwork,format=raw,file="$stage/work.raw" -device virtio-blk-pci,drive=rdwork,serial=BQAPTWORK >"$stage/qemu.log" 2>&1 &
vm=$!
end=$((SECONDS+540))
while kill -0 "$vm" 2>/dev/null && test "$SECONDS" -lt "$end"; do
  if test -f "$stage/markers" && grep -aFq 'APT_NATIVE_FINISHED ' "$stage/markers"; then break; fi
  sleep 2
done
if kill -0 "$vm" 2>/dev/null; then kill -TERM "$vm"; fi
wait "$vm" || true
tr -d '\r' <"$stage/markers" >"$stage/clean"
grep -E '^(APT_NATIVE_(GUEST|ORIGINAL|FINISHED|TOOL_MISSING|REFUSAL_LINE)|APT_ORDINARY_(FAILURE|ERROR)) ' "$stage/clean"
test "$(grep -c '^APT_NATIVE_FINISHED 0$' "$stage/clean")" = 1
mkdir -m 0700 "$out"
for name in result.tar result.json files.sha; do
  debugfs -R "dump /public/$name $out/$name" "$stage/work.raw"
done
cp "$stage/clean" "$out/markers.txt"
if grep -q '^APT_LIFECYCLE_OK [a-f0-9]\{64\}$' "$stage/clean"; then
  native_life=$(awk '/^APT_LIFECYCLE_OK /{print $2}' "$stage/clean")
  debugfs -R "dump /public/lifecycle.json $out/lifecycle.json" "$stage/work.raw"
  echo "$native_life  $out/lifecycle.json" | sha256sum --strict -c -
fi
(cd "$out"; sha256sum --strict --quiet -c files.sha)
python3 -I -S -B "$ops/apt_guest_return.py" --transfer "$case_input/transfer.json" --transfer-sha "$proof_sha" --receipt "$out/result.json" --archive "$out/result.tar" --control "$out/markers.txt" --output "$stage/verified"

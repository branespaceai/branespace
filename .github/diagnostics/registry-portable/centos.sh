#!/bin/bash
set -euo pipefail
test "$(uname -m)" = x86_64
test -c /dev/kvm
echo 'KERNEL=="kvm", GROUP="kvm", MODE="0666", OPTIONS+="static_node=kvm"' | sudo tee /etc/udev/rules.d/99-kvm-group.rules
sudo udevadm control --reload-rules
sudo udevadm trigger --name-match=kvm
sudo udevadm settle
sudo chgrp kvm /dev/kvm
sudo chmod 0666 /dev/kvm
sudo setfacl -m "u:$(id -un):rw" /dev/kvm
printf 'quit\n' | /usr/bin/qemu-system-x86_64 -accel kvm -machine q35 -cpu host -m 128 -S -nodefaults -display none -monitor stdio
diag="$(realpath .github/diagnostics/registry-portable)"
old="$(realpath .github/diagnostics/distro-guest)"
stage="$(mktemp -d)"
seed="$stage/seed"
mkdir -m700 "$seed" "$stage/prep" "$stage/package" "$stage/package/deps"
python -I -B -m pip --isolated --disable-pip-version-check download -q --no-cache-dir --no-deps --only-binary=:all: --require-hashes -r "$diag/registry-deps.txt" -d "$stage/package/deps"
cp "$diag"/{host_probe.py,fixture_mirror.py,reviewed_inputs.py,registry-deps.txt} "$stage/package/"
cp -R "$diag/inputs" "$stage/package/inputs"
python -I -B "$diag/reviewed_inputs.py" --inputs "$stage/package/inputs"
tar cf "$seed/diagnostic.tar" -C "$stage/package" .
cp "$diag/centos-guest.sh" "$seed/guest.sh"
cp "$diag/verify-guest.sh" "$seed/"
cp "$old"/{meta-data,user-data,network-config} "$seed/"
python -I -S -B "$old/prepare-runtime.py" "$stage/prep" "$seed/runtime.tgz"
name=CentOS-Stream-GenericCloud-10-20261124.0.x86_64.qcow2
base=https://cloud.centos.org/centos/10-stream/x86_64/images
sha=66de9ff6dbfee457c672c005778d8b6e37c6e01260af31135b6830e02613889c
curl -fsSL --retry 2 --proto '=https' --max-time 180 "$base/$name" -o "$stage/base.qcow2"
curl -fsSL --retry 2 --proto '=https' --max-time 30 "$base/$name.SHA256SUM" -o "$stage/checksum"
grep -Fx "SHA256 ($name) = $sha" "$stage/checksum"
echo "$sha  $stage/base.qcow2" | sha256sum -c -
test "$(stat -c %s "$stage/base.qcow2")" = 1091698688
curl -fsSL --retry 2 --proto '=https' --max-time 90 https://mirror.stream.centos.org/10-stream/BaseOS/x86_64/os/Packages/kernel-core-6.12.0-284.el10.x86_64.rpm -o "$seed/kernel.rpm"
curl -fsSL --retry 2 --proto '=https' --max-time 45 https://www.centos.org/keys/RPM-GPG-KEY-CentOS-Official-SHA256 -o "$seed/key.asc"
gpg --batch --show-keys --with-colons "$seed/key.asc" | grep -F '99DB70FAE1D7CE227FB6488205B555B38483C65D:'
qemu-img create -q -f qcow2 -F qcow2 -b "$stage/base.qcow2" "$stage/guest.qcow2"
cp /usr/share/OVMF/OVMF_VARS_4M.fd "$stage/vars.fd"
genisoimage -quiet -volid cidata -joliet -rational-rock -o "$stage/seed.iso" "$seed"
rc=0
timeout -k 5 290 /usr/bin/qemu-system-x86_64 -accel kvm -machine q35 -cpu host -smp 2 -m 2350 -nographic -no-reboot -nic none -monitor none -serial stdio \
  -device virtio-serial-pci -chardev file,id=proof,path="$stage/proof.log" -device virtconsole,chardev=proof \
  -drive if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd \
  -drive if=pflash,format=raw,file="$stage/vars.fd" \
  -drive if=virtio,format=qcow2,file="$stage/guest.qcow2" \
  -drive if=virtio,format=raw,readonly=on,file="$stage/seed.iso" >"$stage/guest.log" 2>&1 || rc=$?
tr -d '\r' < "$stage/proof.log" > "$stage/results"
grep -v '^BRANE_REGISTRY_RESULT ' "$stage/results"
if ! grep -Fx 'BRANE_GUEST_DONE 0' "$stage/results" || ! grep -Ex 'BRANE_READBACK linux-x86_64 admitted [0-9]+ of [0-9]+' "$stage/results"; then
   tail -25 "$stage/guest.log"; exit 1
fi
grep -Fx BRANE_BOOTED_KERNEL_MATCHES_SIGNED_RPM "$stage/results"
test "$rc" = 0
mkdir -p "$RUNNER_TEMP/registry-proof"
sed -n 's/^BRANE_REGISTRY_RESULT //p' "$stage/results" | base64 -d | gzip -dc > "$RUNNER_TEMP/registry-proof/result.json"
grep -v '^BRANE_REGISTRY_RESULT ' "$stage/results" > "$RUNNER_TEMP/registry-proof/guest.txt"

python -I -B "$diag/reviewed_inputs.py" --inputs "$diag/inputs" --report "$RUNNER_TEMP/registry-proof/result.json" --label centos-x86

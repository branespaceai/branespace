#!/bin/bash
set -euo pipefail
test "$(uname -m)" = x86_64
test -c /dev/kvm
sudo setfacl -m "u:$(id -un):rw" /dev/kvm
python - <<'PY'
import os,fcntl
with open("/dev/kvm","rb+") as kvm:
    assert fcntl.ioctl(kvm,0xAE00,0)==12
    descriptor=fcntl.ioctl(kvm,0xAE01,0)
    os.close(descriptor)
print("BRANE_X86_KVM_CREATE_VM_OK",flush=True)
PY
repo=$PWD
stage=$(mktemp -d)
seed="$stage/seed"
mkdir -m 700 "$seed" "$stage/prep"
name=CentOS-Stream-GenericCloud-10-20261124.0.x86_64.qcow2
base=https://cloud.centos.org/centos/10-stream/x86_64/images
sha=66de9ff6dbfee457c672c005778d8b6e37c6e01260af31135b6830e02613889c
curl -fsSL --proto '=https' --max-time 180 "$base/$name" -o "$stage/base.qcow2"
curl -fsSL --proto '=https' --max-time 30 "$base/$name.SHA256SUM" -o "$stage/checksum"
grep -Fx "SHA256 ($name) = $sha" "$stage/checksum"
echo "$sha  $stage/base.qcow2" | sha256sum -c -
test "$(stat -c %s "$stage/base.qcow2")" = 1091698688
qemu-img create -q -f qcow2 -F qcow2 -b "$stage/base.qcow2" "$stage/guest.qcow2"
cp .github/diagnostics/distro-guest/{meta-data,user-data,network-config,guest.sh} "$seed/"
git archive --format=tar.gz --output="$seed/diagnostic.tar.gz" HEAD -- branespace .github/diagnostics/linux-host-admission .github/diagnostics/distro-guest/observe.py
python -I -S -B .github/diagnostics/distro-guest/prepare-runtime.py "$stage/prep" "$seed/runtime.tar.gz"
genisoimage -quiet -volid cidata -joliet -rock -o "$stage/seed.iso" "$seed"
cp /usr/share/OVMF/OVMF_VARS_4M.fd "$stage/vars.fd"
set +e
timeout -k 5 270 qemu-system-x86_64 -accel kvm -machine q35 -cpu host -smp 2 -m 2000 -nographic -no-reboot -nic none -monitor none -serial stdio \
  -drive if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd \
  -drive if=pflash,format=raw,file="$stage/vars.fd" \
  -drive if=virtio,format=qcow2,file="$stage/guest.qcow2" \
  -drive if=virtio,format=raw,readonly=on,file="$stage/seed.iso" >"$stage/guest.log" 2>&1
status=$?
set -e
tr -d '\r' <"$stage/guest.log" | sed -n '/BRANE_GUEST_OS /,$p' | tail -55
if ! tr -d '\r' <"$stage/guest.log" | grep -Fx 'BRANE_GUEST_DONE 0' >/dev/null; then
    tail -40 "$stage/guest.log"
    exit 1
fi
test "$status" = 0

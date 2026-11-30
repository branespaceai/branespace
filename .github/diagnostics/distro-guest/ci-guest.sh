#!/bin/bash
set -euo pipefail
test "$(uname -m)" = x86_64
test -c /dev/kvm
echo BRANE_NATIVE_RUNNER_FACTS
df -B1 / /mnt
findmnt -n -o SOURCE,TARGET,FSTYPE,OPTIONS --target /mnt
nproc
lscpu | sed -n '/^Architecture:/p;/^Model name:/p'
sed -n '/^MemAvailable:/p' /proc/meminfo
ls /usr/share/OVMF/OVMF_{CODE,VARS}*.fd || true
command -v swtpm || true
apt-cache policy swtpm | head -5
id
echo 'KERNEL=="kvm", GROUP="kvm", MODE="0666", OPTIONS+="static_node=kvm"' | sudo tee /etc/udev/rules.d/99-kvm-group.rules
sudo udevadm control --reload-rules
sudo udevadm trigger --name-match=kvm
sudo udevadm settle
sudo chgrp kvm /dev/kvm
sudo chmod 0666 /dev/kvm
sudo setfacl -m "u:$(id -un):rw" /dev/kvm
python - <<'PY'
import os,fcntl
with open("/dev/kvm","rb+") as kvm:
    assert fcntl.ioctl(kvm,0xAE00,0)==12
    descriptor=fcntl.ioctl(kvm,0xAE01,0)
    os.close(descriptor)
print("BRANE_X86_KVM_CREATE_VM_OK",flush=True)
PY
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
git archive --format=tar.gz --output="$seed/diag.tgz" HEAD -- branespace .github/diagnostics/linux-host-admission .github/diagnostics/distro-guest/observe.py
python -I -S -B .github/diagnostics/distro-guest/prepare-runtime.py "$stage/prep" "$seed/runtime.tgz"
curl -fsSL --proto '=https' --max-time 60 https://mirror.stream.centos.org/10-stream/BaseOS/x86_64/os/Packages/kernel-core-6.12.0-284.el10.x86_64.rpm -o "$seed/kernel.rpm"
curl -fsSL --proto '=https' --max-time 45 https://www.centos.org/keys/RPM-GPG-KEY-CentOS-Official-SHA256 -o "$seed/key.asc"
gpg --batch --show-keys --with-colons "$seed/key.asc" | grep -F '99DB70FAE1D7CE227FB6488205B555B38483C65D:'
mkdir "$stage/wheels"
python -I -B -m pip wheel --disable-pip-version-check --no-deps --wheel-dir "$stage/wheels" . >/dev/null
tar -czf "$seed/core.tgz" -C "$stage/wheels" .
cp .github/diagnostics/distro-guest/{candidate.tgz,owner.py} "$seed/"
genisoimage -quiet -volid cidata -joliet -rational-rock -o "$stage/seed.iso" "$seed"
cp /usr/share/OVMF/OVMF_VARS_4M.fd "$stage/vars.fd"
set +e
ls -l /dev/kvm /usr/bin/qemu-system-x86_64
timeout -k 5 270 /usr/bin/qemu-system-x86_64 -accel kvm -machine q35 -cpu host -smp 2 -m 2000 -nographic -no-reboot -nic none -monitor none -serial stdio \
  -device virtio-serial-pci -chardev file,id=proof,path="$stage/proof.log" -device virtconsole,chardev=proof \
  -drive if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd \
  -drive if=pflash,format=raw,file="$stage/vars.fd" \
  -drive if=virtio,format=qcow2,file="$stage/guest.qcow2" \
  -drive if=virtio,format=raw,readonly=on,file="$stage/seed.iso" >"$stage/guest.log" 2>&1
status=$?
set -e
tr -d '\r' <"$stage/proof.log" | tail -85
tr -d '\r' <"$stage/guest.log" | grep -Ea 'BRANE|Traceback|cannot|failed' | tail -16 || true
if ! tr -d '\r' <"$stage/proof.log" | grep -F 'BRANE_GUEST_DONE 0' >/dev/null; then
    tail -40 "$stage/guest.log"
    sudo dmesg | grep -Ei 'apparmor|audit.*denied|kvm' | tail -8 || true
    exit 1
fi
test "$status" = 0

#!/bin/bash
set -Eeuo pipefail
umask 077
[[ $(uname -m) == x86_64 && -c /dev/kvm ]]
sudo setfacl -m "u:$(id -un):rw" /dev/kvm
python3 -I - <<'PY'
import fcntl, os
with open('/dev/kvm','rb+') as device:
    assert fcntl.ioctl(device,0xae00,0)==12
    os.close(fcntl.ioctl(device,0xae01,0))
print('KVM_CREATE_VM succeeded')
PY
stage=$(mktemp -d)
seed=$stage/seed
mkdir -m 755 "$seed"
base=https://cloud.centos.org/centos/10-stream/x86_64/images
name=CentOS-Stream-GenericCloud-10-20261124.0.x86_64.qcow2
sha=66de9ff6dbfee457c672c005778d8b6e37c6e01260af31135b6830e02613889c
curl --proto '=https' --proto-redir '=https' -fsSL --retry 2 --max-time 240 "$base/$name" -o "$stage/base.qcow2"
curl --proto '=https' --proto-redir '=https' -fsSL --max-time 35 "$base/$name.SHA256SUM" -o "$stage/vendor.sum"
grep -Fx "SHA256 ($name) = $sha" "$stage/vendor.sum"
echo "$sha  $stage/base.qcow2" | sha256sum --strict -c -
[[ $(stat -c %s "$stage/base.qcow2") == 1091698688 ]]
python3 -I -B qa/fetch.py "$seed"
gpg --batch --show-keys --with-colons "$seed/project/application-key.asc" | grep -Fx 'fpr:::::::::436605859CA9E92B0D52DB1918099D3764EAA143:'
createrepo_c --quiet --checksum sha256 "$seed/vendor"
cp qa/{user-data,meta-data,network-config,guest.sh,open.py,browser.py,receipt.py} "$seed/"
genisoimage -quiet -iso-level 3 -volid cidata -joliet -rational-rock -o "$stage/seed.iso" "$seed"
cp /usr/share/OVMF/OVMF_VARS_4M.fd "$stage/vars.fd"
qemu-img create -q -f qcow2 -F qcow2 -b "$stage/base.qcow2" "$stage/guest.qcow2" 18G
rc=0
timeout -k 10s 600s qemu-system-x86_64 -accel kvm -machine q35 -cpu host -smp 3 -m 4096 \
    -nographic -no-reboot -nic none -monitor none -serial stdio \
    -device virtio-serial-pci -chardev file,id=proof,path="$stage/proof.log" -device virtconsole,chardev=proof \
    -drive if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd \
    -drive if=pflash,format=raw,file="$stage/vars.fd" -drive if=virtio,format=qcow2,file="$stage/guest.qcow2" \
    -drive if=virtio,format=raw,readonly=on,file="$stage/seed.iso" >"$stage/private-boot.log" 2>&1 || rc=$?
python3 -I -B qa/readback.py "$stage/proof.log" "$rc" results

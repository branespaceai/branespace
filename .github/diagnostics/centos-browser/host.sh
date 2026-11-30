#!/bin/bash
set -euo pipefail

diag="$PWD/observer/.github/diagnostics/centos-browser"
source="$PWD/product"
subject=547651f1fb5b4339e94a157d846c549d11f8f4ad
test "$(git -C "$source" rev-parse HEAD)" = "$subject"
test "$(uname -m)" = x86_64
test -c /dev/kvm
sudo setfacl -m "u:$(id -un):rw" /dev/kvm
stage=$(mktemp -d)
seed="$stage/seed"
mkdir -m 700 "$seed" "$stage/python" "$seed/vendor" "$PWD/results"
base=https://cloud.centos.org/centos/10-stream/x86_64/images
name=CentOS-Stream-GenericCloud-10-20261124.0.x86_64.qcow2
digest=66de9ff6dbfee457c672c005778d8b6e37c6e01260af31135b6830e02613889c
curl --proto '=https' -fsSL --retry 2 --max-time 180 "$base/$name" -o "$stage/base.qcow2"
curl --proto '=https' -fsSL --max-time 45 "$base/$name.SHA256SUM" -o "$stage/vendor.sum"
grep -Fx "SHA256 ($name) = $digest" "$stage/vendor.sum"
echo "$digest  $stage/base.qcow2" | sha256sum --check
test "$(stat -c %s "$stage/base.qcow2")" = 1091698688
qemu-img create -q -f qcow2 -F qcow2 -b "$stage/base.qcow2" "$stage/guest.qcow2" 16G

driver=geckodriver-v0.37.1-linux64.tar.gz
curl --proto '=https' -fsSL --retry 2 --max-time 75 "https://github.com/mozilla/geckodriver/releases/download/v0.37.1/$driver" -o "$stage/$driver"
echo "e815130ea95983e162ae91843b48d3a3ce991735635fce83a647afde21e09f7e  $stage/$driver" | sha256sum --check
tar -xOzf "$stage/$driver" geckodriver > "$seed/geckodriver"
echo "2c3bc9fdf216ddecd7770fbbf94dfcf56f5139d60e3e04893b1f73fdb78b62bf  $seed/geckodriver" | sha256sum --check
python -I -S -B "$diag/prepare-runtime.py" "$stage/python" "$seed/runtime.tgz" "$source"
git -C "$source" archive --format=tar.gz --output="$seed/product.tgz" "$subject" -- branespace tools
echo "$subject" > "$seed/source-commit"

# Stage only public, distribution-signed packages. The guest has no external NIC.
image=quay.io/centos/centos@sha256:6f44e96a48cd7387c2e8c2f26c41347a8d6ea9056b339c5c53c73303424b2327
docker run --rm --platform=linux/amd64 --cpus=2 --memory=3g --pids-limit=256 \
  -v "$seed/vendor:/transfer" -v "$diag/vendor.sh:/vendor.sh:ro" "$image" /bin/bash /vendor.sh
cp "$diag"/{user-data,meta-data,network-config,guest-root.sh,observe.py,features.py} "$seed/"
genisoimage -quiet -volid cidata -joliet -rational-rock -o "$stage/seed.iso" "$seed"
cp /usr/share/OVMF/OVMF_VARS_4M.fd "$stage/vars.fd"
rc=0
timeout -k 5s 330s qemu-system-x86_64 -accel kvm -machine q35 -cpu host -smp 2 -m 3072 \
  -nographic -no-reboot -nic none -monitor none -serial stdio \
  -device virtio-serial-pci -chardev file,id=proof,path="$stage/proof.log" -device virtconsole,chardev=proof \
  -drive if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd \
  -drive if=pflash,format=raw,file="$stage/vars.fd" -drive if=virtio,format=qcow2,file="$stage/guest.qcow2" \
  -drive if=virtio,format=raw,readonly=on,file="$stage/seed.iso" > "$stage/guest.log" 2>&1 || rc=$?
tr -d '\r' < "$stage/proof.log" > "$stage/plain.log"
tail -35 "$stage/plain.log"
if ! grep -Fxq 'CENTOS_OBSERVATION_EXIT 0' "$stage/plain.log" || test "$rc" -ne 0; then
  tail -26 "$stage/guest.log"
  exit 1
fi
python -I -S -B "$diag/result.py" "$stage/plain.log" "$PWD/results"

#!/bin/bash
set -euo pipefail
umask 077
diag=$(realpath .github/diagnostics/centos-package)
old=$(realpath .github/diagnostics/centos-browser)
cfg="$diag/selected-input.json"
packet=$1
digest=$(jq -er .tar_sha256 "$cfg")
test "$(uname -m)" = x86_64
echo "$digest  $packet" | sha256sum --check
test "$(stat -c %s "$packet")" = "$(jq -er .size "$cfg")"
stage=$(mktemp -d)
seed="$stage/seed"
mkdir -p "$seed/vendor" "$PWD/results"
source_url=https://cloud.centos.org/centos/10-stream/x86_64/images
image_name=CentOS-Stream-GenericCloud-10-20261124.0.x86_64.qcow2
image_sha=66de9ff6dbfee457c672c005778d8b6e37c6e01260af31135b6830e02613889c
curl --proto '=https' -fsSL --retry 2 --max-time 180 "$source_url/$image_name" -o "$stage/base.qcow2"
curl --proto '=https' -fsSL --max-time 45 "$source_url/$image_name.SHA256SUM" -o "$stage/vendor.sum"
grep -Fx "SHA256 ($image_name) = $image_sha" "$stage/vendor.sum"
echo "$image_sha  $stage/base.qcow2" | sha256sum --check
test "$(stat -c %s "$stage/base.qcow2")" = 1091698688
# The rolling CentOS mirror may have updated systemd, OpenSSL and RPM since
# this cloud image was built. Resolve against the actual installed database.
mkdir "$stage/guest-db"
if ! sudo env LIBGUESTFS_BACKEND=direct guestfish --ro -a "$stage/base.qcow2" -i \
    copy-out /usr/lib/sysimage/rpm "$stage/guest-db"; then
  sudo env LIBGUESTFS_BACKEND=direct guestfish --ro -a "$stage/base.qcow2" -i \
    copy-out /var/lib/rpm "$stage/guest-db"
fi
sudo test -s "$stage/guest-db/rpm/rpmdb.sqlite"
cp "$packet" "$seed/inputs.tgz"
cp "$cfg" "$seed/"
cp "$diag"/{guest.sh,material.py,installed.py,user-data} "$seed/"
cp "$old"/{meta-data,network-config} "$seed/"
image=quay.io/centos/centos@sha256:6f44e96a48cd7387c2e8c2f26c41347a8d6ea9056b339c5c53c73303424b2327
docker run --rm --platform=linux/amd64 --cpus=2 --memory=3g --pids-limit=256 \
  -v "$seed/vendor:/transfer" -v "$diag/vendor.sh:/vendor.sh:ro" \
  -v "$stage/guest-db/rpm:/guest-rpmdb:ro" "$image" /bin/bash /vendor.sh
# Transfer only public signed output from the builder into the separate consumer.
truncate -s 1400M "$stage/transport.raw"
mkfs.ext4 -q -L BRANEFEED "$stage/transport.raw"
for phase in producer consumer; do
  run="$stage/$phase"
  mkdir "$run"
  echo "$phase" > "$seed/phase"
  qemu-img create -q -f qcow2 -F qcow2 -b "$stage/base.qcow2" "$run/disk.qcow2" 27G
  cp /usr/share/OVMF/OVMF_VARS_4M.fd "$run/vars.fd"
  if test "$phase" = producer; then
    extra=''
  else
    extra=',readonly=on'
  fi
  genisoimage -quiet -volid cidata -joliet -rational-rock -o "$run/seed.iso" "$seed"
  # Opening the image with libguestfs may restore the host KVM device's
  # permissions. Grant only the ordinary job user access at the point of use.
  sudo setfacl -m "u:$(id -u):rw" /dev/kvm
  python -I -S -B -c 'import fcntl, os; fd=os.open("/dev/kvm",os.O_RDWR); assert fcntl.ioctl(fd,0xae00,0)==12; os.close(fd)'
  rc=0
  timeout -k 6s 600s qemu-system-x86_64 -accel kvm -machine q35 -cpu host -smp 3 -m 4500 \
    -nographic -no-reboot -nic none -monitor none -serial stdio \
    -device virtio-serial-pci -chardev file,id=proof,path="$run/proof.log" -device virtconsole,chardev=proof \
    -drive if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd \
    -drive if=pflash,format=raw,file="$run/vars.fd" -drive if=virtio,format=qcow2,file="$run/disk.qcow2" \
    -drive if=virtio,format=raw,readonly=on,file="$run/seed.iso" \
    -drive "if=virtio,format=raw,file=$stage/transport.raw$extra" >"$run/boot.log" 2>&1 || rc=$?
  tr -d '\r' <"$run/proof.log" >"$run/public.log"
  tail -45 "$run/public.log"
  if ! grep -Fxq 'CENTOS_PACKAGE_EXIT 0' "$run/public.log" || test "$rc" -ne 0; then
    tail -22 "$run/boot.log"
    exit 1
  fi
  python -I -S -B "$diag/material.py" record "$phase" "$run/public.log" "$PWD/results" "$seed"
  # Source inputs are exclusively for the builder. The clean consumer receives
  # only its public signature checker, selected control and offline vendor repo.
  if test "$phase" = producer; then
    mv "$seed/inputs.tgz" "$stage/producer-inputs.tgz"
    python -I -S -B "$diag/material.py" verifier "$stage/producer-inputs.tgz" "$cfg" "$seed"
  fi
done

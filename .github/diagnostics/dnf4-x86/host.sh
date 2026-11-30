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
python - <<'PY'
import fcntl,os
with open('/dev/kvm','rb+') as kvm:
    assert fcntl.ioctl(kvm,0xAE00,0)==12
    os.close(fcntl.ioctl(kvm,0xAE01,0))
PY
printf 'quit\n' | /usr/bin/qemu-system-x86_64 -accel kvm -machine q35 -cpu host -m 128 -S -nodefaults -display none -monitor stdio
echo BRANE_X86_NATIVE_QEMU_KVM_OPENED
diag="$(realpath .github/diagnostics/dnf4-x86)"
old="$(realpath .github/diagnostics/distro-guest)"
stage="$(mktemp -d)"
mkdir -m700 "$stage"/{inputs,fixture,seed,prep}
in="$stage/inputs"
fixture="$stage/fixture"
seed="$stage/seed"
image='quay.io/centos/centos@sha256:6f44e96a48cd7387c2e8c2f26c41347a8d6ea9056b339c5c53c73303424b2327'
toolbox="brane-rd-dnf4-x86:$GITHUB_RUN_ID"
echo '6992eef4f4168f0c42d023fd9f1115dcae99fa2a235c9ef286f80e88aa0766a6  '"$diag/source.tgz" | sha256sum -c -
tar xzf "$diag/source.tgz" -C "$in" --no-same-owner
python -I -S -B "$diag/prepare-runtime.py" "$stage/prep" "$in/runtime.tgz" "$in/source"
python -I -S -B "$diag/fetch_x86_wheels.py" "$diag/x86-wheelhouse.json" "$in/wheels"
docker build --platform=linux/amd64 --tag "$toolbox" - < "$diag/Toolbox"
docker run --rm --platform=linux/amd64 --network=none --cap-drop=ALL --security-opt=no-new-privileges --user "$(id -u):$(id -g)" --pids-limit=192 --cpus=2 --memory=2g   -v "$in:/inputs:ro" -v "$diag:/diag:ro" -v "$fixture:/transfer" "$toolbox" /bin/bash /diag/build.sh
# Use a distinct, unmodified CentOS base to resolve the ordinary desktop runtime
# dependencies. The build container has additional OS packages already installed.
docker run --rm --platform=linux/amd64 --pids-limit=128 --cpus=2 --memory=1g -v "$fixture:/out" "$image" /bin/bash -ec '
  set -euo pipefail
  mkdir /out/vendor
  dnf -y --setopt=install_weak_deps=0 --setopt=timeout=25 --setopt=retries=2 --downloadonly --downloaddir=/out/vendor install /out/r1/*.rpm
  rpm --import /etc/pki/rpm-gpg/RPM-GPG-KEY-centosofficial-SHA256
  for p in /out/vendor/*.rpm; do
    name="$(rpm -qp --qf "%{NAME}" "$p")"
    case "$name" in
      branespace|branespace-dnf4-transaction) cmp "$p" "/out/r1/${p##*/}"; rm "$p" ;;
      *) rpmkeys --checksig "$p" >/dev/null ;;
    esac
  done
  set -- /out/vendor/*.rpm
  test "$#" -ge 5
  chmod -R a+rX /out/vendor
  chown -R --reference=/out /out/vendor'
docker run --rm --network=none --cap-drop=ALL --security-opt=no-new-privileges --user "$(id -u):$(id -g)" -v "$fixture:/out" "$toolbox" /usr/bin/createrepo_c --checksum sha256 /out/vendor
cp "$diag/rehearse_dnf4.py" "$fixture/"
touch "$fixture/disposable-fixture"
tar -cf "$seed/fixture.tar" -C "$fixture" .
(cd "$seed" && sha256sum fixture.tar >fixture.sha256)
cat "$seed/fixture.sha256"
cp "$diag"/{guest-root.sh,verify-guest.sh,user-data} "$seed/"
cp "$old"/{meta-data,network-config} "$seed/"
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
for variant in normal remaining-file; do
  run="$stage/$variant"
  mkdir -m700 "$run"
  echo "$variant" > "$seed/variant"
  qemu-img create -q -f qcow2 -F qcow2 -b "$stage/base.qcow2" "$run/guest.qcow2"
  cp /usr/share/OVMF/OVMF_VARS_4M.fd "$run/vars.fd"
  genisoimage -quiet -volid cidata -joliet -rational-rock -o "$run/seed.iso" "$seed"
  rc=0
  timeout -k 5 255 /usr/bin/qemu-system-x86_64 -accel kvm -machine q35 -cpu host -smp 2 -m 2200 -nographic -no-reboot -nic none -monitor none -serial stdio     -device virtio-serial-pci -chardev file,id=proof,path="$run/proof.log" -device virtconsole,chardev=proof     -drive if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd     -drive if=pflash,format=raw,file="$run/vars.fd"     -drive if=virtio,format=qcow2,file="$run/guest.qcow2"     -drive if=virtio,format=raw,readonly=on,file="$run/seed.iso" >"$run/guest.log" 2>&1 || rc=$?
  tr -d '\r' <"$run/proof.log" > "$run/results"
  cat "$run/results"
  if ! grep -Fx 'BRANE_GUEST_DONE 0' "$run/results" || ! grep -Fx "BRANE_DNF_CASE $variant PASS" "$run/results"; then
     tail -40 "$run/guest.log"; exit 1
  fi
  grep -Fx BRANE_USER_1000_FILE_PRESERVED "$run/results"
  grep -Fx BRANE_BOOTED_KERNEL_MATCHES_SIGNED_RPM "$run/results"
  test "$rc" = 0
done
echo BRANE_CENTOS_X86_64_TWO_COMPLETE_DNF_LIFECYCLES

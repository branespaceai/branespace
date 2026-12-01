#!/bin/bash
set -u
# Runs only in the single-user, offline Canonical live machine seeded by the
# separate QEMU controller. No package setup or media is mounted on the host.
if ! mkdir /run/brane-private-apt-native 2>/dev/null; then exit 0; fi
systemctl mask --runtime --now serial-getty@hvc0.service >/dev/null 2>&1 || true
marker() { printf '\n%s\n' "$1" >/dev/hvc0; }
native() {
  set -Eeuo pipefail
  trap 'marker "APT_NATIVE_REFUSAL_LINE $LINENO"' ERR
  umask 077
  cd /mnt/braneq
  # The ISO9660 driver may translate uppercase primary identifiers to lowercase.
  # Each name must resolve to the original, host-verified index.
  if [[ -f CASESUMS ]]; then checksum_file=CASESUMS
  elif [[ -f casesums ]]; then checksum_file=casesums
  else marker "APT_NATIVE_NO_CHECKSUM_FILE"; return 1; fi
  marker "APT_NATIVE_CHECKSUM_NAME $checksum_file"
  sha256sum --strict --quiet -c "$checksum_file"
  marker "APT_NATIVE_ALL_INPUT_HASHES_MATCHED"
  read -r distribution architecture kernel case_sha transfer_sha deps_sha < route.txt
  . /etc/os-release
  [[ "$ID/$VERSION_ID" = "$distribution" && "$(uname -m)" = "$architecture" && "$(uname -r)" = "$kernel" ]]
  [[ "$case_sha" =~ ^[0-9a-f]{64}$ && "$transfer_sha" =~ ^[0-9a-f]{64}$ && "$deps_sha" =~ ^[0-9a-f]{64}$ ]]
  case "$architecture" in aarch64) dpkg_cpu=arm64;; x86_64) dpkg_cpu=amd64;; *) return 2;; esac
  [[ "$(dpkg --print-architecture)" = "$dpkg_cpu" ]]
  test -r /cdrom/.disk/info
  marker "APT_NATIVE_GUEST $ID/$VERSION_ID $architecture $kernel"
  # Resolve just the dedicated, previously blank 10 GiB output medium. Other
  # devices contain the authenticated, read-only OS and test data.
  disk=$(readlink -e /dev/disk/by-id/virtio-BQAPTWORK)
  test -b "$disk" && test "$(blockdev --getro "$disk")" = 0
  test "$(blockdev --getsize64 "$disk")" = 10737418240
  test "$(cat "/sys/class/block/${disk##*/}/serial")" = BQAPTWORK
  signatures=$(wipefs --no-act --noheadings --output TYPE "$disk")
  test -z "$signatures"
  mkfs.ext4 -q -L BQAPTWORK "$disk"
  install -d -m 0755 /q
  mount -o rw,nosuid,nodev "$disk" /q
  install -m 0755 -d /q/deps
  test "$(sha256sum deps.tar | cut -d' ' -f1)" = "$deps_sha"
  tar --no-same-owner --no-same-permissions -xf deps.tar -C /q/deps
  ( cd /q/deps
    test -f SHA256SUMS && sha256sum --strict --quiet -c SHA256SUMS
    shopt -s nullglob
    packages=(./*.deb)
    if ((${#packages[@]})); then
      DEBIAN_FRONTEND=noninteractive apt-get -o Dir::Etc::sourcelist=/dev/null -o Dir::Etc::sourceparts=- --no-remove --no-install-recommends -y install "${packages[@]}" >/q/apt.log 2>&1
    fi
  )
  for tool in git apt-get apt-ftparchive dpkg-deb dpkg-shlibdeps gpg gpgv readelf; do command -v "$tool" >/dev/null || { marker "APT_NATIVE_TOOL_MISSING $tool"; return 1; }; done
  if ! id braneapt >/dev/null 2>&1; then useradd --create-home --shell /bin/bash braneapt; fi
  test "$(id -u braneapt)" -ge 1000
  install -d -o braneapt -g braneapt -m 0700 /q/ordinary
  # Optical file permissions may retain the Mac builder's private UID. Give only
  # these verified public inputs to the named, independently checked guest user.
  install -o braneapt -g braneapt -m 0400 entry.py case.tar proof.jsn /q/ordinary/
  if [[ -f last.jsn ]]; then
    install -o braneapt -g braneapt -m 0400 last.jsn /q/ordinary/
    (cd /q/ordinary; runuser -u braneapt -- /usr/bin/python3 -I -S -B entry.py unpack-signed-public-for-lifecycle --archive case.tar --selection proof.jsn --archive-sha256 "$case_sha" --selection-sha256 "$transfer_sha" --previous last.jsn --work /q/ordinary/native) >/q/unpack.log 2>&1
    install -m 0755 -d /q/public
    marker "APT_REUSED_SIGNED_READBACK $(sha256sum last.jsn | cut -d' ' -f1)"
    python3 -I -S -B /mnt/braneq/life.py >/dev/hvc0 2>/q/lifecycle-setup.log || return 1
    sync
    return 0
  fi
  (cd /q/ordinary; runuser -u braneapt -- /usr/bin/python3 -I -S -B entry.py execute --archive case.tar --selection proof.jsn --archive-sha256 "$case_sha" --selection-sha256 "$transfer_sha" --work /q/ordinary/native) >/q/ordinary.log 2>&1 || {
    /usr/bin/python3 -I -S -B - <<'PYCHECK' >/dev/hvc0
import pathlib,re
s=pathlib.Path("/q/ordinary.log").read_text(errors="replace").splitlines()
frames=[(pathlib.Path(a).name,b) for line in s if (m:=re.search(r'File "([^"]+)", line (\d+)',line)) for a,b in [m.groups()]]
allowed={"entry.py","target.py","binding.py","public_checks.py","native_consumer.py","native_apt_lane.py","original_application.py","tarfile.py","subprocess.py"}
for name,number in frames:
    if name in allowed:print("APT_ORDINARY_FAILURE",name,number)
for exc in ("AssertionError","ValueError","PermissionError","FileNotFoundError","CalledProcessError","RuntimeError","ModuleNotFoundError"):
    if any(line.startswith(exc) or line.startswith("subprocess."+exc) for line in s):
        print("APT_ORDINARY_ERROR",exc)
PYCHECK
    return 1;
  }
  receipt_pattern='^APT_NATIVE_ORIGINAL (admit|returned) ([0-9a-f]{64} ){3}[0-9a-f]{64}$'
  test "$(grep -Ec "$receipt_pattern" /q/ordinary.log)" = 1
  marker "$(grep -E "$receipt_pattern" /q/ordinary.log)"
  install -m 0755 -d /q/public
  install -m 0644 /q/ordinary/native/result.tar /q/ordinary/native/result.json /q/public/
  ( cd /q/public; sha256sum result.tar result.json > files.sha )
  sync
  if [[ -f life.py ]]; then
    # The separately retained package-manager readback is complete before this
    # disposable, privileged OS installation begins.
    python3 -I -S -B /mnt/braneq/life.py >/dev/hvc0 2>/q/lifecycle-setup.log || marker "APT_LIFECYCLE_INCOMPLETE"
    sync
  fi
}
(native) >/run/brane-private-apt-native/stages.log 2>&1
code=$?
marker "APT_NATIVE_FINISHED $code"
sync
systemctl poweroff --no-block
exit "$code"

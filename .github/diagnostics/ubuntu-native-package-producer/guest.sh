#!/bin/bash
set -u
if ! mkdir /run/brane-private-producer-started 2>/dev/null;then exit 0;fi
systemctl mask --runtime --now serial-getty@hvc0.service >/dev/null 2>&1 || true
log(){ printf '\n%s\n' "$1" >/dev/hvc0; }
build(){
  set -euo pipefail
  log "NATIVE_PRODUCER_OS $(cat /cdrom/.disk/info) $(uname -rsm)"
  test "$(uname -rsm)" = "Linux 7.0.0-30-generic x86_64"
  . /etc/os-release; test "$ID/$VERSION_ID" = ubuntu/26.04
  mkdir -m 755 /q
  mount -o rw,nosuid,nodev LABEL=BRANEWORK /q
  cd /mnt/braneq/deps
  sha256sum --quiet -c SHA256SUMS
  if compgen -G '*.deb' >/dev/null; then
    DEBIAN_FRONTEND=noninteractive apt-get -o Dir::Etc::sourcelist=/dev/null -o Dir::Etc::sourceparts=- --no-remove --no-install-recommends -y install ./*.deb > /q/apt.log 2>&1 || { grep -E '^E:' /q/apt.log | tail -2 >/dev/hvc0;return 3; }
  fi
  log "NATIVE_UBUNTU_TOOLCHAIN $(dpkg-query -W -f='${Version}' dpkg) $(getconf GNU_LIBC_VERSION)"
  id braneprod >/dev/null 2>&1 || useradd --create-home --shell /bin/bash braneprod
  install -d -o braneprod -g braneprod -m 0700 /q/worker
  if ! runuser -u braneprod -- /bin/bash /mnt/braneq/ordinary.sh >/q/ordinary.log 2>&1; then
    # Export bounded public diagnostics. Private authority never leaves this guest.
    grep -E '^(NATIVE_|[A-Za-z.]+(Error|Exception):)' /q/ordinary.log | cut -c1-300 | tail -10 >/dev/hvc0 || true
    return 4
  fi
  grep -E '^(NATIVE_|PRIVATE_APT_PRESIGN )' /q/ordinary.log | cut -c1-300 >/dev/hvc0
  install -d -m 0755 /q/public
  install -m 0644 /q/worker/unsigned-public/unsigned.tar /q/public/unsigned.tar
  install -m 0644 /q/worker/unsigned-public/unsigned.json /q/public/unsigned.json
  cd /q/public
  sha256sum unsigned.tar unsigned.json >/q/public/public.sha256
  log "NATIVE_PRODUCER_PUBLIC_READBACK $(sha256sum unsigned.tar | cut -d' ' -f1) $(sha256sum unsigned.json | cut -d' ' -f1)"
  sync
}
set +e
(build) >/run/brane-native-summary 2>&1
rc=$?
if [ "$rc" -ne 0 ]; then grep -E '(error|denied|unavailable|not found|No such file)' /run/brane-native-summary | tail -6 | cut -c1-220 >/dev/hvc0 || true;fi
log "NATIVE_PRODUCER_FINISHED $rc"
sync
systemctl poweroff --no-block


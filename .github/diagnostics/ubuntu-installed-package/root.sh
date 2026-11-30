#!/bin/bash
set -u
mkdir /run/brane-private-apt-check 2>/dev/null || exit 0
getent passwd braneqa >/dev/null || useradd --create-home --shell /bin/bash braneqa
systemctl mask --runtime --now serial-getty@hvc0.service >/dev/null 2>&1 || true
run_check() {
    set -euo pipefail
    echo "NATIVE_MEDIA $(cat /cdrom/.disk/info)"
    echo "NATIVE_KERNEL $(uname -srvmo)"
    systemd --version | head -1
    echo "NATIVE_OS $(. /etc/os-release && echo "$PRETTY_NAME")"
    echo "NATIVE_USER $(id braneqa)"
    dpkg-query -W -f='NATIVE_BASE ${binary:Package} ${Status} ${Version}\n' gnome-shell gdm3 ubuntu-session
    cd /mnt/braneq/ubuntu-dependencies
    if [ -s SHA256SUMS ]; then
        sha256sum -c SHA256SUMS
        export DEBIAN_FRONTEND=noninteractive
        apt-get -o Dir::Etc::sourcelist=/dev/null -o Dir::Etc::sourceparts=- --no-install-recommends --no-remove -y install /mnt/braneq/ubuntu-dependencies/*.deb
    fi
    cat /mnt/braneq/transfer/research.json
    /bin/sh /mnt/braneq/guest_x86_install.sh /mnt/braneq/transfer braneqa
    runuser -u braneqa -- /usr/bin/python3 -IB /mnt/braneq/ordinary.py
}
set +e
(run_check) >/run/brane-private-install-result 2>&1
rc=$?
cat /run/brane-private-install-result >/dev/hvc0
echo "BRANE_DESKTOP_GUEST_DONE $rc" >/dev/hvc0
sync
systemctl poweroff --no-block

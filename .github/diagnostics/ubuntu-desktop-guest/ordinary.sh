#!/bin/bash
set -euo pipefail
source /etc/os-release
echo "UBUNTU_VENDOR_FILE_BEGIN"
grep -E '^(ID|NAME|VERSION_ID|PLATFORM_ID)=' /usr/lib/os-release
stat -c 'UBUNTU_FILE_KIND %n %F uid=%u gid=%g mode=%a' /usr/lib/os-release /bin/sh "$(readlink -f /bin/sh)"
echo "UBUNTU_SH_REAL $(readlink -f /bin/sh)"
echo UBUNTU_VENDOR_FILE_END
test "$ID" = ubuntu && test "$VERSION_ID" = 24.04
test "$(uname -m)" = x86_64
test "$(id -u)" != 0
echo "UBUNTU_DESKTOP_DISTRIBUTION $PRETTY_NAME"
echo "UBUNTU_DESKTOP_MEDIA $(cat /cdrom/.disk/info)"
echo "UBUNTU_DESKTOP_KERNEL $(uname -srvmo)"
echo "UBUNTU_DESKTOP_PRINCIPAL $(id)"
test -d /cdrom/casper
dpkg-query -W -f='UBUNTU_DESKTOP_PACKAGE ${binary:Package} ${Status} ${Version}\n' gnome-shell gdm3 ubuntu-session
gnome-shell --version
echo "UBUNTU_DESKTOP_DISPLAY_MANAGER $(systemctl is-active display-manager.service || true)"
cd "$(mktemp -d)"
tar xzf /mnt/braneq/diag.tgz
tar xzf /mnt/braneq/runtime.tgz
runtime/bin/python3.14 -I -S -B .github/diagnostics/linux-host-admission/probe.py

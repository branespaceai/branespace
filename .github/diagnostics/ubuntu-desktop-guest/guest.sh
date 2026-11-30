#!/bin/bash
set -u
if ! mkdir /run/branespace-desktop-probe-started 2>/dev/null; then exit 0; fi
rc=0
getent passwd braneqa >/dev/null || useradd --create-home --shell /bin/bash braneqa
systemctl mask --runtime --now serial-getty@hvc0.service >/dev/null 2>&1 || true
runuser -u braneqa -- /bin/bash /mnt/braneq/ordinary.sh >/run/brane-result 2>&1 || rc=$?
cat /run/brane-result >/dev/hvc0
echo "BRANE_DESKTOP_GUEST_DONE $rc" >/dev/hvc0
sync
systemctl poweroff --no-block

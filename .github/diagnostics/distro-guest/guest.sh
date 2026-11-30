#!/bin/bash
set -euo pipefail
exec 2>&1
guestarch=$(uname -m)
source /etc/os-release
test "$ID" = centos && test "$VERSION_ID" = 10
test "$(ps -p 1 -o comm=)" = systemd
kernel=$(uname -r)
echo "BRANE_GUEST_OS $PRETTY_NAME"
echo "BRANE_GUEST_KERNEL $(uname -srvmo)"
echo "BRANE_GUEST_CGROUP $(stat -fc %T /sys/fs/cgroup)"
echo "BRANE_GUEST_BOOT_FIRMWARE $(test -d /sys/firmware/efi && echo EFI || echo BIOS)"
echo "BRANE_GUEST_IMAGE_ID $(rpm -q centos-stream-release)"
rpm -qi "kernel-core-$kernel" | sed -n '/^Name[[:space:]]*:/p;/^Version[[:space:]]*:/p;/^Release[[:space:]]*:/p;/^Signature[[:space:]]*:/p'
kfile=/usr/lib/modules/$kernel/vmlinuz
test -f "$kfile"
echo "BRANE_KERNEL_RPM_OWNER $(rpm -qf "$kfile")"
sha256sum "$kfile"
rpm -V "kernel-core-$kernel"
echo BRANE_KERNEL_RPM_CONTENT_VERIFIED
id
work=$(mktemp -d)
cd "$work"
tar -xzf /mnt/braneq/diagnostic.tar.gz
tar -xzf /mnt/braneq/runtime.tar.gz
if test -d python; then py=python/bin/python3.14; else py=runtime/bin/python3.14; fi
"$py" -I -S -B .github/diagnostics/distro-guest/observe.py "$guestarch"
if test -f /mnt/braneq/product.tar; then
    /bin/bash /mnt/braneq/product.sh </mnt/braneq/product.tar
fi

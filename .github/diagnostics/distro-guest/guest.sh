#!/bin/bash
set -euo pipefail
exec 2>&1
guestarch=$(uname -m)
source /etc/os-release
echo "BRANE_OS_RELEASE_BEGIN"
grep -E '^(ID|NAME|VERSION_ID|PLATFORM_ID)=' /usr/lib/os-release
stat -c 'BRANE_FILE_KIND %n %F uid=%u gid=%g mode=%a' /usr/lib/os-release /bin/sh "$(readlink -f /bin/sh)"
echo "BRANE_SH_REAL $(readlink -f /bin/sh)"
echo BRANE_OS_RELEASE_END
test "$ID" = centos && test "$VERSION_ID" = 10
test "$(ps -p 1 -o comm=)" = systemd
kernel=$(uname -r)
echo "BRANE_GUEST_OS $PRETTY_NAME"
echo "BRANE_GUEST_KERNEL $(uname -srvmo)"
echo "BRANE_GUEST_CGROUP $(stat -fc %T /sys/fs/cgroup)"
echo "BRANE_GUEST_BOOT_FIRMWARE $(test -d /sys/firmware/efi && echo EFI || echo BIOS)"
echo "BRANE_GUEST_IMAGE_ID $(rpm -q centos-stream-release)"
rpm -qi "kernel-core-$kernel" | sed -n '/^Name[[:space:]]*:/p;/^Version[[:space:]]*:/p;/^Release[[:space:]]*:/p;/^Signature[[:space:]]*:/,+2p'
kfile=/usr/lib/modules/$kernel/vmlinuz
test -f "$kfile"
echo "BRANE_KERNEL_RPM_OWNER $(rpm -qf "$kfile")"
sha256sum "$kfile"
rpm -V "kernel-core-$kernel"
echo BRANE_KERNEL_RPM_CONTENT_VERIFIED
id
work=$(mktemp -d)
cd "$work"
mkdir -m 700 "$work/keyring"
rpm --dbpath "$work/keyring" --initdb
rpmkeys --dbpath "$work/keyring" --import /mnt/braneq/key.asc
rpmkeys --dbpath "$work/keyring" --checksig -v /mnt/braneq/kernel.rpm
signed_line=$(rpm --dbpath "$work/keyring" -qp --qf '[%{FILENAMES} %{FILEDIGESTS}\n]' /mnt/braneq/kernel.rpm | awk -v want="$kfile" -v alias="/lib/modules/$kernel/vmlinuz" '$1 == want || $1 == alias { print $2 }' )
case "${#signed_line}" in
    64) echo "$signed_line  $kfile" | sha256sum -c - ;;
    128) echo "$signed_line  $kfile" | sha512sum -c - ;;
    *) echo "Missing signed checksum for running kernel" >&2; exit 1 ;;
esac
echo BRANE_BOOTED_KERNEL_MATCHES_SIGNED_RPM
tar -xzf /mnt/braneq/diag.tgz
tar -xzf /mnt/braneq/runtime.tgz
if test -d python; then py=python/bin/python3.14; else py=runtime/bin/python3.14; fi
"$py" -I -S -B .github/diagnostics/distro-guest/observe.py "$guestarch"
if test -f /mnt/braneq/product.tar; then
    /bin/bash /mnt/braneq/product.sh </mnt/braneq/product.tar
fi

#!/bin/bash
set -euo pipefail
cd /mnt/braneq
test "$(uname -m)" = x86_64
test "$(uname -r)" = 6.12.0-284.el10.x86_64
runuser -u braneqa -- /bin/bash /mnt/braneq/verify-guest.sh
test "$(id -u braneqa)" = 1000
test "$(getconf LONG_BIT)" = 64
rpm -q dnf python3-dnf libdnf rpm glibc
case "$(cat variant)" in normal|remaining-file) ;; *) exit 2;; esac
sha256sum --strict --check fixture.sha256
root=/var/lib/branespace-dnf4-rehearsal
test ! -e "$root"
install -d -m0755 "$root"
tar -xf fixture.tar -C "$root" --no-same-owner
test ! -e /etc/pki/rpm-gpg/branespace-application.asc
runuser -u braneqa -- /bin/bash -c 'umask 077; head -c 32 /dev/urandom >"$HOME/.dnf4-preserved"; sha256sum "$HOME/.dnf4-preserved" >"$HOME/.dnf4-preserved.sha"'
before=$(stat -c '%d:%i:%a:%u:%g:%s:%Y' /home/braneqa/.dnf4-preserved)
cd "$root"
rpm --dbpath "$root/key-check" --initdb
rpm --dbpath "$root/key-check" --import branespace-application.asc
for file in r{1,2}/*.rpm; do
  rpmkeys --dbpath "$root/key-check" --checksig -v "$file" | tee /tmp/braneq-rpm-facts
  grep -Eq 'Signature.*: OK' /tmp/braneq-rpm-facts
  test "$(rpm -qp --qf '%{ARCH}' "$file")" = x86_64
  printf 'BRANE_SIGNED_RPM '; rpm -qp --qf '%{NAME}-%{VERSION}-%{RELEASE}.%{ARCH}\n' "$file"
  sha256sum "$file"
done
/usr/bin/python3.12 -I -S -B rehearse_dnf4.py "$(cat /mnt/braneq/variant)"
runuser -u braneqa -- /bin/bash -c 'test "$(id -u)" = 1000; test -r "$HOME/.dnf4-preserved"; sha256sum -c "$HOME/.dnf4-preserved.sha"; test ! -e /opt/branespace; test ! -e /usr/libexec/branespace-dnf4-transaction.so'
test "$before" = "$(stat -c '%d:%i:%a:%u:%g:%s:%Y' /home/braneqa/.dnf4-preserved)"
echo "BRANE_USER_1000_FILE_PRESERVED"
echo "BRANE_DNF_CASE $(cat /mnt/braneq/variant) PASS"

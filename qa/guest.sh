#!/bin/bash
set -Eeuo pipefail
umask 022
ulimit -c 0
stage=identity
report() { printf 'H1QA %s\n' "$1" > /dev/hvc0; }
trap 'report "failed $stage $LINENO"' ERR
cd /mnt/braneq
source /etc/os-release
[[ $ID/$VERSION_ID == centos/10 && $(uname -r) == 6.12.0-284.el10.x86_64 ]]
[[ $(ls /sys/class/net) == lo && $(getenforce) == Enforcing && $(id -u braneqa) == 1000 ]]
[[ ! -e /opt/branespace && ! -e /home/braneqa/.branespace ]]
report identity
stage=keys
vendor_key=/etc/pki/rpm-gpg/RPM-GPG-KEY-centosofficial-SHA256
printf '%s  %s\n' 5af55449d6c9bc594e2e2fb7222374cb25a8ad2d8ea6ce3de894a3201944daa2 "$vendor_key" | sha256sum --strict -c -
printf '%s  %s\n' b67ca960e59b0e153da2f168c258e68070bd8d4c41d531a8dd49dafb504ba35b /mnt/braneq/project/application-key.asc | sha256sum --strict -c -
rpmkeys --import "$vendor_key" /mnt/braneq/project/application-key.asc
stage=install
/usr/bin/dnf-3 -qy --disablerepo='*' --setopt=install_weak_deps=0 \
  --repofrompath=qa-vendor,file:///mnt/braneq/vendor --setopt=qa-vendor.gpgcheck=1 \
  --setopt=qa-vendor.gpgkey=file://"$vendor_key" --setopt='qa-vendor.excludepkgs=branespace*' \
  --repofrompath=qa-product,file:///mnt/braneq/project/dnf/centos/10/x86_64 \
  --setopt=qa-product.gpgcheck=1 --setopt=qa-product.repo_gpgcheck=1 \
  --setopt=qa-product.gpgkey=file:///mnt/braneq/project/application-key.asc \
  --setopt='qa-product.includepkgs=branespace,branespace-dnf4-transaction' \
  install branespace-0.1.0-2.x86_64 branespace-dnf4-transaction-0.1.0-2.x86_64 firefox-153.7.0-1.el10.x86_64
[[ $(rpm -q --qf '%{SHA256HEADER}' branespace) == 3f62d484fe941a4c945e5778d13a7632a323554fbf7f59af2bfc9dff5fe77bd1 ]]
[[ $(rpm -q --qf '%{SHA256HEADER}' branespace-dnf4-transaction) == 0c7bd0c323f220348d78d05bdf87db2c0c741285a96723e8c06e9ce0d5ffb237 ]]
echo 'bcd4d375a2eb971743487607b37b2ba9bce1947e8ec3eaf8781ad182f44d7f0f  /opt/branespace/release/core.whl' | sha256sum --strict -c -
rpm -V branespace branespace-dnf4-transaction
report signed-install
stage=principal
if [[ ! -S /run/user/1000/bus ]]; then
    systemd-run --quiet --unit=branespace-public-first-open-session --property=User=braneqa --property=PAMName=login /usr/bin/sleep 600
fi
for n in {1..35}; do [[ -S /run/user/1000/bus ]] && break; sleep 1; done
[[ -S /run/user/1000/bus && $(loginctl show-user 1000 --property=Linger --value) == no ]]
report ordinary-session
stage=first-open
rc=0
/usr/bin/setpriv --reuid=braneqa --regid=braneqa --clear-groups /usr/bin/env -i HOME=/home/braneqa USER=braneqa LOGNAME=braneqa LANG=C LC_ALL=C \
    PATH=/usr/sbin:/usr/bin:/sbin:/bin XDG_RUNTIME_DIR=/run/user/1000 DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus \
    /opt/branespace/runtime/bin/python3.14 -I -B /mnt/braneq/open.py || rc=$?
# Only the fixed, content-free result crosses the VM boundary. Arguments and browser profile stay in the guest.
/usr/bin/python3 -I -B /mnt/braneq/receipt.py /home/braneqa/timing-result.json /dev/hvc0
[[ $rc == 0 ]]
report completed

#!/bin/bash
set -euo pipefail
export LC_ALL=C
. /etc/os-release
test "$ID:$VERSION_ID:$(uname -m)" = centos:10:x86_64
test "$(ps -p 1 -o comm=)" = systemd
seed=/mnt/braneq
rpmkeys --import "$seed/vendor/centos-key.asc"
dnf -yq --disablerepo='*' --repofrompath=qa-vendor,file:///mnt/braneq/vendor \
  --setopt=qa-vendor.gpgcheck=1 --setopt=qa-vendor.gpgkey=file:///mnt/braneq/vendor/centos-key.asc \
  --setopt=install_weak_deps=0 install firefox
rpm -q --qf 'CENTOS_VENDOR_FIREFOX %{NAME}-%{VERSION}-%{RELEASE}.%{ARCH}\n' firefox
stage=/opt/brane-qa
install -d -m 755 "$stage/source" "$stage/bin"
tar -xzf "$seed/product.tgz" --no-same-owner -C "$stage/source"
tar -xzf "$seed/runtime.tgz" --no-same-owner -C "$stage"
install -m 0755 "$seed/geckodriver" "$stage/bin/geckodriver"
runuser -u braneqa -- "$stage/runtime/bin/python3.14" -I -S -B "$seed/observe.py"

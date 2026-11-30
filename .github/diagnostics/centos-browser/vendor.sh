#!/bin/bash
set -euo pipefail
export LC_ALL=C
key=/etc/pki/rpm-gpg/RPM-GPG-KEY-centosofficial-SHA256
test -s "$key"
rpmkeys --import "$key"
# A fresh installroot captures even libraries already installed in the toolbox.
dnf -qy --setopt="*.gpgkey=file://$key" --setopt=gpgcheck=1 --setopt=install_weak_deps=0 install dnf-plugins-core createrepo_c gnupg2
gpg --batch --show-keys --with-colons "$key" | grep -F '99DB70FAE1D7CE227FB6488205B555B38483C65D:'
dnf -qy --setopt="*.gpgkey=file://$key" --setopt=install_weak_deps=0 download --resolve --alldeps --destdir /transfer firefox
for package in /transfer/*.rpm; do
  rpmkeys --checksig "$package" | grep -E 'signatures OK$' >/dev/null
done
createrepo_c --quiet --checksum sha256 /transfer
cp "$key" /transfer/centos-key.asc
chmod -R a+rX /transfer

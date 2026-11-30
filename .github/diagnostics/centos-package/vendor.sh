#!/bin/bash
set -euo pipefail
export LC_ALL=C
key=/etc/pki/rpm-gpg/RPM-GPG-KEY-centosofficial-SHA256
test -s "$key"
rpmkeys --import "$key"
opts=(--setopt="*.gpgkey=file://$key" --setopt=gpgcheck=1 --setopt=install_weak_deps=0)
dnf -qy "${opts[@]}" install dnf-plugins-core createrepo_c gnupg2
gpg --batch --show-keys --with-colons "$key" | grep -F '99DB70FAE1D7CE227FB6488205B555B38483C65D:'
dnf -qy "${opts[@]}" --enablerepo=crb download --resolve --alldeps --destdir /transfer \
  git-core rpm-build rpm-sign gnupg2 createrepo_c gcc gcc-c++ libdnf-devel rpm-devel libarchive-devel \
  openssl-devel cpio findutils procps-ng firefox xdg-utils gtk3 tk python3-dnf-plugins-core \
  glibc systemd libgcc libstdc++ zlib libX11 libXft fontconfig freetype libXrender dbus-daemon \
  /usr/bin/xterm /usr/bin/pkexec xml-common python3-dnf python3-rpm
for package in /transfer/*.rpm; do
  rpmkeys --checksig "$package" | grep -E 'signatures OK$' >/dev/null
done
createrepo_c --quiet --checksum sha256 /transfer
cp "$key" /transfer/centos-key.asc
chmod -R a+rX /transfer

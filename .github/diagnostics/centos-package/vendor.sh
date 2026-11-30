#!/bin/bash
set -euo pipefail
export LC_ALL=C
key=/etc/pki/rpm-gpg/RPM-GPG-KEY-centosofficial-SHA256
test -s "$key"
rpmkeys --import "$key"
opts=(--setopt="*.gpgkey=file://$key" --setopt=gpgcheck=1 --setopt=install_weak_deps=0)
dnf -qy "${opts[@]}" install dnf-plugins-core createrepo_c gnupg2
gpg --batch --show-keys --with-colons "$key" | grep -F '99DB70FAE1D7CE227FB6488205B555B38483C65D:'
packages=(
  git-core rpm-build rpm-sign gnupg2 createrepo_c gcc gcc-c++ libdnf-devel rpm-devel libarchive-devel
  openssl-devel cpio findutils procps-ng firefox xdg-utils gtk3 tk python3-dnf-plugins-core
  glibc systemd libgcc libstdc++ zlib libX11 libXft fontconfig freetype libXrender dbus-daemon
  /usr/bin/xterm /usr/bin/pkexec xml-common python3-dnf python3-rpm
)
dnf -qy "${opts[@]}" --enablerepo=crb download --resolve --alldeps --destdir /transfer "${packages[@]}"
guest_root=/var/tmp/selected-guest
dbpath=$(rpm --eval '%{_dbpath}')
case "$dbpath" in /var/lib/rpm|/usr/lib/sysimage/rpm) ;; *) exit 1 ;; esac
mkdir -p "$guest_root$dbpath" "$guest_root/etc"
cp -a /guest-rpmdb/. "$guest_root$dbpath/"
cp -a /etc/{dnf,yum.repos.d,pki} "$guest_root/etc/"
test "$(rpm --root "$guest_root" -q --qf '%{VERSION}-%{RELEASE}' systemd)" = 257-35.el10
test "$(rpm --root "$guest_root" -q --qf '%{VERSION}-%{RELEASE}' rpm-libs)" = 4.19.1.1-29.el10
# Standard DNF selects exact upgrades of installed dependent packages, even
# those which are absent from the minimal container and the requested list.
dnf -qy --installroot="$guest_root" --releasever=10 "${opts[@]}" --enablerepo=crb \
  --downloadonly --downloaddir=/transfer install "${packages[@]}"
for package in /transfer/*.rpm; do
  rpmkeys --checksig "$package" | grep -E 'signatures OK$' >/dev/null
done
createrepo_c --quiet --checksum sha256 /transfer
cp "$key" /transfer/centos-key.asc
chmod -R a+rX /transfer

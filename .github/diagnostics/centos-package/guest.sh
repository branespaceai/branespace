#!/bin/bash
set -euo pipefail
export LC_ALL=C
seed=/mnt/braneq
stage=/home/braneqa/observation
cfg="$seed/selected-input.json"
. /etc/os-release
test "$ID:$VERSION_ID:$(uname -m)" = centos:10:x86_64
test "$(ps -p 1 -o comm=)" = systemd
test "$(getenforce)" = Enforcing
test "$(id -u braneqa)" = 1000
install -d -m 0700 -o braneqa -g braneqa "$stage"
install -d -m755 /mnt/brane-feed
rpmkeys --import "$seed/vendor/centos-key.asc"
vendor=(--disablerepo='*' --repofrompath=qa-vendor,file:///mnt/braneq/vendor --setopt=qa-vendor.gpgcheck=1 --setopt=qa-vendor.gpgkey=file:///mnt/braneq/vendor/centos-key.asc --setopt=install_weak_deps=0)
qa=(runuser -u braneqa --)
py=/usr/bin/python3
if test "$(cat "$seed/phase")" = producer; then
  dnf -qy "${vendor[@]}" install git-core rpm-build rpm-sign gnupg2 createrepo_c gcc gcc-c++ libdnf-devel rpm-devel libarchive-devel openssl-devel cpio findutils procps-ng
  "${qa[@]}" "$py" -I -B "$seed/material.py" extract "$seed/inputs.tgz" "$cfg" "$stage/inputs"
  read -r selection builder verifier < <("$py" -I -S -B "$seed/material.py" inputs "$cfg")
  "${qa[@]}" "$py" -I -B "$stage/inputs/$builder" --inputs "$stage/inputs" --selection-sha256 "$selection" --workspace "$stage/build" --revision 1
  public="$stage/build/verified-transfer"
  test -s "$public/repository.json"
  mount -o nodev,nosuid /dev/disk/by-label/BRANEFEED /mnt/brane-feed
  "$py" -I -B "$seed/material.py" export "$public" /mnt/brane-feed "$stage/inputs/$verifier" "$cfg"
  sync
  umount /mnt/brane-feed
else
  dnf -qy "${vendor[@]}" install gnupg2 procps-ng
  test ! -e /opt/branespace
  ! rpm -q branespace >/dev/null 2>&1
  mount -o ro,noload,nodev,nosuid,noexec /dev/disk/by-label/BRANEFEED /mnt/brane-feed
  "$py" -I -B "$seed/material.py" import /mnt/brane-feed "$seed/producer.json" /var/tmp/brane-public
  read -r repo_sha test_fingerprint < <("$py" -I -S -B "$seed/material.py" selectors "$seed/producer.json")
  "${qa[@]}" "$py" -I -B "$seed/verify.py" --transfer /var/tmp/brane-public --repository-sha256 "$repo_sha" --test-fingerprint "$test_fingerprint" --output "$stage/verified"
  root=/var/tmp/brane-public/public/production
  test -f "$root/application-key.asc"
  metadata=$(find "$root" -name repomd.xml -type f)
  test -n "$metadata" && test -f "$metadata.asc"
  repo_dir=$(dirname "$(dirname "$metadata")")
  rpmkeys --import "$root/application-key.asc"
  dnf -y "${vendor[@]}" --repofrompath="brane-stable,file://$repo_dir" \
    --setopt=brane-stable.gpgcheck=1 --setopt=brane-stable.repo_gpgcheck=1 \
    --setopt=brane-stable.gpgkey=file://"$root/application-key.asc" install 'branespace-0.1.0-1.x86_64'
  rpm -q --qf 'INSTALLED %{NAME}-%{VERSION}-%{RELEASE}.%{ARCH}\n' branespace branespace-dnf4-transaction
  rpm -V branespace branespace-dnf4-transaction
  "${qa[@]}" "$py" -I -B "$seed/installed.py" "$cfg" "$seed/producer.json" "$stage/verified/independent-centos-feed.json"
  umount /mnt/brane-feed
fi

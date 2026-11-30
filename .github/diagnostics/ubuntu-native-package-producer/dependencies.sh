#!/bin/bash
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
. /etc/os-release
test "$ID/$VERSION_ID" = ubuntu/26.04 && test "$(dpkg --print-architecture)" = amd64
apt-get -qq update
mkdir -p /dest/partial
apt-get -o Dir::State::status=/inputs/live.status -o Dir::Cache::archives=/dest -o Debug::NoLocking=true -o APT::Get::AllowUnauthenticated=false --download-only --no-install-recommends --no-remove -y install ca-certificates dpkg-dev g++ gcc git gnupg gpgv libapt-pkg-dev libarchive-dev libssl-dev libxft2 libfontconfig1 libfreetype6 libx11-6 libxrender1 libxext6 procps systemd python3
cd /dest
find . -maxdepth 1 -type f -name '*.deb' -print0 | sort -z | xargs -0 -r sha256sum > SHA256SUMS


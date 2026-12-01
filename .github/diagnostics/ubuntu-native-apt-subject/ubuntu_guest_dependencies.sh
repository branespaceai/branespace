#!/bin/bash
set -euo pipefail
export LC_ALL=C DEBIAN_FRONTEND=noninteractive
. /etc/os-release
test "$ID/$VERSION_ID" = "$1" && test "$(dpkg --print-architecture)" = "$2"
test -r /inputs/live.status && test -w /dest && test ! -f /dest/SHA256SUMS
apt-get -qq update
mkdir -p /dest/partial
apt-get -o Dir::State::status=/inputs/live.status -o Dir::Cache::archives=/dest \
    -o Debug::NoLocking=true -o APT::Get::AllowUnauthenticated=false \
    --download-only --no-install-recommends --no-remove -y install git apt-utils dpkg dpkg-dev gnupg gpgv binutils xterm
cd /dest
find . -maxdepth 1 -type f -name '*.deb' -print0 | sort -z | xargs -0 -r sha256sum > SHA256SUMS
test -s SHA256SUMS
sha256sum --strict -c SHA256SUMS >/dev/null
printf 'UBUNTU_NATIVE_RELEASE_TOOLS %s %s packages=%s index=%s\n' "$ID/$VERSION_ID" "$2" "$(wc -l < SHA256SUMS)" "$(sha256sum SHA256SUMS | cut -d' ' -f1)"

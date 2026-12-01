#!/bin/bash
set -euo pipefail
export LC_ALL=C DEBIAN_FRONTEND=noninteractive
. /etc/os-release
test "$ID/$VERSION_ID" = "$1" && test "$(dpkg --print-architecture)" = "$2"
test -r /inputs/live.status && test -w /dest && test ! -f /dest/SHA256SUMS
if test "$ID/$VERSION_ID" = ubuntu/26.04 && test "$2" = amd64; then
# Keep Ubuntu's original Signed-By field and normal apt verification in force.
test -r /public-issuer-roots.crt
sources=/etc/apt/sources.list.d/ubuntu.sources
grep -Eq '^URIs: http://archive.ubuntu.com/ubuntu/?$' "$sources"
grep -Eq '^URIs: http://security.ubuntu.com/ubuntu/?$' "$sources"
sed -Ei 's@^URIs: http://(archive|security)\.ubuntu\.com/ubuntu/?$@URIs: https://azure.archive.ubuntu.com/ubuntu/@' "$sources"
if grep -E '^URIs:' "$sources" | grep -qv '^URIs: https://azure.archive.ubuntu.com/ubuntu/$'; then exit 2; fi
apt-get -q -o Acquire::https::CaInfo=/public-issuer-roots.crt -o APT::Update::Error-Mode=any -o Acquire::https::Timeout=15 -o Acquire::Retries=1 update
else
  apt-get -qq update
fi
mkdir -p /dest/partial
apt-get -o Acquire::https::CaInfo=/public-issuer-roots.crt -o Dir::State::status=/inputs/live.status -o Dir::Cache::archives=/dest \
    -o Debug::NoLocking=true -o APT::Get::AllowUnauthenticated=false \
    --download-only --no-install-recommends --no-remove -y install git apt-utils dpkg dpkg-dev gnupg gpgv binutils xterm
cd /dest
find . -maxdepth 1 -type f -name '*.deb' -print0 | sort -z | xargs -0 -r sha256sum > SHA256SUMS
test -s SHA256SUMS
sha256sum --strict -c SHA256SUMS >/dev/null
printf 'UBUNTU_NATIVE_RELEASE_TOOLS %s %s packages=%s index=%s\n' "$ID/$VERSION_ID" "$2" "$(wc -l < SHA256SUMS)" "$(sha256sum SHA256SUMS | cut -d' ' -f1)"

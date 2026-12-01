#!/bin/bash
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
. /etc/os-release
test "$ID/$VERSION_ID" = ubuntu/26.04 && test "$(dpkg --print-architecture)" = amd64
# Keep Ubuntu's original Signed-By field and normal apt verification in force.
test -r /public-issuer-roots.crt
sources=/etc/apt/sources.list.d/ubuntu.sources
grep -Eq '^URIs: http://archive.ubuntu.com/ubuntu/?$' "$sources"
grep -Eq '^URIs: http://security.ubuntu.com/ubuntu/?$' "$sources"
sed -Ei 's@^URIs: http://(archive|security)\.ubuntu\.com/ubuntu/?$@URIs: https://azure.archive.ubuntu.com/ubuntu/@' "$sources"
if grep -E '^URIs:' "$sources" | grep -qv '^URIs: https://azure.archive.ubuntu.com/ubuntu/$'; then exit 2; fi
apt-get -q -o Acquire::https::CaInfo=/public-issuer-roots.crt -o APT::Update::Error-Mode=any -o Acquire::https::Timeout=15 -o Acquire::Retries=1 update
if test "${1:-}" = --verify-archive; then
  cd /tmp
  apt-get -q -o Acquire::https::CaInfo=/public-issuer-roots.crt download hello
  test "$(find . -maxdepth 1 -name 'hello_*_amd64.deb' | wc -l)" = 1
  echo UBUNTU_RESOLUTE_TLS_ARCHIVE_VERIFIED
  exit 0
fi
mkdir -p /dest/partial
apt-get -o Acquire::https::CaInfo=/public-issuer-roots.crt -o Dir::State::status=/inputs/live.status -o Dir::Cache::archives=/dest -o Debug::NoLocking=true -o APT::Get::AllowUnauthenticated=false --download-only --no-install-recommends --no-remove -y install ca-certificates dpkg-dev g++ gcc git gnupg gpgv libapt-pkg-dev libarchive-dev libssl-dev libxft2 libfontconfig1 libfreetype6 libx11-6 libxrender1 libxext6 procps systemd python3
cd /dest
find . -maxdepth 1 -type f -name '*.deb' -print0 | sort -z | xargs -0 -r sha256sum > SHA256SUMS


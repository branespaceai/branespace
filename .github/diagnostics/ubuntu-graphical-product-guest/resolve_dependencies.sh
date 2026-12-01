#!/bin/bash
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
. /etc/os-release
expected="$1"
test "$ID/$VERSION_ID" = "$expected"
test "$(dpkg --print-architecture)" = "$2"
apt-get -qq update
mkdir -p /dest/partial
chmod 0755 /dest /dest/partial
extra=()
if (( $# == 3 )); then extra+=("$3"); fi
apt-get -o Dir::State::status=/inputs/live.status -o Debug::NoLocking=true -o Dir::Cache::archives=/dest -o APT::Get::AllowUnauthenticated=false --download-only --no-remove --no-install-recommends -y install "${extra[@]}" xdotool wmctrl x11-utils tesseract-ocr tesseract-ocr-eng python3-gi python3-tk gir1.2-gtk-3.0
cd /dest
find . -maxdepth 1 -type f -name '*.deb' ! -name 'branespace_*' -print0 | sort -z | xargs -0 -r sha256sum > SHA256SUMS
printf 'Authenticated %s Ubuntu desktop dependencies for %s/%s\n' "$(wc -l <SHA256SUMS)" "$expected" "$2"

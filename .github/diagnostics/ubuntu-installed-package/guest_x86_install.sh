#!/bin/sh
# Whole isolated Ubuntu Desktop x86 fixture. First argument is the read-only mounted transfer tree.
set -eu
[ "$(id -u)" = 0 ] && [ "$(uname -m)" = x86_64 ] && [ "$(dpkg --print-architecture)" = amd64 ]
. /etc/os-release; [ "$ID/$VERSION_ID" = ubuntu/24.04 ]
[ ! -e /opt/branespace ] && [ ! -e /opt/.branespace.branespace-consumers ]
repo=$(mktemp -d /var/tmp/brane-apt-fixture.XXXXXX)
cp -R "$1/staging" "$repo/staging"
chmod -R a+rX "$repo"
deb=$(find "$repo/staging/apt/x86_64/pool" -name '*.deb' -type f); [ -f "$deb" ]
[ "$(dpkg-deb -f "$deb" X-Branespace-APT-Distribution)" = "$ID/$VERSION_ID" ]
[ "$(dpkg-deb -f "$deb" Architecture)" = amd64 ]
version=$(dpkg-deb -f "$deb" Version)
printf 'deb [arch=amd64 signed-by=%s/staging/application-key.asc] file:%s/staging/apt/x86_64 staging main\n' "$repo" "$repo" >"$repo/isolated.list"
opts="-o Dir::Etc::sourcelist=$repo/isolated.list -o Dir::Etc::sourceparts=- -o APT::Update::Error-Mode=any -o APT::Get::AllowUnauthenticated=false"
apt-get $opts update
apt-cache $opts policy branespace
apt-get $opts --simulate --no-remove install "branespace=$version"
DEBIAN_FRONTEND=noninteractive apt-get $opts -y --no-remove install "branespace=$version"
dpkg-query -W -f='${Package} ${Version} ${Architecture} ${db:Status-Status}\n' branespace
[ "$(dpkg-query -W -f='${db:Status-Status}' branespace)" = installed ]
[ "$(stat -c '%u:%g:%a' /opt/.branespace.branespace-consumers)" = 0:0:1777 ]
[ -z "$(ls -A /opt/.branespace.branespace-consumers)" ]
ordinary=$2
[ "$(id -u "$ordinary")" -gt 0 ]
runuser -u "$ordinary" -- /usr/bin/branespace --version
echo 'Real native install and ordinary CLI startup passed. Continue ordinary fresh-home first-run and loopback checks using /usr/bin/branespace.'


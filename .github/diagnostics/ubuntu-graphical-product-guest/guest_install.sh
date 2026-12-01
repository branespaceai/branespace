#!/bin/sh
# Run only inside the opted-in, originally blank optical Ubuntu guest.
set -eu
[ "$(id -u)" = 0 ]
selected=/mnt/braneq/selected-feed.json
selection() { /usr/bin/python3 -I -S -B -c 'import json,sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])' "$selected" "$1"; }
cpu=$(selection architecture)
family=$(selection distribution)
case "$cpu/$(uname -m)/$(dpkg --print-architecture)" in
    arm64/aarch64/arm64) deb_cpu=arm64 ;;
    x86_64/x86_64/amd64) deb_cpu=amd64 ;;
    *) exit 2 ;;
esac
case "$family" in ubuntu/24.04|ubuntu/26.04) ;; *) exit 2 ;; esac
. /etc/os-release; [ "$ID/$VERSION_ID" = "$family" ]
[ ! -e /opt/branespace ] && [ ! -e /opt/.branespace.branespace-consumers ]
repo=$(mktemp -d /var/tmp/brane-apt-fixture.XXXXXX)
cp -R "$1/public/production" "$repo/production"
chmod -R a+rX "$repo"
feed="$repo/production/apt/$family/$cpu"
debsha=$(selection debSha256)
fingerprint=$(selection testFingerprint)
deb="$feed/pool/$debsha.deb"
test -f "$deb" && printf '%s  %s\n' "$debsha" "$deb" | sha256sum -c -
[ "$(dpkg-deb -f "$deb" X-Branespace-APT-Distribution)" = "$ID/$VERSION_ID" ]
[ "$(dpkg-deb -f "$deb" Architecture)" = "$deb_cpu" ]
version=$(dpkg-deb -f "$deb" Version)
[ "$version" = "0.1.0-1" ]
key="$repo/production/application-key.asc"
gpg_home=$(mktemp -d)
gpg --no-options --batch --homedir "$gpg_home" --output "$gpg_home/rd-only.gpg" --dearmor "$key"
gpgv --homedir "$gpg_home" --keyring "$gpg_home/rd-only.gpg" --status-fd=1 --output "$gpg_home/release" "$feed/dists/production/InRelease" > "$gpg_home/status"
grep -F "[GNUPG:] VALIDSIG $fingerprint " "$gpg_home/status" >/dev/null
cmp "$gpg_home/release" "$feed/dists/production/Release"
printf 'deb [arch=%s signed-by=%s] file:%s production main\n' "$deb_cpu" "$key" "$feed" >"$repo/isolated.list"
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

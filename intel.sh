#!/usr/bin/env bash
set -euo pipefail
umask 022
work="$RUNNER_TEMP/resolve-public-inputs"
src="$RUNNER_TEMP/resolve-public-source"
mkdir -m 755 "$src"; mkdir -m 700 "$work"
grep -m1 '^vendor_id' /proc/cpuinfo
grep -m1 '^model name' /proc/cpuinfo
grep -Eq '^vendor_id[[:space:]]*: (GenuineIntel|AuthenticAMD)$' /proc/cpuinfo
[[ $(uname -m) == x86_64 ]]
baseline=b750232f96215b4871e9038984eb3c1fc6c321b75adf2041d7ca84e929df4668
curl --proto '=https' -fSs --retry 2 -o "$work/previous.deb" "https://branespace.ai/downloads/linux/production/apt/ubuntu/26.04/x86_64/pool/$baseline.deb"
printf '%s  %s\n' "$baseline" "$work/previous.deb" | sha256sum --strict -c -
fetch() {
  git init -q "$src/$1"
  git -C "$src/$1" fetch --quiet --depth=1 "https://github.com/branespaceai/$2.git" "$3"
  git -C "$src/$1" -c advice.detachedHead=false checkout -q --detach FETCH_HEAD
  [[ $(git -C "$src/$1" rev-parse HEAD) == "$3" ]]
}
fetch core branespace 7090bd59cf6956125ba3679070330ab82a862c18
fetch launcher branespace e9fd62afa8fab2d7fc730ae91cfe3040a1599b8b
fetch plugins branespace_plugins 0d7980e06053c835890f0068db23f0c8851a55e9
mkdir "$work/expanded"
dpkg-deb -x "$work/previous.deb" "$work/expanded"
printf '%s  %s\n' 26ebd6c50d338d98faf07c2a30a76af95d15a0a17354de53c43e604573b57196 "$work/expanded/opt/branespace/release/core.whl" | sha256sum --strict -c -
mkdir "$RUNNER_TEMP/empty-context"
docker build --platform linux/amd64 -t brane-rd-alma -f Alma.Dockerfile "$RUNNER_TEMP/empty-context" > "$RUNNER_TEMP/alma-build.log" 2>&1 & alma=$!
docker build --platform linux/amd64 -t brane-rd-resolute -f Resolute.Dockerfile "$RUNNER_TEMP/empty-context" > "$RUNNER_TEMP/resolute-build.log" 2>&1 & resolute=$!
for name in alma resolute; do if ! wait "${!name}"; then tail -20 "$RUNNER_TEMP/$name-build.log"; exit 1; fi; done
uid=$(id -u); gid=$(id -g)
run=(docker run --rm --network none --platform linux/amd64 --user "$uid:$gid" -v "$work:/work" -v "$src:/source:ro" -v "$PWD/build.py:/probe.py:ro" -w /work)
"${run[@]}" brane-rd-alma /work/expanded/opt/branespace/runtime/bin/python3.14 -I -B /probe.py launcher
"${run[@]}" brane-rd-resolute /work/expanded/opt/branespace/runtime/bin/python3.14 -I -B /probe.py reopen
"${run[@]}" brane-rd-resolute /work/expanded/opt/branespace/runtime/bin/python3.14 -I -B /probe.py package
( cd "$work/export"; tar -cf "$RUNNER_TEMP/resolute-return.tar" branespace_0.1.0-2_amd64.deb preparation.json distribution.json compatibility-lock.json shell-compatibility.json intel-build.json )
openssl cms -encrypt -binary -aes-256-gcm -outform DER -in "$RUNNER_TEMP/resolute-return.tar" -out "$RUNNER_TEMP/resolute-issuer.enc" recipient.crt
sha256sum "$RUNNER_TEMP/resolute-issuer.enc"

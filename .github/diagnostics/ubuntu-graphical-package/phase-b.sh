#!/bin/bash
set -euo pipefail
if test "$#" != 8; then echo 'usage: phase-b.sh diagnostic-inputs checkout-at-1ddc core-wheel native-tar native-sha256 shell-release-dir compatibility-sha fresh-output' >&2; exit 2; fi
cfg=$(realpath "$1"); base=$(realpath "$2"); wheel=$(realpath "$3"); native=$(realpath "$4"); digest="$5"; release=$(realpath "$6"); compatibility="$7"; out=$(realpath -m "$8")
test "$(id -u)" != 0
test "$(uname -m)" = x86_64
test ! -e "$out"
test "$(git -C "$base" rev-parse HEAD)" = 1ddc06b564d0084e125ce5fd79ed05c829bce2fc
printf '%s  %s\n' ff81dc0a38313dae6058703375b2b12f1eba237f3d60fc4f1f2eeadff02409dc "$cfg/core-bounds.bundle" | sha256sum -c -
printf '%s  %s\n' "$digest" "$native" "$compatibility" "$release/shell-compatibility.json" | sha256sum -c -
umask 022
mkdir -m 700 "$out"
git clone --no-local --quiet --no-checkout "$base" "$out/core"
git -C "$out/core" fetch --quiet "$cfg/core-bounds.bundle" refs/heads/codex/ubuntu-desktop-paired-reopen-input
git -C "$out/core" checkout --quiet --detach fee92b7a870c68870858ac190409b8cf9936a2e7
umask 077
set +e
python -I -S -B "$cfg/phase-b.py" --core "$out/core" --native-payload "$native" --native-sha "$digest" --release "$release" --compatibility-sha "$compatibility" --core-wheel "$wheel" --out "$out/rd" > "$out/packaging.log" 2>&1
status=$?
set -e
tail -30 "$out/packaging.log"
if test "$status" != 0; then
   for name in "$out/rd/repository/release-admission.log" "$out/rd/package/deb-build.log" "$out/rd/package/deb-extract.log" "$out/rd/package/progress.json" "$out/rd/repository/progress.json"; do
      if test -f "$name"; then tail -12 "$name"; fi
   done
   exit "$status"
fi
tar -C "$out/rd" -czf "$out/ubuntu-noble-graphical-feed.tgz" transfer
(cd "$out" && sha256sum ubuntu-noble-graphical-feed.tgz > ubuntu-noble-graphical-feed.sha256)
cat "$out/ubuntu-noble-graphical-feed.sha256"

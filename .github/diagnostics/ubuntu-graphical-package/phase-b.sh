#!/bin/bash
set -euo pipefail
if test "$#" != 8; then echo 'usage: phase-b.sh diagnostic-inputs checkout-at-1ddc core-wheel native-tar native-sha256 shell-release-dir compatibility-sha fresh-output' >&2; exit 2; fi
cfg=$(realpath "$1"); base=$(realpath "$2"); wheel=$(realpath "$3"); native=$(realpath "$4"); digest="$5"; release=$(realpath "$6"); compatibility="$7"; out=$(realpath -m "$8")
test "$(id -u)" != 0
test "$(uname -m)" = x86_64
test ! -e "$out"
test "$(git -C "$base" rev-parse HEAD)" = 1ddc06b564d0084e125ce5fd79ed05c829bce2fc
printf '%s  %s\n' 77186812ae633c3e3fb5979377d4bc8b373c92df785186a9c8e05331a249fa0c "$cfg/core-bounds.bundle" | sha256sum -c -
printf '%s  %s\n' "$digest" "$native" "$compatibility" "$release/shell-compatibility.json" | sha256sum -c -
umask 022
mkdir -m 700 "$out"
git clone --no-local --quiet --no-checkout "$base" "$out/core"
git -C "$out/core" fetch --quiet "$cfg/core-bounds.bundle" refs/heads/codex/ubuntu-lts-apt-compatibility
git -C "$out/core" checkout --quiet --detach c718edce8c8967681dd67a98bfe4236189185079
umask 077
set +e
python -I -S -B "$cfg/phase-b.py" --core "$out/core" --native-payload "$native" --native-sha "$digest" --release "$release" --compatibility-sha "$compatibility" --core-wheel "$wheel" --out "$out/rd" > "$out/packaging.log" 2>&1
status=$?
set -e
tail -30 "$out/packaging.log"
if test "$status" != 0; then
   if test -d "$out/rd/package/payload/DEBIAN"; then stat -c 'CHECKED_DEBIAN_CONTROL_MODE=%a uid=%u' "$out/rd/package/payload/DEBIAN"; fi
   for name in "$out/rd/package/deb-build.log" "$out/rd/repository/release-admission.log" "$out/rd/package/progress.json" "$out/rd/repository/progress.json"; do
      if test -f "$name"; then tail -12 "$name"; fi
   done
   exit "$status"
fi
tar -C "$out/rd" -czf "$out/ubuntu-noble-graphical-feed.tgz" transfer
(cd "$out" && sha256sum ubuntu-noble-graphical-feed.tgz > ubuntu-noble-graphical-feed.sha256)
cat "$out/ubuntu-noble-graphical-feed.sha256"

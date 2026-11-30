#!/bin/bash
# The ambient harness owns the guest. The full command lifecycle runs only as its ordinary owner.
set -euo pipefail
umask 077
test "$(id -u)" -ne 0
packet=$(cd -- "$(dirname -- "$0")" && pwd -P)
ambient=$(realpath -e "$1")
work=$(mktemp -d /tmp/brane-computer-XXXXXXXX)
export HOME="$work/home" XDG_CONFIG_HOME="$work/config" XDG_CACHE_HOME="$work/cache" TMPDIR="$work/tmp" OPENBLAS_NUM_THREADS=1 LANG=C.UTF-8 LC_ALL=C.UTF-8
mkdir -m 700 "$HOME" "$XDG_CONFIG_HOME" "$XDG_CACHE_HOME" "$TMPDIR"
(cd "$packet" && sha256sum --strict -c checks.sha256 >/dev/null)
cd "$work"
binary="$ambient/runtime/bin/python3.14"
declare -a runtime_selection=()
occupied=$(uname -m)
case "$occupied" in
 aarch64) expected=0e473f6ddc7f9a99b4197c8c051452f6c483f96f18e847e674378048b580c42d;;
 x86_64) expected=1fd534136499c05c3031d9453d279b257e225072341c68a1d0c4b30b96dc5d17;;
 *) exit 2;;
esac
if test "${2:-}" = --historical-september; then
 test "$occupied" = aarch64
 test "$(uname -r)" = '7.0.14-linuxkit'
 test "$(uname -v)" = '#1 SMP PREEMPT Sun Sep 20 16:14:09 UTC 2026'
 expected=8f054f13aeac907126ad34d8f0068e9b952686399f19d7d62e634bf6b28ada9d
 runtime_selection=(--historical-september)
fi
printf '%s  %s\n' "$expected" "$binary" | sha256sum --strict -c -
"$binary" -I -B -m venv venv
venv/bin/python -I -B -m pip --isolated --disable-pip-version-check --no-cache-dir install --no-compile --no-index --no-deps "$packet"/wheels/*.whl >/dev/null
venv/bin/python -I -B -m pip --isolated --disable-pip-version-check check
mkdir -m 700 sources core
tar --no-same-owner -xf "$packet/candidate.tgz" -C sources
tar --no-same-owner -xf "$packet/stewards.tgz" -C core
p="$work/sources/agentic_computer_resource_local"
cat "$packet/cell.json"
if test -f "$packet/previous-candidate.tgz"; then
  mkdir -m 700 previous
  tar --no-same-owner -xf "$packet/previous-candidate.tgz" -C previous
  venv/bin/python -I -B "$packet/examine.py" "$work/previous/agentic_computer_resource_local" observe | sed 's/^LINUX_REGISTER=/PREVIOUS_ADMISSION=/'
fi
venv/bin/python -I -B "$packet/examine.py" "$p" admit "${runtime_selection[@]}"
venv/bin/python -I -B "$packet/owner.py" "$p" "$packet/tests.json"
venv/bin/python -I -B "$packet/lifecycle.py" "$p/plugins" "$work/core/plugins"

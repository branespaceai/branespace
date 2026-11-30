#!/bin/bash
set -euo pipefail
test "$(id -u)" = 1000
bash /mnt/braneq/verify-guest.sh
work="$(mktemp -d)"
cd "$work"
tar xzf /mnt/braneq/runtime.tgz --no-same-owner
tar xf /mnt/braneq/diagnostic.tar --no-same-owner
runtime/bin/python3.14 -I -B reviewed_inputs.py --inputs "$work/inputs"
runtime/bin/python3.14 -I -B -m venv "$work/registry-env"
py="$work/registry-env/bin/python"
"$py" -I -B -m pip --isolated --disable-pip-version-check install -q --no-index --find-links=deps --require-hashes -r registry-deps.txt
"$py" -I -B -m pip --isolated --disable-pip-version-check install -q --no-deps --no-index ./inputs/branespace-0.1.0-py3-none-any.whl
"$py" -I -B host_probe.py acquire --platform linux-x86_64 --label centos-x86 --inputs "$work/inputs" --state "$work/cold"
printf 'BRANE_REGISTRY_RESULT '
gzip -nc cold/result.json | base64 -w0
printf '\n'

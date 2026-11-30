#!/bin/bash
set -euo pipefail
umask 022
test "$(uname -m)" = x86_64
test "$(id -u)" != 0
test -x /usr/bin/patchelf
cd /work
test ! -e core
export HOME=/work/home
export GIT_CONFIG_NOSYSTEM=1
mkdir -m 700 "$HOME"
git clone --quiet --no-local --no-checkout /src-base core
git -C core fetch --quiet /in/core-bounds.bundle refs/heads/codex/ubuntu-desktop-paired-reopen-input
git -C core checkout --quiet --detach fee92b7a870c68870858ac190409b8cf9936a2e7
test "$(git -C core rev-parse 'HEAD^{tree}')" = 8e098332f6e534cf36f9e2cf08e931c1e7961609
git init --quiet plugins
git -C plugins index-pack --stdin < /in/plugins-source.pack
printf '%s\n' c73677b736b98bcb35c188d082a51eeaca6b25bc > plugins/.git/shallow
git -C plugins checkout --quiet --detach c73677b736b98bcb35c188d082a51eeaca6b25bc
test "$(git -C plugins rev-parse 'HEAD^{tree}')" = cad12920e1406aad83e4c553c3c6eb747ed0042c
test -z "$(git -C plugins status --porcelain)"
umask 077
mkdir -m 700 bootstrap
tar --use-compress-program=unzstd -xf public/python-full.tar.zst -C bootstrap --strip-components=2 python/install
bootstrap/bin/python3.14 -I -B -m venv --without-pip tool-python
pipwheel=/work/public/wheels/pip-26.1.1-py3-none-any.whl
tool-python/bin/python -I -B -c 'import os,runpy,sys;os.environ["PIP_CONFIG_FILE"]=os.devnull;sys.path.insert(0,sys.argv.pop(1));sys.argv[0]="pip";runpy.run_module("pip",run_name="__main__",alter_sys=True)' "$pipwheel" install --disable-pip-version-check --no-index --no-deps --no-compile /work/public/wheels/*.whl > tool-dependencies.log
tool-python/bin/python -I -B /in/build_runtime.py

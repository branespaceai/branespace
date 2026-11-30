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
git -C core fetch --quiet /in/core-bounds.bundle refs/heads/codex/ubuntu-desktop-browser-registry
git -C core checkout --quiet --detach cf9abb874fb288fc67392c3faecb8ce76a40463b
test "$(git -C core rev-parse 'HEAD^{tree}')" = 9f386301e92885b7808f461184952029df978359
git init --quiet plugins
git -C plugins index-pack --stdin < /in/plugins-source.pack
printf '%s\n' 7447c721106e23ad435c2ff8e8e9dd8314a2b21b > plugins/.git/shallow
git -C plugins checkout --quiet --detach 7447c721106e23ad435c2ff8e8e9dd8314a2b21b
test "$(git -C plugins rev-parse 'HEAD^{tree}')" = 462a7393b52296ee2c45cf7cb19897dd5734753d
test -z "$(git -C plugins status --porcelain)"
umask 077
mkdir -m 700 bootstrap
tar --use-compress-program=unzstd -xf public/python-full.tar.zst -C bootstrap --strip-components=2 python/install
bootstrap/bin/python3.14 -I -B -m venv --without-pip tool-python
pipwheel=/work/public/wheels/pip-26.1.1-py3-none-any.whl
tool-python/bin/python -I -B -c 'import os,runpy,sys;os.environ["PIP_CONFIG_FILE"]=os.devnull;sys.path.insert(0,sys.argv.pop(1));sys.argv[0]="pip";runpy.run_module("pip",run_name="__main__",alter_sys=True)' "$pipwheel" install --disable-pip-version-check --no-index --no-deps --no-compile /work/public/wheels/*.whl > tool-dependencies.log
tool-python/bin/python -I -B /in/build_runtime.py

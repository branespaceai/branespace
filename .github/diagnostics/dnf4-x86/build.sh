#!/bin/bash
set -euo pipefail
test "$(uname -m)" = x86_64
test "$(id -u)" -ne 0
test -x /bin/ps
umask 077
mkdir -m700 /tmp/build /tmp/build/out /tmp/build/libs
tar -xzf /inputs/runtime.tgz -C /tmp/build
py=/tmp/build/runtime/bin/python3.14
"$py" -I -B -m pip --isolated --disable-pip-version-check --no-cache-dir install --no-compile --no-deps --no-index --target=/tmp/build/libs /inputs/wheels/*.whl >/dev/null
"$py" -I -S -B -c 'import runpy,sys;sys.path[:0]=["/inputs/source","/tmp/build/libs"];sys.argv=["/diag/make-pairs.py","/tmp/build/pair"];runpy.run_path(sys.argv[0],run_name="__main__")'
bash /diag/sign-fixtures.sh /tmp/build/pair
cp -r /tmp/build/pair/signed/. /transfer/
cd /transfer
rpm2cpio r2/branespace-0.1.0-2.x86_64.rpm | cpio --quiet -i --to-stdout ./opt/branespace/release/shell-compatibility.json >r2-compatibility.json
test -s r2-compatibility.json
for what in branespace branespace-dnf4-transaction; do
  path=./opt/branespace/bin/branespace
  if [[ "$what" = branespace-dnf4-transaction ]]; then path=./usr/libexec/branespace-dnf4-transaction.so; fi
  rpm2cpio "r2/$what-0.1.0-2.x86_64.rpm" | cpio --quiet -i --to-stdout "$path" > "/tmp/build/$what.elf"
  readelf -h "/tmp/build/$what.elf" >"/tmp/build/$what.header"
  grep -F 'Advanced Micro Devices X86-64' "/tmp/build/$what.header"
  sha256sum "/tmp/build/$what.elf"
done
echo BRANE_NATIVE_X86_64_ELF_PAIR_VERIFIED

#!/bin/bash
set -euo pipefail
umask 077
cd /q/worker
test "$(id -u)" -ne 0
test "$(uname -m)" = x86_64 && test "$(uname -r)" = 7.0.0-30-generic
. /etc/os-release; test "$ID/$VERSION_ID" = ubuntu/26.04
echo "NATIVE_BUILD_PRINCIPAL $(id -u) $(getconf GNU_LIBC_VERSION) $(dpkg-query -W -f='${Version}' dpkg)"
python3 -I -S -B /mnt/braneq/read_inputs.py /mnt/braneq/input.tar /q/worker/input
CORE=f430cc1386c125ae5238e155a05450961831a7ba
git -c init.defaultBranch=main init -q repo
git -C repo index-pack --stdin </mnt/braneq/source.pack >/dev/null
git -C repo rev-parse --verify "$CORE^{commit}" >/dev/null
printf '%s\n' "$CORE" >repo/.git/shallow
git -C repo checkout -q --detach "$CORE"
test "$(git -C repo rev-parse HEAD)" = "$CORE"
test "$(git -C repo rev-parse 'HEAD^{tree}')" = "$(cat /mnt/braneq/source-tree.txt)"
test -z "$(git -C repo status --porcelain --ignored)"
echo "NATIVE_SOURCE_VERIFIED $CORE $(cat /mnt/braneq/source-tree.txt)"
python3 -I -S -B input/run_native_ubuntu.py --inputs /q/worker/input --selection-sha256 07c1011259fbac990b3bdc4ea3d8751ca9b3bea88fc446eac4b8e88a62ad7d89 --core /q/worker/repo --workspace /q/worker/build --stage all


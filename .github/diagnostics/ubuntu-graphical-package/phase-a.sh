#!/bin/bash
set -euo pipefail
if test "$#" != 4; then echo 'usage: phase-a.sh diagnostic-inputs exact-core-base core-wheel fresh-output' >&2;exit 2;fi
cfg=$(realpath "$1"); base=$(realpath "$2"); wheel=$(realpath "$3"); out=$(realpath -m "$4")
test "$(uname -m)" = x86_64
test "$(id -u)" != 0
test "$(git -C "$base" rev-parse HEAD)" = 1ddc06b564d0084e125ce5fd79ed05c829bce2fc
test ! -e "$out"
umask 077
mkdir -m 700 "$out" "$out/context" "$out/work"
install -m 600 "$cfg/Alma8.Dockerfile" "$out/context/Dockerfile"
(cd "$cfg" && sha256sum --strict -c inputs.sha256)
if test -n "${RD_VERIFIED_SOURCE_DIRECTORY:-}"; then extra=(--reuse-sources "$RD_VERIFIED_SOURCE_DIRECTORY");else extra=();fi
python -I -S -B "$cfg/source_inputs.py" "$out/work/public" --core-wheel "$wheel" "${extra[@]}"
docker build --pull --platform linux/amd64 --iidfile "$out/builder-id" "$out/context"
image=$(cat "$out/builder-id")
set +e
docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges --read-only \
  --tmpfs /tmp:rw,mode=1777,size=192m --pids-limit 512 --cpus 2 --memory 4g --user "$(id -u):$(id -g)" \
  --mount type=bind,src="$cfg",dst=/in,readonly --mount type=bind,src="$base",dst=/src-base,readonly \
  --mount type=bind,src="$out/work",dst=/work --workdir /work "$image" /bin/bash /in/phase-a-container.sh > "$out/native-build.log" 2>&1
status=$?
set -e
tail -36 "$out/native-build.log"
if test "$status" != 0; then
  for f in "$out/work/work-python/failure.json" "$out/work/work-desktop/failure.json" "$out/work/work-desktop/progress.json" "$out/work/work-desktop/tk-xft/"*/progress.json; do
    if test -f "$f"; then cat "$f";fi
  done
  exit "$status"
fi
artifact="$out/desktop-inputs"
mkdir -m 700 "$artifact"
cp "$out/work/result/"{native-result.json,pylock.linux-x86_64.toml,odbc-recipe.json} "$artifact/"
cp "$out/work/result/prepared/runtime/desktop-runtime.json" "$artifact/"
cp "$out/work/result/prepared/starter/starter-plugins.json" "$artifact/"
tar -C "$out/work/result" -czf "$out/native-payload.tgz" prepared
(cd "$out" && sha256sum native-payload.tgz > native-payload.sha256)
cat "$out/desktop-inputs/native-result.json" "$out/native-payload.sha256"

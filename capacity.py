"""Measure and release only stock tools on the explicitly disposable private Actions runner."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ISO_BYTES = 8_225_329_152
GIB = 2 ** 30
BRANCH = "refs/heads/codex/rd-windows11-client-x64-install-20261130"
if not (
    os.environ.get("GITHUB_ACTIONS") == "true"
    and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
    and os.environ.get("GITHUB_REPOSITORY") == "branespaceai/branespace"
    and os.environ.get("GITHUB_REF") == BRANCH
    and os.getuid() != 0
):
    raise SystemExit("This diagnostic runs only on the private branch's GitHub-hosted runner.")


def emit(tag, **fields):
    print(tag, json.dumps(fields, sort_keys=True), flush=True)


def disk():
    return shutil.disk_usage(os.environ["RUNNER_TEMP"]).free


sdk_dirs = [
    "/usr/local/lib/android", "/usr/local/.ghcup", "/usr/local/share/ghcup", "/opt/ghc",
    "/home/runner/.ghcup", "/usr/share/dotnet", "/opt/microsoft/powershell",
    "/usr/local/share/powershell", "/usr/local/share/boost", "/usr/local/share/chromium",
    "/usr/local/share/vcpkg", "/opt/az", "/usr/share/swift", "/usr/local/swift",
    "/opt/hostedtoolcache/CodeQL", "/opt/hostedtoolcache/Python", "/opt/hostedtoolcache/PyPy",
    "/opt/hostedtoolcache/go", "/opt/hostedtoolcache/node", "/opt/hostedtoolcache/Ruby",
    "/opt/hostedtoolcache/Java_Temurin-Hotspot_jdk", "/opt/hostedtoolcache/Java_Zulu_jdk",
    "/opt/hostedtoolcache/Java_Microsoft_jdk",
]
initial = disk()
emit("INITIAL_DISK", free=initial, total=shutil.disk_usage("/").total, mntFree=shutil.disk_usage("/mnt").free,
     sharedMount=os.stat("/").st_dev == os.stat("/mnt").st_dev, cpu=os.cpu_count())
workspace = Path(os.environ["GITHUB_WORKSPACE"]).resolve()
for name in sdk_dirs:
    path = Path(name)
    if not path.is_dir() or path.is_symlink() or path.resolve() != path:
        continue
    if path == workspace or workspace.is_relative_to(path) or path.is_relative_to(workspace):
        raise ValueError("Unexpected SDK path overlaps checkout.")
    before = disk()
    size = int(subprocess.check_output(["sudo", "-n", "du", "-sx", "-B1", "--", name]).split()[0])
    subprocess.run(["sudo", "-n", "rm", "-rf", "--one-file-system", "--", name], check=True)
    emit("STOCK_SDK", path=name, measured=size, reclaimed=disk() - before)

# The stock Docker service belongs to this single fresh job. Leave its configuration and volumes alone.
if shutil.which("docker"):
    count = subprocess.run(["docker", "ps", "-aq"], capture_output=True, text=True)
    if count.returncode == 0 and not count.stdout.strip():
        before = disk()
        subprocess.run(["docker", "image", "prune", "--all", "--force"], stdout=subprocess.DEVNULL, check=True)
        emit("STOCK_UNUSED_IMAGES", reclaimed=disk() - before)

after = disk()
reserve = ISO_BYTES + 6 * GIB
test_size = min(48 * GIB, max(0, after - reserve) // GIB * GIB)
if test_size:
    with tempfile.TemporaryFile(dir=os.environ["RUNNER_TEMP"]) as temporary:
        os.posix_fallocate(temporary.fileno(), 0, test_size)
        reserved = os.fstat(temporary.fileno()).st_blocks * 512
        if reserved < test_size:
            raise ValueError("The requested storage was sparse.")
    emit("PHYSICAL_RESERVATION", allocated=test_size, blocks=reserved, released=True)
emit("FINAL_DISK", available=after, reclaimed=after-initial, afterIso=after-ISO_BYTES,
     assumedIsoBytes=ISO_BYTES, margin=6*GIB, physicalGuestBytesMeasured=test_size)

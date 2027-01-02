"""Materialize only the selected Windows native inputs from the published commit."""
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile

CORE = "04351bbf0d08592c468b5e2fa28ff902cecda405"
WIN = "tools/web_shell/windows/"
SOURCES = ("custody", "installation", "launchers", "removal", "preparation/installer.ps1")
PATCH = "968dea5407cac08215749b3a6564b983cd39fda58f9a351254b856a1dcbc7922"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def require(ok, label):
    if not ok:
        raise ValueError(label)


def inventory(root):
    return {p.relative_to(root).as_posix(): sha(p.read_bytes())
            for p in sorted(root.rglob("*")) if p.is_file()}


def stage(repo, target, arch):
    require(arch in ("x86_64", "arm64"), "unsupported architecture")
    def git(*args):
        return subprocess.check_output(["git", "-C", str(repo), *args])
    require(git("rev-parse", "HEAD").decode().strip() == CORE, "unexpected checkout")
    raw = git("-c", "core.autocrlf=false", "archive", "--format=tar", CORE, "--", *(WIN + f for f in SOURCES))
    target.mkdir(mode=0o700)
    with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
        for member in archive:
            if member.isdir() or member.name.endswith("/README.md"):
                continue
            require(member.isfile() and member.name.startswith(WIN), "invalid input")
            name = member.name[len(WIN):]
            path = target / name
            require(path.resolve().is_relative_to(target.resolve()), "invalid path")
            data = archive.extractfile(member).read()
            if path.suffix.lower() in {".c", ".h", ".manifest", ".ps1", ".rc"}:
                data = data.replace(b"\r\n", b"\n")
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as out:
                out.write(data)
    original = inventory(target)
    require(len(original) == 51, "unexpected source inventory")
    if arch == "arm64":
        patch = git("show", CORE + ":" + WIN + "arm64/native.patch")
        require(sha(patch) == PATCH, "unexpected ARM64 patch")
        subprocess.run(["git","-c","core.autocrlf=false","apply","--no-index",
                        "--whitespace=error","-"], cwd=target, input=patch, check=True)
    final = inventory(target)
    require(original.keys() == final.keys(), "unexpected path changes")
    return final


if __name__ == "__main__":
    arch = sys.argv[3]
    target = Path(sys.argv[2])
    expected = json.loads(Path(__file__).with_name("sources.json").read_bytes())[arch]
    require(stage(Path(sys.argv[1]), target, arch) == expected, "source verification failed")
    print("Verified", CORE, arch, len(expected), "files")

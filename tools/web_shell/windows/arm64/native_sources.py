"""Materialize the native ARM64 installer build without changing the existing x64 source pin."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import subprocess
import tarfile
from pathlib import Path

from tools.release_foundation.bundle_io import canonical_absent_output, read_regular_input
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.windows.preparation import tree

HERE = Path(__file__).resolve().parent


def stage(repository: Path, commit: str, output: Path) -> dict:
    if not re.fullmatch("[0-9a-f]{40}", commit):
        raise ReleaseValidationError("Select one immutable native build source commit")
    root = "tools/web_shell/windows/"
    archive = subprocess.run(
        [
            "git",
            "-C",
            str(repository),
            "archive",
            "--format=tar",
            commit,
            "--",
            *(
                root + path
                for path in (
                    "custody",
                    "installation",
                    "launchers",
                    "removal",
                    "preparation/installer.ps1",
                )
            ),
        ],
        capture_output=True,
        check=True,
    ).stdout
    files = {}
    with tarfile.open(fileobj=io.BytesIO(archive)) as bundle:
        for member in bundle:
            if member.isdir() or member.name.endswith("/README.md"):
                continue
            if not member.isfile() or not member.name.startswith(root):
                raise ReleaseValidationError(
                    "Unexpected native build source in the selected commit"
                )
            name = member.name[len(root) :]
            files[name] = tree.native_source_bytes(name, bundle.extractfile(member).read())
    tree.tree_paths(files)
    target = canonical_absent_output(output, forbidden_roots=(repository,))
    target.mkdir(mode=0o700)
    for name, raw in files.items():
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    patch = read_regular_input(HERE / "native.patch", label="native ARM64 source patch")
    subprocess.run(
        ["git", "apply", "--no-index", "--whitespace=error", "-"],
        input=patch,
        cwd=target,
        check=True,
    )
    result = {
        "architecture": "arm64",
        "base_source_revision": commit,
        "build_performed": False,
        "patch_sha256": hashlib.sha256(patch).hexdigest(),
        "sources_lf_sha256": {
            name: hashlib.sha256((target / name).read_bytes()).hexdigest() for name in sorted(files)
        },
    }
    (target / "arm64-sources.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True, type=Path)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    stage(args.repository, args.commit, args.output)

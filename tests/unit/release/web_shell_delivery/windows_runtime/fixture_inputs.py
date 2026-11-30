"""Prepare disposable real-Core wheel inputs for the explicit native CI rehearsal.

This test driver resolves native wheels on its matching host using current dev
versions and explicit desktop roots. Its hash lock is disposable R&D input,
never a canonical dependency lock or release artifact. No signing is performed.
"""

import hashlib
import json
import subprocess
import sys
import tomllib
import zipfile
from email.parser import BytesParser
from pathlib import Path

from tools.release_foundation.python_wheel import (
    QUALIFIED_PIP_VERSION,
    QUALIFIED_PIP_WHEEL_FILENAME,
    QUALIFIED_PIP_WHEEL_SHA256,
    canonical_distribution_name,
)
from tools.web_shell.distribution.desktop_dependencies import CERTIFI_VERSION, DESKTOP_CORE_EXTRAS


def prepare(
    root: Path, *, starter_inventory: dict | None = None, core_wheel: Path | None = None
) -> None:
    if sys.platform != "win32":
        raise RuntimeError("Native Windows fixture inputs require Windows")
    root.mkdir()
    repository = Path(__file__).resolve().parents[5]
    development = tomllib.loads(
        (repository / "docs/release/locks/0.1.0/pylock.dev-macos-arm64-py314.toml").read_text()
    )
    constraints = root / "constraints.txt"
    constraints.write_text(
        "".join(
            f"{p['name']}=={p['version']}\n"
            for p in development["packages"]
            if p["name"] not in {"certifi", "pip"}
        )
    )

    def pip(*arguments, timeout=120):
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-m",
                "pip",
                "--isolated",
                "--disable-pip-version-check",
                "--no-input",
                *arguments,
            ],
            cwd=repository,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
        if result.returncode:
            print(result.stdout[-16000:].decode(errors="replace"))
            print(result.stderr[-16000:].decode(errors="replace"))
            raise RuntimeError("Disposable Windows dependency input preparation failed")

    if core_wheel is None:
        build = root / "core-wheel"
        build.mkdir()
        pip(
            "wheel",
            "--no-build-isolation",
            "--no-deps",
            "--no-cache-dir",
            "--wheel-dir",
            str(build),
            ".",
        )
        core = tuple(build.glob("branespace-*.whl"))
        if len(core) != 1:
            raise RuntimeError("Exactly one disposable Core wheel is required")
        core_wheel = core[0]
    elif not core_wheel.is_absolute() or not core_wheel.is_file() or core_wheel.is_symlink():
        raise RuntimeError("Select an exact already-built disposable Core wheel")
    wheels = root / "wheels"
    wheels.mkdir()
    requirements = set()
    if starter_inventory is not None:
        for plugin in starter_inventory["plugins"].values():
            if plugin["python_project"] is not None:
                requirements.update(plugin["python_project"]["requirements"])
    pip(
        "download",
        "--only-binary=:all:",
        "--no-cache-dir",
        "--dest",
        str(wheels),
        "--constraint",
        str(constraints),
        f"{core_wheel}[{','.join(DESKTOP_CORE_EXTRAS)}]",
        "certifi==" + CERTIFI_VERSION,
        "pip==" + QUALIFIED_PIP_VERSION,
        *sorted(requirements),
    )
    lock = ['lock-version = "1.0"\n']
    for path in sorted(wheels.iterdir()):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if path.name == QUALIFIED_PIP_WHEEL_FILENAME:
            if digest != QUALIFIED_PIP_WHEEL_SHA256:
                raise RuntimeError("Downloaded pip differs from its source pin")
            continue
        with zipfile.ZipFile(path) as archive:
            names = [name for name in archive.namelist() if name.endswith(".dist-info/METADATA")]
            if len(names) != 1:
                raise RuntimeError("Wheel metadata is ambiguous")
            metadata = BytesParser().parsebytes(archive.read(names[0]))
        lock.extend(
            [
                "[[packages]]",
                "name = " + json.dumps(canonical_distribution_name(metadata["Name"])),
                "version = " + json.dumps(metadata["Version"]),
                "[[packages.wheels]]",
                "name = " + json.dumps(path.name),
                "url = " + json.dumps(path.as_uri()),
                "[packages.wheels.hashes]",
                "sha256 = " + json.dumps(digest),
                "",
            ]
        )
    (root / "pylock.toml").write_text("\n".join(lock))
    print(
        json.dumps(
            {
                "qualified": False,
                "disposable_core_wheel": core_wheel.name,
                "native_wheels": len(tuple(wheels.iterdir())),
            }
        )
    )


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))

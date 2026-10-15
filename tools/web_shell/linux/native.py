"""Bounded native Linux preparation commands and AArch64 ELF observations."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from pathlib import Path

from tools.release_foundation.bundle_io import read_regular_input
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.process import run_captured_process_result


def private_directory(path: Path) -> None:
    info = path.lstat()
    if (
        not path.is_absolute()
        or path.resolve(strict=True) != path
        or not stat.S_ISDIR(info.st_mode)
        or stat.S_IMODE(info.st_mode) != 0o700
        or info.st_uid != os.geteuid()
    ):
        raise ReleaseValidationError(
            "Linux preparation workspace must be canonical, owned and private"
        )


def run(command: list[str], *, workspace: Path, label: str, timeout: int = 30) -> bytes:
    state = workspace / "progress.json"
    state.write_text(json.dumps({"phase": label, "state": "running"}) + "\n")
    state.chmod(0o600)
    try:
        result = run_captured_process_result(
            command,
            cwd=workspace,
            environment={
                "HOME": str(workspace),
                "PATH": "/usr/bin:/bin",
                "LANG": "C",
                "LC_ALL": "C",
            },
            timeout_seconds=timeout,
            label=label,
            child_umask=0o077,
        )
        log = workspace / (label + ".log")
        log.write_bytes(result.stdout + result.stderr)
        log.chmod(0o600)
        if result.returncode:
            raise ReleaseValidationError(f"{label} failed; see the private preparation log")
    except BaseException:
        state.write_text(json.dumps({"phase": label, "state": "failed"}) + "\n")
        raise
    state.write_text(json.dumps({"phase": label, "state": "passed"}) + "\n")
    return result.stdout


def inspect_elf(path: Path, *, workspace: Path, label: str) -> dict[str, object]:
    if not path.is_absolute() or path.resolve(strict=True) != path:
        raise ReleaseValidationError("native image path must not traverse a link")
    raw = read_regular_input(path, label="Linux native image")
    if (
        len(raw) < 64
        or raw[:7] != b"\x7fELF\x02\x01\x01"
        or int.from_bytes(raw[16:18], "little") != 3
        or int.from_bytes(raw[18:20], "little") != 183
    ):
        raise ReleaseValidationError("native dependency must be an ELF64 AArch64 shared object")
    dynamic = run(
        ["/usr/bin/readelf", "--dynamic", "--wide", str(path)],
        workspace=workspace,
        label=label + "-dynamic",
    ).decode("utf-8")
    versions = run(
        ["/usr/bin/readelf", "--version-info", "--wide", str(path)],
        workspace=workspace,
        label=label + "-versions",
    ).decode("utf-8")
    needed = re.findall(r"\(NEEDED\).*Shared library: \[([^\]]+)\]", dynamic)
    if not needed or len(needed) != len(set(needed)) or "Version needs section" not in versions:
        raise ReleaseValidationError("native dependency lacks unambiguous ELF requirements")
    return {
        "sha256": hashlib.sha256(raw).hexdigest(),
        "needed": sorted(needed),
        "versions": sorted(
            set(re.findall(r"Name: ([^\s]+)", versions.split("Version needs section", 1)[1]))
        ),
        "search_paths": re.findall(r"\((?:RUNPATH|RPATH)\).*\[([^\]]*)\]", dynamic),
        "sonames": re.findall(r"\(SONAME\).*Library soname: \[([^\]]+)\]", dynamic),
    }

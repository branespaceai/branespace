"""Bounded Linux preparation commands and explicit ELF identity observations."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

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


def compile_coordinator_objects(
    sources: Path,
    workspace: Path,
    *,
    manager: Literal["apt", "dnf"],
    run_step: Callable[..., bytes],
    recovery_database: bool = False,
) -> list[str]:
    """Compile the C objects used by the native package-manager hooks."""
    flags = ("-fPIC",) if manager == "dnf" else ()
    files = [
        sources.parent / "linux/fingerprint.c",
        sources.parent / "native/application_guard.c",
        sources.parent / "native/application_lease.c",
        sources.parent / "native/update_custody.c",
        sources / "consumer_registry.c",
        sources / "owner_inspection.c",
        sources / "owner_update.c",
        sources.parent / "package_retirement/guard.c",
        sources.parent / "package_retirement/recovery_files.c",
        sources.parent / "package_retirement/owners.c",
    ]
    if recovery_database:
        files.append(sources.parent / "package_retirement/recovery_database.c")
    objects = []
    for source in files:
        output = workspace / (source.stem + ".o")
        if output.exists() or output.is_symlink():
            raise ReleaseValidationError(f"{manager.upper()} build workspace is not new")
        run_step(
            [
                "/usr/bin/cc",
                "-std=c11",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-O2",
                *flags,
                "-c",
                str(source),
                "-o",
                str(output),
            ],
            workspace=workspace,
            label=f"{manager}-{source.stem}-build",
            timeout=30,
        )
        objects.append(str(output))
    return objects


MAX_NATIVE_INPUT_BYTES = 160 * 1024 * 1024


@dataclass(frozen=True)
class FileFacts:
    header: bytes
    sha256: str
    byte_count: int


def file_facts(path: Path, *, label: str) -> FileFacts:
    """Hash bounded runtime bytes without buffering large debug-bearing libraries."""
    descriptor = -1
    try:
        flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK
        descriptor = os.open(path, flags)
        before = os.fstat(descriptor)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_nlink != 1
            or not 0 <= before.st_size <= MAX_NATIVE_INPUT_BYTES
        ):
            raise ReleaseValidationError(f"{label} is not a bounded private regular file")
        digest = hashlib.sha256()
        header = b""
        size = 0
        while chunk := os.read(descriptor, 1024 * 1024):
            size += len(chunk)
            if size > MAX_NATIVE_INPUT_BYTES:
                raise ReleaseValidationError(f"{label} exceeds its native input bound")
            digest.update(chunk)
            header += chunk[: 64 - len(header)]
        after = os.fstat(descriptor)
        fields = (
            "st_dev",
            "st_ino",
            "st_mode",
            "st_nlink",
            "st_size",
            "st_mtime_ns",
            "st_ctime_ns",
        )
        if size != before.st_size or any(
            getattr(before, key) != getattr(after, key) for key in fields
        ):
            raise ReleaseValidationError(f"{label} changed while it was read")
        return FileFacts(header, digest.hexdigest(), size)
    except OSError as error:
        raise ReleaseValidationError(f"{label} is unavailable") from error
    finally:
        if descriptor >= 0:
            os.close(descriptor)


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


def inspect_elf(
    path: Path, *, workspace: Path, label: str, expected_machine: int = 183, expected_type: int = 3
) -> dict[str, object]:
    if not path.is_absolute() or path.resolve(strict=True) != path:
        raise ReleaseValidationError("native image path must not traverse a link")
    captured = file_facts(path, label="Linux native image")
    raw = captured.header
    if (
        expected_machine not in (183, 62)
        or expected_type not in (2, 3)
        or len(raw) < 64
        or raw[:7] != b"\x7fELF\x02\x01\x01"
        or int.from_bytes(raw[16:18], "little") != expected_type
        or int.from_bytes(raw[18:20], "little") != expected_machine
    ):
        raise ReleaseValidationError(
            "native image must match its selected ELF64 architecture and object type"
        )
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
    version_needs = versions.partition("Version needs section")[2]
    if len(needed) != len(set(needed)):
        raise ReleaseValidationError("native dependency lacks unambiguous ELF requirements")
    return {
        "sha256": captured.sha256,
        "needed": sorted(needed),
        "versions": sorted(set(re.findall(r"Name: ([^\s]+)", version_needs))),
        "search_paths": re.findall(r"\((?:RUNPATH|RPATH)\).*\[([^\]]*)\]", dynamic),
        "sonames": re.findall(r"\(SONAME\).*Library soname: \[([^\]]+)\]", dynamic),
    }

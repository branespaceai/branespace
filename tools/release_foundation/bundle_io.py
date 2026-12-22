"""Bounded filesystem and immutable Git-object I/O for release bundles."""

from __future__ import annotations

import json
import os
import stat
from collections.abc import Sequence
from pathlib import Path, PurePosixPath
from typing import Protocol

from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.process import run_captured_process_bytes
from tools.release_foundation.repository import (
    MAX_PINNED_FILE_BYTES,
    git_object_authority_snapshot,
    require_git_object_authority_current,
)
from tools.release_foundation.trusted_tools import (
    trusted_git_environment,
    trusted_git_executable,
)

MAX_RELEASE_INPUT_BYTES = 128 * 1024 * 1024


def decode_strict_json(contents: bytes) -> object:
    """Decode UTF-8 release input, rejecting duplicate keys and nonstandard constants."""

    def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate key")
            result[key] = value
        return result

    def reject_constant(_value: str) -> object:
        raise ValueError("constant")

    return json.loads(
        contents.decode("utf-8"), object_pairs_hook=unique, parse_constant=reject_constant
    )


class RepositoryCoordinate(Protocol):
    role: str
    root: Path
    commit: str


def read_pinned_file(repository: RepositoryCoordinate, relative: PurePosixPath) -> bytes:
    """Read one bounded regular file directly from an exact Git object."""

    safe = safe_relative(relative.as_posix())
    contents, _ = read_git_blob(repository.root.resolve(), repository.commit, safe)
    return contents


def read_git_blob(
    root: Path, commit: str, safe: str, *, maximum_bytes: int = MAX_PINNED_FILE_BYTES
) -> tuple[bytes, bool]:
    """Read a caller-validated literal path, retaining the pinned executable bit."""

    tree = git_bytes(root, "ls-tree", "-l", "-z", commit, "--", safe, maximum_bytes=maximum_bytes)
    records = tuple(record for record in tree.split(b"\0") if record)
    if len(records) != 1:
        raise ReleaseValidationError("a declared release source is absent from its exact pin")
    try:
        metadata, encoded_path = records[0].split(b"\t", 1)
        mode, kind, object_id, encoded_size = metadata.split(b" ", 3)
        found_path = encoded_path.decode("utf-8")
        object_name = object_id.decode("ascii")
    except (UnicodeError, ValueError) as exc:
        raise ReleaseValidationError("Git returned malformed release source metadata") from exc
    if mode not in {b"100644", b"100755"} or kind != b"blob" or found_path != safe:
        raise ReleaseValidationError("a declared release source is not a pinned regular file")
    try:
        size = int(encoded_size)
    except ValueError as exc:
        raise ReleaseValidationError("Git returned an invalid release blob size") from exc
    if size < 0 or size > MAX_PINNED_FILE_BYTES:
        raise ReleaseValidationError("a declared release source exceeds the release size limit")
    contents = git_bytes(root, "cat-file", "blob", object_name, maximum_bytes=maximum_bytes)
    if len(contents) != size:
        raise ReleaseValidationError("Git returned a truncated release blob")
    return contents, mode == b"100755"


def git_text(repository: Path, *arguments: str) -> str:
    try:
        return git_bytes(repository, *arguments).decode("utf-8").strip()
    except UnicodeError as exc:
        raise ReleaseValidationError("Git returned non-UTF-8 repository metadata") from exc


def git_bytes(
    repository: Path, *arguments: str, maximum_bytes: int = MAX_PINNED_FILE_BYTES
) -> bytes:
    authority = git_object_authority_snapshot(repository)
    contents = run_captured_process_bytes(
        (
            trusted_git_executable(),
            "-C",
            str(repository),
            "--literal-pathspecs",
            *arguments,
        ),
        cwd=repository,
        environment=trusted_git_environment(),
        timeout_seconds=30,
        label="exact release Git object inspection",
        maximum_bytes=maximum_bytes,
    )
    require_git_object_authority_current(repository, authority)
    return contents


def file_identity(status: os.stat_result) -> tuple[int, ...]:
    return (
        status.st_dev,
        status.st_ino,
        status.st_mode,
        status.st_uid,
        status.st_gid,
        status.st_nlink,
        status.st_size,
        status.st_mtime_ns,
        status.st_ctime_ns,
    )


def read_status_snapshot(value: os.stat_result) -> tuple[int, ...]:
    return (
        value.st_dev,
        value.st_ino,
        value.st_mode,
        value.st_nlink,
        value.st_size,
        value.st_mtime_ns,
    )


def read_regular_input(
    path: Path, *, label: str, change_message: str = "changed while it was read"
) -> bytes:
    descriptor = -1
    try:
        flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(path, flags)
        before = os.fstat(descriptor)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_nlink != 1
            or before.st_size < 0
            or before.st_size > MAX_RELEASE_INPUT_BYTES
        ):
            raise ReleaseValidationError(f"{label} is not a private regular file")
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            contents = stream.read(MAX_RELEASE_INPUT_BYTES + 1)
        after = os.fstat(descriptor)
        identity_before = read_status_snapshot(before)
        identity_after = read_status_snapshot(after)
        if len(contents) > MAX_RELEASE_INPUT_BYTES or identity_before != identity_after:
            raise ReleaseValidationError(f"{label} {change_message}")
        return contents
    except OSError as exc:
        raise ReleaseValidationError(f"{label} is unavailable") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def canonical_absent_output(
    path: Path,
    *,
    forbidden_roots: Sequence[Path] = (),
) -> Path:
    expanded = path.expanduser()
    if expanded.name in {"", ".", ".."}:
        raise ReleaseValidationError("release bundle output has an unsafe name")
    try:
        parent = expanded.parent.resolve(strict=True)
    except OSError as exc:
        raise ReleaseValidationError("release bundle output parent is unavailable") from exc
    output = parent / expanded.name
    if output.exists() or output.is_symlink():
        raise ReleaseValidationError(f"release output already exists: {output}")
    for forbidden in forbidden_roots:
        try:
            root = forbidden.expanduser().resolve(strict=True)
        except OSError as exc:
            raise ReleaseValidationError("a release source root is unavailable") from exc
        if output == root or root in output.parents:
            raise ReleaseValidationError("release output must be outside every source repository")
    return output


def canonical_existing_bundle_root(path: Path) -> Path:
    expanded = path.expanduser()
    if expanded.is_symlink() or not expanded.is_dir():
        raise ReleaseValidationError("release bundle root is unavailable")
    try:
        resolved = expanded.resolve(strict=True)
    except OSError as exc:
        raise ReleaseValidationError("release bundle root is unavailable") from exc
    if resolved != expanded.absolute():
        raise ReleaseValidationError("release bundle root must be canonical")
    return resolved


def canonical_evidence_directory(path: Path) -> Path:
    expanded = path.expanduser()
    if expanded.is_symlink() or not expanded.is_dir():
        raise ReleaseValidationError("acceptance evidence directory is unavailable")
    try:
        resolved = expanded.resolve(strict=True)
    except OSError as exc:
        raise ReleaseValidationError("acceptance evidence directory is unavailable") from exc
    if resolved != expanded.absolute():
        raise ReleaseValidationError("acceptance evidence directory must be canonical")
    return resolved


def canonical_external_input_directory(
    path: Path,
    *,
    label: str,
    forbidden_roots: Sequence[Path],
) -> Path:
    resolved = canonical_evidence_directory(path)
    if any(resolved == root or root in resolved.parents for root in forbidden_roots):
        raise ReleaseValidationError(f"{label} directory must be outside every source repository")
    return resolved


def safe_relative(value: object) -> str:
    if type(value) is not str:
        raise ReleaseValidationError("release bundle path must be text")
    try:
        value.encode("ascii")
    except UnicodeError as exc:
        raise ReleaseValidationError("release bundle path must be canonical ASCII") from exc
    path = PurePosixPath(value)
    if (
        not value
        or value != value.strip()
        or "\0" in value
        or "\\" in value
        or path.is_absolute()
        or value != path.as_posix()
        or any(part in {"", ".", ".."} for part in path.parts)
    ):
        raise ReleaseValidationError("release bundle path is unsafe")
    return value


def resolve_under(root: Path, relative: str) -> Path:
    return root.joinpath(*PurePosixPath(relative).parts)


def write_file(root: Path, relative: str, contents: bytes) -> None:
    write_file_at(root, safe_relative(relative), contents)


def write_file_at(root: Path, relative: str, contents: bytes) -> None:
    target = resolve_under(root, relative)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        with target.open("xb") as stream:
            if os.name == "posix":
                os.fchmod(stream.fileno(), 0o600)
            stream.write(contents)
            stream.flush()
            os.fsync(stream.fileno())
        if os.name != "posix":
            os.chmod(target, 0o600, follow_symlinks=False)
    except OSError as exc:
        raise ReleaseValidationError("release bundle file staging failed") from exc

"""Private custody and no-replace publication for a Web Shell candidate."""

from __future__ import annotations

import os
import shutil
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.publication import publish_directory_no_replace
from tools.release_support.identity import CORE_VERSION
from tools.web_shell.artifact.web_shell_build_receipt import validate_qualified_build_receipt_bytes
from tools.web_shell.legal.web_shell_legal_support import capture_regular_file

ARTIFACT_FILENAME: Final = f"branespace-web-shell-{CORE_VERSION}.tar.gz"
RECEIPT_FILENAME: Final = "qualified-build-receipt.json"
_MAX_ARCHIVE_BYTES: Final = 512 * 1024 * 1024


class WebShellCandidatePreparationError(ReleaseValidationError):
    """The initial strict candidate could not be prepared safely."""


@dataclass(frozen=True, slots=True)
class _OutputAuthority:
    path: Path
    parent: Path
    parent_binding: tuple[int, int, int, int, int]


@dataclass(frozen=True, slots=True)
class _PublishedPair:
    directory_binding: tuple[int, ...]
    receipt_binding: tuple[int, ...]
    receipt_bytes: bytes
    archive_binding: tuple[int, ...]
    archive_bytes: bytes


def _publish_pair(
    authority: _OutputAuthority,
    *,
    receipt_bytes: bytes,
    archive_bytes: bytes,
) -> Path:
    _require_output_authority_current(authority, published=False)
    output = authority.path
    stage = Path(tempfile.mkdtemp(prefix=f".{output.name}.stage-", dir=authority.parent))
    try:
        os.chmod(stage, 0o700)
        _write_new_file(stage / RECEIPT_FILENAME, receipt_bytes, mode=0o600)
        _write_new_file(stage / ARTIFACT_FILENAME, archive_bytes, mode=0o600)
        staged_receipt = _capture_stage(
            stage / RECEIPT_FILENAME,
            label="published Web Shell receipt stage",
        )
        staged_archive = _capture_stage(
            stage / ARTIFACT_FILENAME,
            label="published Web Shell archive stage",
        )
        if staged_receipt != receipt_bytes or staged_archive != archive_bytes:
            raise WebShellCandidatePreparationError("Web Shell candidate stage bytes differ")
        validate_qualified_build_receipt_bytes(staged_receipt)
        publish_directory_no_replace(stage, output)
        _require_output_authority_current(authority, published=True)
        return output
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def _new_output_directory(path: Path) -> _OutputAuthority:
    if not isinstance(path, Path) or not path.is_absolute() or path.name in {"", ".", ".."}:
        raise WebShellCandidatePreparationError("Web Shell candidate output is invalid")
    try:
        parent = path.parent.resolve(strict=True)
        status = parent.lstat()
    except OSError as exc:
        raise WebShellCandidatePreparationError(
            "Web Shell candidate output parent is unavailable"
        ) from exc
    if (
        parent != path.parent
        or not parent.is_dir()
        or status.st_uid != os.geteuid()
        or path.exists()
        or path.is_symlink()
    ):
        raise WebShellCandidatePreparationError("Web Shell candidate output is unsafe")
    return _OutputAuthority(
        path=path,
        parent=parent,
        parent_binding=_parent_binding(status),
    )


def _require_output_authority_current(
    authority: _OutputAuthority,
    *,
    published: bool,
) -> None:
    try:
        parent = authority.parent.resolve(strict=True)
        status = authority.parent.lstat()
    except OSError as exc:
        raise WebShellCandidatePreparationError(
            "Web Shell candidate output parent changed"
        ) from exc
    if (
        parent != authority.parent
        or _parent_binding(status) != authority.parent_binding
        or not authority.parent.is_dir()
        or authority.parent.is_symlink()
        or authority.path.parent != authority.parent
        or (published and (not authority.path.is_dir() or authority.path.is_symlink()))
        or (not published and (authority.path.exists() or authority.path.is_symlink()))
    ):
        raise WebShellCandidatePreparationError("Web Shell candidate output authority changed")


def _capture_published_pair(path: Path) -> _PublishedPair:
    descriptor = -1
    try:
        resolved = path.resolve(strict=True)
        named = path.lstat()
        descriptor = os.open(
            path,
            os.O_RDONLY
            | os.O_DIRECTORY
            | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NOFOLLOW", 0),
        )
        opened = os.fstat(descriptor)
        expected_names = tuple(sorted((ARTIFACT_FILENAME, RECEIPT_FILENAME), key=os.fsencode))
        if (
            resolved != path
            or not stat.S_ISDIR(opened.st_mode)
            or stat.S_IMODE(opened.st_mode) != 0o700
            or opened.st_uid != os.geteuid()
            or _stable_state(named) != _stable_state(opened)
            or tuple(sorted(os.listdir(descriptor), key=os.fsencode)) != expected_names
        ):
            raise OSError("unsafe candidate directory")
        receipt_binding, receipt_bytes = _capture_named_file(
            descriptor,
            RECEIPT_FILENAME,
            root_device=opened.st_dev,
            maximum=2 * 1024 * 1024,
        )
        archive_binding, archive_bytes = _capture_named_file(
            descriptor,
            ARTIFACT_FILENAME,
            root_device=opened.st_dev,
            maximum=_MAX_ARCHIVE_BYTES,
        )
        if (
            tuple(sorted(os.listdir(descriptor), key=os.fsencode)) != expected_names
            or _stable_state(os.fstat(descriptor)) != _stable_state(opened)
            or _stable_state(path.lstat()) != _stable_state(opened)
        ):
            raise OSError("candidate directory changed")
    except OSError as exc:
        raise WebShellCandidatePreparationError(
            "published Web Shell candidate inventory is unsafe"
        ) from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
    return _PublishedPair(
        directory_binding=_stable_state(opened),
        receipt_binding=receipt_binding,
        receipt_bytes=receipt_bytes,
        archive_binding=archive_binding,
        archive_bytes=archive_bytes,
    )


def _capture_named_file(
    parent_descriptor: int,
    name: str,
    *,
    root_device: int,
    maximum: int,
) -> tuple[tuple[int, ...], bytes]:
    descriptor = -1
    try:
        named = os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
        descriptor = os.open(
            name,
            os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0),
            dir_fd=parent_descriptor,
        )
        opened = os.fstat(descriptor)
        binding = _stable_state(opened)
        if (
            not stat.S_ISREG(opened.st_mode)
            or opened.st_dev != root_device
            or opened.st_uid != os.geteuid()
            or opened.st_nlink != 1
            or stat.S_IMODE(opened.st_mode) != 0o600
            or not 1 <= opened.st_size <= maximum
            or _stable_state(named) != binding
        ):
            raise OSError("unsafe candidate file")
        chunks: list[bytes] = []
        remaining = opened.st_size
        while remaining:
            chunk = os.read(descriptor, min(1024 * 1024, remaining))
            if not chunk:
                raise OSError("candidate file ended early")
            chunks.append(chunk)
            remaining -= len(chunk)
        if _stable_state(os.fstat(descriptor)) != binding:
            raise OSError("candidate file changed")
        current = os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
        if _stable_state(current) != binding:
            raise OSError("candidate file binding changed")
        return binding, b"".join(chunks)
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _stable_state(status: os.stat_result) -> tuple[int, ...]:
    return (
        status.st_dev,
        status.st_ino,
        status.st_mode,
        status.st_nlink,
        status.st_uid,
        status.st_gid,
        status.st_size,
        status.st_mtime_ns,
        status.st_ctime_ns,
        int(getattr(status, "st_flags", 0)),
    )


def _parent_binding(status: os.stat_result) -> tuple[int, int, int, int, int]:
    return (
        status.st_dev,
        status.st_ino,
        status.st_mode,
        status.st_uid,
        status.st_gid,
    )


def _write_new_file(path: Path, contents: bytes, *, mode: int) -> None:
    descriptor = -1
    try:
        descriptor = os.open(
            path,
            os.O_WRONLY
            | os.O_CREAT
            | os.O_EXCL
            | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NOFOLLOW", 0),
            mode,
        )
        os.fchmod(descriptor, mode)
        view = memoryview(contents)
        while view:
            written = os.write(descriptor, view)
            if written <= 0:
                raise WebShellCandidatePreparationError(
                    "Web Shell candidate write made no progress"
                )
            view = view[written:]
        os.fsync(descriptor)
    except OSError as exc:
        raise WebShellCandidatePreparationError(
            "Web Shell candidate output could not be written"
        ) from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _move_private_tree(source: Path, target: Path) -> None:
    if target.exists() or target.is_symlink():
        raise WebShellCandidatePreparationError("Web Shell candidate custody target was reused")
    try:
        os.rename(source, target)
    except OSError as exc:
        raise WebShellCandidatePreparationError("Web Shell candidate custody move failed") from exc
    if not target.is_dir() or target.is_symlink():
        raise WebShellCandidatePreparationError("Web Shell candidate custody tree is invalid")


def _capture_stage(path: Path, *, label: str) -> bytes:
    return capture_regular_file(path, role=label, maximum=_MAX_ARCHIVE_BYTES)


__all__ = (
    "ARTIFACT_FILENAME",
    "RECEIPT_FILENAME",
    "WebShellCandidatePreparationError",
)

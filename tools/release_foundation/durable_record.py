"""Crash-recoverable publication for one canonical private release record."""

from __future__ import annotations

import os
import stat
from collections.abc import Callable
from pathlib import Path

from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.publication import publish_file_no_replace

_MAX_RECORD_BYTES = 16 * 1024 * 1024


def publish_durable_record(
    destination: Path,
    *,
    create_bytes: Callable[[], bytes],
    validate_bytes: Callable[[bytes], None],
) -> tuple[Path, bytes]:
    """Resume or create one deterministic pending record and publish it once."""

    destination = _canonical_destination(destination)
    pending = destination.with_name(f".{destination.name}.pending")
    recovered = _recover_existing(destination, pending, validate_bytes=validate_bytes)
    if recovered is not None:
        return destination, recovered
    contents = create_bytes()
    if type(contents) is not bytes or not 0 < len(contents) <= _MAX_RECORD_BYTES:
        raise ReleaseValidationError("canonical release record bytes are invalid")
    validate_bytes(contents)
    _create_pending(pending, contents)
    try:
        publish_file_no_replace(pending, destination)
    except ReleaseValidationError:
        recovered = _recover_existing(destination, pending, validate_bytes=validate_bytes)
        if recovered is None:
            raise
        return destination, recovered
    found = _read_private_record(destination, allowed_links={1})
    validate_bytes(found)
    if found != contents or pending.exists() or pending.is_symlink():
        raise ReleaseValidationError("published release record differs from its pending bytes")
    return destination, found


def _recover_existing(
    destination: Path,
    pending: Path,
    *,
    validate_bytes: Callable[[bytes], None],
) -> bytes | None:
    destination_status = _optional_status(destination)
    pending_status = _optional_status(pending)
    if destination_status is None and pending_status is None:
        return None
    if destination_status is None:
        pending_bytes = _read_private_record(pending, allowed_links={1})
        validate_bytes(pending_bytes)
        publish_file_no_replace(pending, destination)
        found = _read_private_record(destination, allowed_links={1})
        validate_bytes(found)
        if found != pending_bytes:
            raise ReleaseValidationError("recovered release record changed during publication")
        return found
    if pending_status is None:
        found = _read_private_record(destination, allowed_links={1})
        validate_bytes(found)
        return found
    same_inode = _inode(destination_status) == _inode(pending_status)
    allowed_links = {2} if same_inode else {1}
    found = _read_private_record(destination, allowed_links=allowed_links)
    pending_bytes = _read_private_record(pending, allowed_links=allowed_links)
    validate_bytes(found)
    validate_bytes(pending_bytes)
    if found != pending_bytes:
        raise ReleaseValidationError("release output and pending recovery record disagree")
    _unlink_exact_pending(pending, expected=pending_status)
    final = _read_private_record(destination, allowed_links={1})
    validate_bytes(final)
    if final != found:
        raise ReleaseValidationError("release output changed during pending cleanup")
    return final


def _canonical_destination(path: Path) -> Path:
    expanded = path.expanduser()
    if not expanded.is_absolute() or expanded.name in {"", ".", ".."}:
        raise ReleaseValidationError("canonical release-record output path is unsafe")
    try:
        expanded.name.encode("ascii")
        parent = expanded.parent.resolve(strict=True)
    except (OSError, UnicodeError) as exc:
        raise ReleaseValidationError(
            "canonical release-record output parent is unavailable"
        ) from exc
    if parent != expanded.parent.absolute():
        raise ReleaseValidationError("canonical release-record output parent must not be aliased")
    return parent / expanded.name


def _create_pending(path: Path, contents: bytes) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_CLOEXEC", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    descriptor = -1
    try:
        descriptor = os.open(path, flags, 0o600)
        os.fchmod(descriptor, 0o600)
        offset = 0
        while offset < len(contents):
            written = os.write(descriptor, contents[offset:])
            if written <= 0:
                raise ReleaseValidationError("canonical pending record write made no progress")
            offset += written
        os.fsync(descriptor)
    except FileExistsError as exc:
        raise ReleaseValidationError("canonical pending release record already exists") from exc
    except OSError as exc:
        raise ReleaseValidationError(
            "canonical pending release record could not be written"
        ) from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _read_private_record(path: Path, *, allowed_links: set[int]) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = -1
    try:
        descriptor = os.open(path, flags)
        before = os.fstat(descriptor)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_uid != os.geteuid()
            or stat.S_IMODE(before.st_mode) != 0o600
            or before.st_nlink not in allowed_links
            or not 0 < before.st_size <= _MAX_RECORD_BYTES
        ):
            raise ReleaseValidationError("release recovery record has an unsafe identity")
        chunks: list[bytes] = []
        total = 0
        while chunk := os.read(descriptor, min(1024 * 1024, _MAX_RECORD_BYTES + 1 - total)):
            chunks.append(chunk)
            total += len(chunk)
            if total > _MAX_RECORD_BYTES:
                raise ReleaseValidationError("release recovery record exceeds its size bound")
        after = os.fstat(descriptor)
        current = path.lstat()
        if _stable(before) != _stable(after) or _stable(after) != _stable(current):
            raise ReleaseValidationError("release recovery record changed while it was read")
        return b"".join(chunks)
    except OSError as exc:
        raise ReleaseValidationError("release recovery record is unavailable") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _unlink_exact_pending(path: Path, *, expected: os.stat_result) -> None:
    try:
        current = path.lstat()
        if _stable(current) != _stable(expected):
            raise ReleaseValidationError("pending release record changed before cleanup")
        path.unlink()
        parent_descriptor = os.open(
            path.parent,
            os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_CLOEXEC", 0),
        )
        try:
            os.fsync(parent_descriptor)
        finally:
            os.close(parent_descriptor)
    except OSError as exc:
        raise ReleaseValidationError("pending release record cleanup failed") from exc


def _optional_status(path: Path) -> os.stat_result | None:
    try:
        return path.lstat()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ReleaseValidationError("release recovery namespace is unavailable") from exc


def _inode(status: os.stat_result) -> tuple[int, int]:
    return status.st_dev, status.st_ino


def _stable(status: os.stat_result) -> tuple[int, ...]:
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
    )


__all__ = ["publish_durable_record"]

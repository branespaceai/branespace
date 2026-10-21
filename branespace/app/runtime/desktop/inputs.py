"""Read-only distributed application inputs, distinct from private service files."""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

from .files import DesktopServiceError

MAX_METADATA_BYTES = 64 * 1024
MAX_CATALOG_ENTRIES = 100_000


def _administrator_applications_parent(path: Path, target: Path, info: os.stat_result) -> bool:
    if (
        sys.platform != "darwin"
        or path != Path("/Applications")
        or path == target
        or info.st_uid != 0
        or info.st_mode & stat.S_IWOTH
    ):
        return False
    import grp

    try:
        return info.st_gid == grp.getgrnam("admin").gr_gid
    except KeyError:
        return False


def directory(path: Path) -> None:
    """Admit trusted shared custody without granting writes or following links."""
    if os.name == "nt":
        from .inputs_windows import directory as windows_directory

        return windows_directory(path)
    if not path.is_absolute() or path == path.parent or ".." in path.parts:
        raise DesktopServiceError("invalid_app_bundle")
    for current in (*reversed(path.parents), path):
        info = current.lstat()
        # A trusted sticky ancestor (e.g. /tmp) preserves private R&D installs.
        # The application directory itself must never be publicly writable.
        sticky_ancestor = current != path and bool(info.st_mode & stat.S_ISVTX)
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid not in {0, os.getuid()}
            or (
                info.st_mode & 0o022
                and not sticky_ancestor
                and not _administrator_applications_parent(current, path, info)
            )
        ):
            raise DesktopServiceError("invalid_app_bundle")


def _regular(info: os.stat_result) -> None:
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid not in {0, os.getuid()}
        or info.st_mode & 0o022
        or info.st_nlink != 1
    ):
        raise DesktopServiceError("invalid_app_bundle")


def native_executable(path: Path, *, magic: set[bytes]) -> None:
    """Inspect a distributed native entry without loading its replaceable code."""
    try:
        directory(path.parent)
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        with os.fdopen(descriptor, "rb") as stream:
            before = os.fstat(stream.fileno())
            _regular(before)
            if (
                before.st_mode & (stat.S_ISUID | stat.S_ISGID)
                or not before.st_mode & 0o111
                or not 4 <= before.st_size <= 16 * 1024 * 1024
                or stream.read(4) not in magic
            ):
                raise DesktopServiceError("invalid_app_bundle")
            after = os.fstat(stream.fileno())
            if any(
                getattr(before, key) != getattr(after, key)
                for key in (
                    "st_dev",
                    "st_ino",
                    "st_mode",
                    "st_uid",
                    "st_nlink",
                    "st_size",
                    "st_mtime_ns",
                    "st_ctime_ns",
                )
            ):
                raise DesktopServiceError("invalid_app_bundle")
    except OSError as exc:
        raise DesktopServiceError("invalid_app_bundle") from exc


def _read_posix(path: Path) -> bytes:
    directory(path.parent)
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        before = os.fstat(descriptor)
        _regular(before)
        if before.st_size > MAX_METADATA_BYTES:
            raise DesktopServiceError("invalid_app_bundle")
        with os.fdopen(os.dup(descriptor), "rb") as stream:
            raw = stream.read(MAX_METADATA_BYTES + 1)
        after = os.fstat(descriptor)
        if len(raw) > MAX_METADATA_BYTES or any(
            getattr(before, key) != getattr(after, key)
            for key in ("st_mode", "st_uid", "st_nlink", "st_size", "st_mtime_ns", "st_ctime_ns")
        ):
            raise DesktopServiceError("invalid_app_bundle")
    finally:
        os.close(descriptor)
    return raw


def read_bytes(path: Path) -> bytes:
    """Capture bounded protected application metadata for exact-byte checks."""
    if os.name == "nt":
        from .inputs_windows import read_bytes

        return read_bytes(path, MAX_METADATA_BYTES)
    return _read_posix(path)


def read_json(path: Path) -> dict[str, object]:
    raw = read_bytes(path)

    def unique(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("Duplicate application metadata key")
            result[key] = value
        return result

    try:
        value = json.loads(raw, object_pairs_hook=unique)
    except (UnicodeError, ValueError, RecursionError) as error:
        raise DesktopServiceError("invalid_app_bundle") from error
    if type(value) is not dict:
        raise DesktopServiceError("invalid_app_bundle")
    return value


def catalog_tree(root: Path) -> None:
    """Check inert bundled sources before discovery; runtime admission stays separate."""
    if os.name == "nt":
        from .inputs_windows import catalog_tree as windows_catalog_tree

        return windows_catalog_tree(root, MAX_CATALOG_ENTRIES)
    directory(root)
    pending = [root]
    count = 0
    while pending:
        current = pending.pop()
        with os.scandir(current) as entries:
            for entry in entries:
                count += 1
                if count > MAX_CATALOG_ENTRIES:
                    raise DesktopServiceError("invalid_app_bundle")
                info = entry.stat(follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode):
                    if info.st_uid not in {0, os.getuid()} or info.st_mode & 0o022:
                        raise DesktopServiceError("invalid_app_bundle")
                    pending.append(Path(entry.path))
                else:
                    # Captured starter sources contain no links; do not resolve
                    # one before validating its custody, including plugin.json.
                    _regular(info)

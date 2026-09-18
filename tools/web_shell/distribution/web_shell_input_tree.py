"""Stable bounded custody for a Web Shell directory input."""

from __future__ import annotations

import hashlib
import os
import stat
from pathlib import Path

from tools.release_foundation.errors import ReleaseValidationError

_MAX_FILES = 100_000
_MAX_TOTAL_BYTES = 4 * 1024 * 1024 * 1024


def capture_web_shell_input_tree(root: Path) -> str:
    """Hash one canonical regular-file tree while rejecting aliases and drift."""

    digest = hashlib.sha256(b"branespace.web_shell_input_tree.v1\0")
    file_count = 0
    total_bytes = 0
    seen: set[tuple[int, int]] = set()
    directories: list[tuple[Path, tuple[int, int, int, int]]] = []
    try:
        root_before = root.lstat()
    except OSError as exc:
        raise ReleaseValidationError("Web Shell input tree is unavailable") from exc
    if not stat.S_ISDIR(root_before.st_mode) or stat.S_ISLNK(root_before.st_mode):
        raise ReleaseValidationError("Web Shell input tree is not a canonical directory")
    for directory, names, files in os.walk(root, topdown=True, followlinks=False):
        names.sort()
        files.sort()
        directory_path = Path(directory)
        try:
            directory_status = directory_path.lstat()
        except OSError as exc:
            raise ReleaseValidationError("Web Shell input tree is unavailable") from exc
        if not stat.S_ISDIR(directory_status.st_mode) or stat.S_ISLNK(directory_status.st_mode):
            raise ReleaseValidationError("Web Shell input tree contains an unsafe directory")
        directories.append(
            (
                directory_path,
                (
                    directory_status.st_dev,
                    directory_status.st_ino,
                    directory_status.st_mtime_ns,
                    directory_status.st_ctime_ns,
                ),
            )
        )
        for name in names:
            child = directory_path / name
            try:
                child_status = child.lstat()
                relative_bytes = child.relative_to(root).as_posix().encode("utf-8", errors="strict")
            except (OSError, UnicodeError) as exc:
                raise ReleaseValidationError("Web Shell input tree is unavailable") from exc
            if not stat.S_ISDIR(child_status.st_mode) or stat.S_ISLNK(child_status.st_mode):
                raise ReleaseValidationError("Web Shell input tree contains an unsafe directory")
            digest.update(b"D")
            digest.update(len(relative_bytes).to_bytes(8, "big"))
            digest.update(relative_bytes)
        for name in files:
            path = directory_path / name
            relative = path.relative_to(root).as_posix()
            try:
                relative_bytes = relative.encode("utf-8", errors="strict")
                named = path.lstat()
                descriptor = os.open(
                    path,
                    os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0),
                )
            except (OSError, UnicodeError) as exc:
                raise ReleaseValidationError("Web Shell input tree is unavailable") from exc
            try:
                opened = os.fstat(descriptor)
                identity = (opened.st_dev, opened.st_ino)
                if (
                    not stat.S_ISREG(opened.st_mode)
                    or stat.S_ISLNK(named.st_mode)
                    or opened.st_nlink != 1
                    or identity in seen
                    or opened.st_size < 0
                ):
                    raise ReleaseValidationError("Web Shell input tree contains an unsafe file")
                seen.add(identity)
                file_count += 1
                total_bytes += opened.st_size
                if file_count > _MAX_FILES or total_bytes > _MAX_TOTAL_BYTES:
                    raise ReleaseValidationError("Web Shell input tree exceeds its custody budget")
                digest.update(b"F")
                digest.update(len(relative_bytes).to_bytes(8, "big"))
                digest.update(relative_bytes)
                digest.update(opened.st_size.to_bytes(8, "big"))
                remaining = opened.st_size
                while remaining:
                    chunk = os.read(descriptor, min(1024 * 1024, remaining))
                    if not chunk:
                        raise ReleaseValidationError("Web Shell input tree file ended early")
                    digest.update(chunk)
                    remaining -= len(chunk)
                after = os.fstat(descriptor)
                if (
                    opened.st_size != after.st_size
                    or opened.st_mtime_ns != after.st_mtime_ns
                    or opened.st_ctime_ns != after.st_ctime_ns
                ):
                    raise ReleaseValidationError("Web Shell input tree changed during capture")
            finally:
                os.close(descriptor)
    try:
        for path, expected in directories:
            current = path.lstat()
            if (
                not stat.S_ISDIR(current.st_mode)
                or stat.S_ISLNK(current.st_mode)
                or (
                    current.st_dev,
                    current.st_ino,
                    current.st_mtime_ns,
                    current.st_ctime_ns,
                )
                != expected
            ):
                raise ReleaseValidationError("Web Shell input tree changed during capture")
        root_after = root.lstat()
    except OSError as exc:
        raise ReleaseValidationError("Web Shell input tree is unavailable") from exc
    if (
        file_count == 0
        or root_before.st_mtime_ns != root_after.st_mtime_ns
        or root_before.st_ctime_ns != root_after.st_ctime_ns
    ):
        raise ReleaseValidationError("Web Shell input tree changed during capture")
    return f"sha256:{digest.hexdigest()}"


__all__ = ("capture_web_shell_input_tree",)

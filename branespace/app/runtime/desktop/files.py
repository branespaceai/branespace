"""Bounded private operational files for personal desktop registration."""

from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
from contextlib import contextmanager, suppress
from pathlib import Path


class DesktopServiceError(RuntimeError):
    """A closed, non-secret desktop-service failure code."""


def directory(path: Path, *, private: bool = False, create: bool = False) -> None:
    """Reject indirect paths; POSIX creation is limited to the final directory."""
    if sys.platform == "win32":
        from .windows import private_directory

        private_directory(path, create=create)
        return
    if not path.is_absolute() or path == path.parent:
        raise DesktopServiceError("unsafe_service_path")
    for parent in reversed(path.parents):
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode):
            raise DesktopServiceError("unsafe_service_path")
        if info.st_mode & 0o022 and not info.st_mode & stat.S_ISVTX:
            raise DesktopServiceError("unsafe_service_path")
    if create:
        with suppress(FileExistsError):
            path.mkdir(mode=0o700 if private else 0o755)
    info = path.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & (0o077 if private else 0o022)
    ):
        raise DesktopServiceError("unsafe_service_path")


_REPLACEMENT_READ_ATTEMPTS = 4


def read_bytes(path: Path) -> bytes:
    if sys.platform == "win32":
        from .windows import read_bytes as read_windows

        return read_windows(path)
    for _ in range(_REPLACEMENT_READ_ATTEMPTS):
        directory(path.parent)
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
        try:
            info = os.fstat(descriptor)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_mode & 0o077
                or info.st_size > 64 * 1024
            ):
                raise DesktopServiceError("unsafe_service_file")
            if info.st_nlink == 0:
                # Concurrent atomic os.replace/unlink dropped the opened inode's
                # directory link before fstat; reopen and re-verify path target.
                continue
            if info.st_nlink != 1:
                raise DesktopServiceError("unsafe_service_file")
            with os.fdopen(os.dup(descriptor), "rb") as stream:
                raw = stream.read(64 * 1024 + 1)
            if len(raw) > 64 * 1024:
                raise DesktopServiceError("unsafe_service_file")
            return raw
        finally:
            os.close(descriptor)
    raise DesktopServiceError("unsafe_service_file")


def write_bytes(path: Path, raw: bytes, *, replace: bool = False) -> None:
    if sys.platform == "win32":
        from .windows import write_bytes as write_windows

        write_windows(path, raw, replace=replace)
        return
    if len(raw) > 64 * 1024:
        raise DesktopServiceError("invalid_service_file")
    directory(path.parent)
    try:
        existing = read_bytes(path)
    except FileNotFoundError:
        existing = None
    if existing is not None and not replace:
        if existing != raw:
            raise DesktopServiceError("registration_changed")
        return
    descriptor, temporary = tempfile.mkstemp(prefix=".desktop-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        if replace:
            os.replace(temporary, path)
        else:
            # No-clobber publication: an interrupted install can be resumed only
            # with the exact same bytes, not a newly selected executable.
            os.link(temporary, path, follow_symlinks=False)
            Path(temporary).unlink(missing_ok=True)
        directory_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        Path(temporary).unlink(missing_ok=True)


def remove_file(path: Path) -> None:
    if sys.platform == "win32":
        from .windows import remove_file as remove_windows

        remove_windows(path)
        return
    try:
        read_bytes(path)
    except FileNotFoundError:
        return
    path.unlink()


def read_json(path: Path) -> dict[str, object]:
    def unique(items):
        result = {}
        for key, value in items:
            if key in result:
                raise DesktopServiceError("invalid_service_file")
            result[key] = value
        return result

    try:
        value = json.loads(read_bytes(path), object_pairs_hook=unique)
    except (UnicodeError, ValueError) as exc:
        raise DesktopServiceError("invalid_service_file") from exc
    if type(value) is not dict:
        raise DesktopServiceError("invalid_service_file")
    return value


def json_bytes(value: dict[str, object]) -> bytes:
    return (
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
    ).encode()


@contextmanager
def locked(path: Path, *, create: bool = True):
    if sys.platform == "win32":
        from .windows import locked as locked_windows

        if not create:
            raise DesktopServiceError("service_operation_unverified")
        with locked_windows(path):
            yield
        return
    import fcntl

    directory(path.parent, private=True)
    access = os.O_RDWR | os.O_CREAT if create else os.O_RDONLY | os.O_NONBLOCK
    descriptor = os.open(path, access | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        info = os.fstat(descriptor)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
            or info.st_nlink != 1
        ):
            raise DesktopServiceError("unsafe_service_file")
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise DesktopServiceError("service_busy") from exc
        yield
    finally:
        os.close(descriptor)


@contextmanager
def registration_locked(root: Path):
    """Serialize native registration publication/removal and inventory capture.

    Acquire before per-instance operator custody. The coordination directory
    contains only a content-free operational gate, never domain data.
    """
    directory(root, private=True)
    coordination = root / ".coordination"
    directory(coordination, private=True, create=True)
    with locked(coordination / "registrations.lock"):
        yield


def is_locked(path: Path, *, create: bool = True) -> bool:
    try:
        with locked(path, create=create):
            return False
    except FileNotFoundError:
        if create:
            raise
        return False
    except DesktopServiceError as exc:
        if str(exc) == "service_busy":
            return True
        raise

"""Private initialization/current selection records with atomic publication custody."""

import os
import secrets
import stat
import time
from contextlib import contextmanager, suppress
from pathlib import Path

from branespace.bootstrap.storage.binding import CoreStorageBinding
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

STAGED_FILENAME = "core-storage.staged.json"
CURRENT_FILENAME = "core-storage.json"
_MAX_BYTES = 4096


@contextmanager
def _directory(home: Path, *, create_lock: bool = False, wait: bool = True):
    if os.name == "nt":
        from branespace.bootstrap.windows.custody import locked_directory

        with locked_directory(
            home / "config",
            filename="core-storage.lock",
            exclusive=True,
            create=create_lock,
            wait=wait,
        ) as directory:
            yield directory
        return
    if os.name != "posix":
        raise CoreStorageUnavailable("Private storage bootstrap custody requires a POSIX host.")
    import fcntl

    descriptor = None
    lock = None
    try:
        descriptor = os.open(
            home / "config", os.O_RDONLY | os.O_CLOEXEC | os.O_DIRECTORY | os.O_NOFOLLOW
        )
        status = os.fstat(descriptor)
        if (
            not stat.S_ISDIR(status.st_mode)
            or stat.S_IMODE(status.st_mode) != 0o700
            or status.st_uid != os.getuid()
        ):
            raise CoreStorageUnavailable("Core storage binding directory is not private.")
        flags = os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW
        try:
            if create_lock:
                try:
                    lock = os.open(
                        "core-storage.lock",
                        flags | os.O_CREAT | os.O_EXCL,
                        0o600,
                        dir_fd=descriptor,
                    )
                except FileExistsError:
                    lock = os.open("core-storage.lock", flags, dir_fd=descriptor)
            else:
                lock = os.open("core-storage.lock", flags, dir_fd=descriptor)
        except FileNotFoundError:
            raise CoreStorageUnavailable("Core storage binding has not been initialized.") from None
        lock_status = os.fstat(lock)
        if (
            not stat.S_ISREG(lock_status.st_mode)
            or stat.S_IMODE(lock_status.st_mode) != 0o600
            or lock_status.st_uid != os.getuid()
            or lock_status.st_nlink != 1
        ):
            raise CoreStorageUnavailable("Core storage binding lock custody is invalid.")
        deadline = time.monotonic() + 5
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if not wait or time.monotonic() >= deadline:
                    raise CoreStorageUnavailable("Core storage binding is busy.") from None
                time.sleep(0.01)
        named_lock = os.stat("core-storage.lock", dir_fd=descriptor, follow_symlinks=False)
        named_directory = (home / "config").lstat()
        if (named_lock.st_dev, named_lock.st_ino) != (lock_status.st_dev, lock_status.st_ino) or (
            named_directory.st_dev,
            named_directory.st_ino,
        ) != (status.st_dev, status.st_ino):
            raise CoreStorageUnavailable("Core storage binding custody changed during admission.")
        yield descriptor
    except OSError as exc:
        raise CoreStorageUnavailable("Core storage binding custody is unavailable.") from exc
    finally:
        if lock is not None:
            os.close(lock)
        if descriptor is not None:
            os.close(descriptor)


def _read_bytes(directory: int, filename: str, *, max_bytes: int = _MAX_BYTES) -> bytes | None:
    if type(max_bytes) is not int or not 0 < max_bytes <= 524288:
        raise CoreStorageUnavailable("Core storage publication size is invalid.")
    if os.name == "nt":
        from branespace.bootstrap.windows.custody import WindowsBootstrapDirectory

        if type(directory) is not WindowsBootstrapDirectory:
            raise CoreStorageUnavailable("Core storage directory custody is invalid.")
        return directory.read(filename, max_bytes)
    try:
        descriptor = os.open(
            filename, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
        )
    except FileNotFoundError:
        return None
    try:
        status = os.fstat(descriptor)
        if (
            not stat.S_ISREG(status.st_mode)
            or stat.S_IMODE(status.st_mode) != 0o600
            or status.st_uid != os.getuid()
            or status.st_nlink != 1
            or not 0 < status.st_size <= max_bytes
        ):
            raise CoreStorageUnavailable("Core storage binding custody is invalid.")
        raw = bytearray()
        while len(raw) <= max_bytes:
            part = os.read(descriptor, max_bytes + 1 - len(raw))
            if not part:
                break
            raw.extend(part)
        named = os.stat(filename, dir_fd=directory, follow_symlinks=False)
        if len(raw) > max_bytes or (named.st_dev, named.st_ino) != (status.st_dev, status.st_ino):
            raise CoreStorageUnavailable("Core storage binding changed during inspection.")
        return bytes(raw)
    finally:
        os.close(descriptor)


def _read(directory: int, filename: str) -> CoreStorageBinding | None:
    raw = _read_bytes(directory, filename)
    return None if raw is None else CoreStorageBinding.from_bytes(raw)


def read_bindings(
    home: Path, *, initializing: bool = False
) -> tuple[CoreStorageBinding | None, CoreStorageBinding | None]:
    with _directory(home, create_lock=initializing) as directory:
        return _read_bindings(directory)


def _read_bindings(directory: int):
    staged, current = _read(directory, STAGED_FILENAME), _read(directory, CURRENT_FILENAME)
    if staged is not None and staged.selection_revision != 1:
        raise CoreStorageUnavailable("Core storage initialization history is inconsistent.")
    if current is not None and current.initial_binding != staged:
        raise CoreStorageUnavailable("Core storage binding history is inconsistent.")
    return staged, current


def publish_binding(
    home: Path, binding: CoreStorageBinding, *, current: bool = False
) -> CoreStorageBinding:
    """Create only; never overwrite a concurrently published selection."""
    filename = CURRENT_FILENAME if current else STAGED_FILENAME
    with _directory(home, create_lock=True) as directory:
        existing = _read(directory, filename)
        if existing is not None:
            if os.name == "nt":
                directory.flush()
            else:
                os.fsync(directory)
            return existing
        _publish_bytes(directory, filename, binding.to_bytes())
        return binding


def _publish_bytes(
    directory: int, filename: str, raw: bytes, *, max_bytes: int = _MAX_BYTES
) -> None:
    """Caller holds publication custody and has checked the exact prior record."""
    if type(max_bytes) is not int or not 0 < len(raw) <= max_bytes <= 524288:
        raise CoreStorageUnavailable("Core storage publication size is invalid.")
    if os.name == "nt":
        from branespace.bootstrap.windows.custody import WindowsBootstrapDirectory

        if type(directory) is not WindowsBootstrapDirectory:
            raise CoreStorageUnavailable("Core storage directory custody is invalid.")
        directory.publish(filename, raw, max_bytes)
        return
    name = f".{filename}.{secrets.token_hex(16)}.tmp"
    descriptor = None
    try:
        descriptor = os.open(
            name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC | os.O_NOFOLLOW,
            0o600,
            dir_fd=directory,
        )
        os.fchmod(descriptor, 0o600)
        remaining = memoryview(raw)
        while remaining:
            written = os.write(descriptor, remaining)
            if written <= 0:
                raise CoreStorageUnavailable("Core storage binding publication is uncertain.")
            remaining = remaining[written:]
        os.fsync(descriptor)
        os.close(descriptor)
        descriptor = None
        # All admitted publishers hold the exact directory lock. Atomic rename
        # leaves one link even if the process dies immediately after publication.
        os.rename(name, filename, src_dir_fd=directory, dst_dir_fd=directory)
        os.fsync(directory)
        if _read_bytes(directory, filename, max_bytes=max_bytes) != raw:
            raise CoreStorageUnavailable("Core storage binding publication is uncertain.")
    finally:
        if descriptor is not None:
            os.close(descriptor)
        with suppress(FileNotFoundError):
            os.unlink(name, dir_fd=directory)

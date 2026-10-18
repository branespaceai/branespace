"""Same-user personal process custody intersecting explicit offline maintenance."""

import os
import stat
import threading
from contextlib import contextmanager
from pathlib import Path

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

RUNTIME_LOCK_FILENAME = "core-runtime.lock"
_MAINTENANCE_KEY = object()


class StorageMaintenanceCustody:
    """Live same-thread proof of the existing exclusive home runtime gate."""

    def __init__(self, home: Path, *, _key):
        if _key is not _MAINTENANCE_KEY:
            raise CoreStorageUnavailable("Core maintenance custody is unavailable.")
        self._home = home
        self._owner = (os.getpid(), threading.get_ident())
        self._active = True

    def require(self, home: Path) -> None:
        if (
            not self._active
            or self._home != home
            or self._owner != (os.getpid(), threading.get_ident())
        ):
            raise CoreStorageUnavailable("Core maintenance custody is unavailable.")


class StorageRuntimeCustody:
    """Same-process shared gate; native handoff duplicates its existing handles."""

    def __init__(self, home: Path, directory: int, descriptor: int, *, _key):
        if _key is not _MAINTENANCE_KEY:
            raise CoreStorageUnavailable("Core runtime custody is unavailable.")
        self._home = home
        self._owner = (os.getpid(), threading.get_ident())
        self._directory = directory
        self._descriptor = descriptor
        self._active = True

    def duplicate_native_handles(self) -> tuple[int, int]:
        if not self._active or self._owner != (os.getpid(), threading.get_ident()):
            raise CoreStorageUnavailable("Core runtime custody is unavailable.")
        directory = os.dup(self._directory)
        try:
            return directory, os.dup(self._descriptor)
        except BaseException:
            os.close(directory)
            raise


def require_storage_maintenance(custody: StorageMaintenanceCustody, home: Path) -> None:
    if type(custody) is not StorageMaintenanceCustody:
        raise CoreStorageUnavailable("Core maintenance custody is unavailable.")
    custody.require(home)


@contextmanager
def _runtime_custody(home: Path, *, shared: bool, require_existing: bool = False):
    if os.name == "nt":
        from branespace.bootstrap.windows.custody import locked_directory

        custody = None
        with locked_directory(
            home / "config",
            filename=RUNTIME_LOCK_FILENAME,
            exclusive=not shared,
            create=not require_existing,
        ):
            if not shared:
                custody = StorageMaintenanceCustody(home, _key=_MAINTENANCE_KEY)
            try:
                yield custody
            finally:
                if custody is not None:
                    custody._active = False
        return
    if os.name != "posix":
        raise CoreStorageUnavailable("Core runtime custody requires a POSIX host.")
    import fcntl

    directory = descriptor = None
    custody = None
    admitted = False
    try:
        directory = os.open(
            home / "config", os.O_RDONLY | os.O_CLOEXEC | os.O_DIRECTORY | os.O_NOFOLLOW
        )
        config = os.fstat(directory)
        if (
            not stat.S_ISDIR(config.st_mode)
            or stat.S_IMODE(config.st_mode) != 0o700
            or config.st_uid != os.getuid()
        ):
            raise CoreStorageUnavailable("Core runtime custody directory is not private.")
        flags = os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW
        if require_existing:
            descriptor = os.open(RUNTIME_LOCK_FILENAME, flags, dir_fd=directory)
        else:
            try:
                descriptor = os.open(
                    RUNTIME_LOCK_FILENAME, flags | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory
                )
            except FileExistsError:
                descriptor = os.open(RUNTIME_LOCK_FILENAME, flags, dir_fd=directory)
        opened = os.fstat(descriptor)
        if (
            not stat.S_ISREG(opened.st_mode)
            or stat.S_IMODE(opened.st_mode) != 0o600
            or opened.st_uid != os.getuid()
            or opened.st_nlink != 1
        ):
            raise CoreStorageUnavailable("Core runtime lock custody is invalid.")
        try:
            fcntl.flock(descriptor, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
        except BlockingIOError:
            raise CoreStorageUnavailable(
                "Core runtime or maintenance is active; stop the runtime before maintenance."
            ) from None
        named = os.stat(RUNTIME_LOCK_FILENAME, dir_fd=directory, follow_symlinks=False)
        named_config = (home / "config").lstat()
        if (opened.st_dev, opened.st_ino) != (named.st_dev, named.st_ino) or (
            config.st_dev,
            config.st_ino,
        ) != (named_config.st_dev, named_config.st_ino):
            raise CoreStorageUnavailable("Core runtime custody changed during admission.")
        admitted = True
        custody = (
            StorageRuntimeCustody(home, directory, descriptor, _key=_MAINTENANCE_KEY)
            if shared
            else StorageMaintenanceCustody(home, _key=_MAINTENANCE_KEY)
        )
        yield custody
    except OSError as exc:
        if admitted:
            raise
        raise CoreStorageUnavailable("Core runtime custody is unavailable.") from exc
    finally:
        if custody is not None:
            custody._active = False
        if descriptor is not None:
            os.close(descriptor)
        if directory is not None:
            os.close(directory)


def personal_storage_runtime(home: Path, *, require_existing: bool = False):
    """Retain shared custody before selection until the complete process operation ends."""
    return _runtime_custody(home, shared=True, require_existing=require_existing)


def personal_storage_maintenance(home: Path, *, require_existing: bool = False):
    """Prove supported personal runtimes are absent and exclude new admission."""
    return _runtime_custody(home, shared=False, require_existing=require_existing)

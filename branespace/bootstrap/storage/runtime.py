"""Same-user personal process custody intersecting explicit offline maintenance."""

import os
import stat
import threading
from contextlib import contextmanager
from pathlib import Path

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

RUNTIME_LOCK_FILENAME = "core-runtime.lock"
RUNTIME_ADMISSION_FILENAME = "core-runtime-admission.lock"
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
    """Shared runtime gate; a settled native update takes exclusive custody."""

    def __init__(self, home: Path, directory: int, descriptor: int, admission: int, *, _key):
        if _key is not _MAINTENANCE_KEY:
            raise CoreStorageUnavailable("Core runtime custody is unavailable.")
        self._home = home
        self._owner = (os.getpid(), threading.get_ident())
        self._directory = directory
        self._descriptor = descriptor
        self._admission = admission
        self._exclusive = False
        self._active = True

    def duplicate_native_update_handles(self) -> tuple[int, int]:
        """Called by the supervisor only after all Core/Shell children settle.

        Preserve exclusion while changing the held lock to exclusive custody.
        These native handles do not grant a Python maintenance token or DDL.
        """
        import fcntl

        if (
            self._exclusive
            or not self._active
            or self._owner != (os.getpid(), threading.get_ident())
        ):
            raise CoreStorageUnavailable("Core update custody is unavailable.")
        _require_named_gate(self._directory, self._admission, RUNTIME_ADMISSION_FILENAME)
        _require_named_gate(self._directory, self._descriptor, RUNTIME_LOCK_FILENAME)
        _require_directory(self._home, self._directory)
        try:
            fcntl.flock(self._admission, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise CoreStorageUnavailable("Core storage admission is busy.") from error
        release_admission = True
        try:
            # flock conversion may release the shared lock before acquiring
            # exclusive custody. All new admissions hold the other lock shared,
            # so none can enter that gap. Existing readers can only make us fail.
            _require_named_gate(self._directory, self._admission, RUNTIME_ADMISSION_FILENAME)
            _require_named_gate(self._directory, self._descriptor, RUNTIME_LOCK_FILENAME)
            _require_directory(self._home, self._directory)
            try:
                fcntl.flock(self._descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BaseException:
                release_admission = False
                self._active = False
                fcntl.flock(self._descriptor, fcntl.LOCK_SH | fcntl.LOCK_NB)
                self._active = True
                release_admission = True
                raise
            self._exclusive = True
            return self._duplicate()
        except OSError as error:
            raise CoreStorageUnavailable("Core storage is not settled for update.") from error
        finally:
            if release_admission:
                fcntl.flock(self._admission, fcntl.LOCK_UN)

    def _duplicate(self):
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


def _require_directory(home, directory):
    opened, named = os.fstat(directory), (home / "config").lstat()
    if (
        not stat.S_ISDIR(opened.st_mode)
        or stat.S_IMODE(opened.st_mode) != 0o700
        or opened.st_uid != os.getuid()
        or (opened.st_dev, opened.st_ino) != (named.st_dev, named.st_ino)
    ):
        raise CoreStorageUnavailable("Core runtime custody directory changed.")


def _require_named_gate(directory, descriptor, name):
    opened = os.fstat(descriptor)
    named = os.stat(name, dir_fd=directory, follow_symlinks=False)
    if (
        not stat.S_ISREG(opened.st_mode)
        or stat.S_IMODE(opened.st_mode) != 0o600
        or opened.st_uid != os.getuid()
        or opened.st_nlink != 1
        or (opened.st_dev, opened.st_ino) != (named.st_dev, named.st_ino)
    ):
        raise CoreStorageUnavailable("Core runtime lock custody changed.")


def _open_gate(directory, name, require_existing):
    flags = os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK
    if require_existing:
        descriptor = os.open(name, flags, dir_fd=directory)
    else:
        try:
            descriptor = os.open(name, flags | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
        except FileExistsError:
            descriptor = os.open(name, flags, dir_fd=directory)
    try:
        _require_named_gate(directory, descriptor, name)
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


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

    directory = descriptor = admission = None
    custody = None
    admitted = False
    try:
        directory = os.open(
            home / "config", os.O_RDONLY | os.O_CLOEXEC | os.O_DIRECTORY | os.O_NOFOLLOW
        )
        _require_directory(home, directory)
        admission = _open_gate(directory, RUNTIME_ADMISSION_FILENAME, require_existing)
        fcntl.flock(admission, fcntl.LOCK_SH | fcntl.LOCK_NB)
        descriptor = _open_gate(directory, RUNTIME_LOCK_FILENAME, require_existing)
        try:
            fcntl.flock(descriptor, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
        except BlockingIOError:
            raise CoreStorageUnavailable(
                "Core runtime or maintenance is active; stop the runtime before maintenance."
            ) from None
        _require_named_gate(directory, admission, RUNTIME_ADMISSION_FILENAME)
        _require_named_gate(directory, descriptor, RUNTIME_LOCK_FILENAME)
        _require_directory(home, directory)
        admitted = True
        custody = (
            StorageRuntimeCustody(home, directory, descriptor, admission, _key=_MAINTENANCE_KEY)
            if shared
            else StorageMaintenanceCustody(home, _key=_MAINTENANCE_KEY)
        )
        fcntl.flock(admission, fcntl.LOCK_UN)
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
        if admission is not None:
            os.close(admission)
        if directory is not None:
            os.close(directory)


def personal_storage_runtime(home: Path, *, require_existing: bool = False):
    """Retain shared custody before selection until the complete process operation ends."""
    return _runtime_custody(home, shared=True, require_existing=require_existing)


def personal_storage_maintenance(home: Path, *, require_existing: bool = False):
    """Prove supported personal runtimes are absent and exclude new admission."""
    return _runtime_custody(home, shared=False, require_existing=require_existing)

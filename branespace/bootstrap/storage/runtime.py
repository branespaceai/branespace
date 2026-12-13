"""Same-user personal process custody intersecting explicit offline maintenance."""

import os
import stat
import threading
from contextlib import ExitStack, contextmanager
from pathlib import Path

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

RUNTIME_LOCK_FILENAME = "core-runtime.lock"
RUNTIME_ADMISSION_FILENAME = "core-runtime-admission.lock"
_MAINTENANCE_KEY = object()


class StorageMaintenanceCustody:
    """Live same-thread proof of the existing exclusive home runtime gate."""

    def __init__(self, home: Path, *, _key, _native=None, _windows=None):
        if _key is not _MAINTENANCE_KEY:
            raise CoreStorageUnavailable("Core maintenance custody is unavailable.")
        self._home = home
        self._owner = (os.getpid(), threading.get_ident())
        self._active = True
        self._native = _native
        self._windows = _windows

    def require(self, home: Path) -> None:
        if (
            not self._active
            or self._home != home
            or self._owner != (os.getpid(), threading.get_ident())
        ):
            raise CoreStorageUnavailable("Core maintenance custody is unavailable.")
        if self._native is not None:
            _require_native_maintenance(home, *self._native)
        if self._windows is not None:
            self._windows.require()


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

    @contextmanager
    def maintenance_after_settlement(self):
        """Borrow exclusive custody after the native owner settles every child.

        The caller proves settlement and admits the exact operation. A failed
        operation retains exclusive custody until this runtime owner closes;
        it never resumes normal startup or repeats the operation implicitly.
        """
        directory, descriptor = self.duplicate_native_update_handles()
        try:
            with borrow_native_storage_maintenance(
                self._home, directory=directory, descriptor=descriptor
            ) as custody:
                yield custody
            self._resume_after_native_update()
        finally:
            os.close(descriptor)
            os.close(directory)

    def _resume_after_native_update(self):
        """Return settled exclusive custody to runtime without an admission gap."""
        import fcntl

        if (
            not self._exclusive
            or not self._active
            or self._owner != (os.getpid(), threading.get_ident())
        ):
            raise CoreStorageUnavailable("Core native runtime custody is unavailable.")
        _require_named_gate(self._directory, self._admission, RUNTIME_ADMISSION_FILENAME)
        fcntl.flock(self._admission, fcntl.LOCK_EX | fcntl.LOCK_NB)
        release_admission = True
        try:
            _require_named_gate(self._directory, self._admission, RUNTIME_ADMISSION_FILENAME)
            _require_native_maintenance(self._home, self._directory, self._descriptor)
            try:
                # Downward flock conversion is not assumed atomic either.
                # New runtimes and maintenance cannot pass the admission gate.
                fcntl.flock(self._descriptor, fcntl.LOCK_SH | fcntl.LOCK_NB)
                _require_named_gate(self._directory, self._descriptor, RUNTIME_LOCK_FILENAME)
                _require_directory(self._home, self._directory)
            except BaseException:
                release_admission = False
                self._active = False
                fcntl.flock(self._descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self._active = True
                release_admission = True
                raise
            self._exclusive = False
        finally:
            if release_admission:
                fcntl.flock(self._admission, fcntl.LOCK_UN)


def require_storage_maintenance(custody: StorageMaintenanceCustody, home: Path) -> None:
    if type(custody) is not StorageMaintenanceCustody:
        raise CoreStorageUnavailable("Core maintenance custody is unavailable.")
    custody.require(home)


def _require_native_maintenance(home, directory, descriptor):
    """Prove existing exclusive custody without converting a shared lock."""
    import fcntl

    try:
        _require_directory(home, directory)
        _require_named_gate(directory, descriptor, RUNTIME_LOCK_FILENAME)
        probe = _open_gate(directory, RUNTIME_LOCK_FILENAME, True)
        try:
            try:
                fcntl.flock(probe, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                # Some exclusive holder exists. Reasserting on the inherited
                # description proves it is ours, not an unrelated open handle.
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            else:
                raise CoreStorageUnavailable("Inherited storage custody is not exclusive.")
        finally:
            os.close(probe)
        _require_named_gate(directory, descriptor, RUNTIME_LOCK_FILENAME)
        _require_directory(home, directory)
    except OSError as error:
        raise CoreStorageUnavailable("Inherited storage custody is unavailable.") from error


@contextmanager
def borrow_native_storage_maintenance(home: Path, *, directory: int, descriptor: int):
    """Use inherited exclusive custody for one trusted native-owner operation.

    Candidate authentication and the exact update plan belong to the native
    caller. This is no browser/plugin entrypoint and creates no lock or store.
    Inputs remain caller-owned; this scope owns duplicates and never unlocks
    their shared open-file description. Its maintenance token expires on exit.
    """
    if (
        os.name != "posix"
        or os.getuid() == 0
        or os.getuid() != os.geteuid()
        or os.getgid() != os.getegid()
        or not isinstance(home, Path)
        or not home.is_absolute()
        or any(
            type(value) is not int or not 3 <= value <= 2**31 - 1
            for value in (directory, descriptor)
        )
        or directory == descriptor
    ):
        raise CoreStorageUnavailable("Native maintenance requires exact OS-user custody.")
    owned = []
    custody = None
    try:
        if home.resolve(strict=True) != home:
            raise CoreStorageUnavailable("Native maintenance requires a canonical home.")
        for value in (directory, descriptor):
            duplicate = os.dup(value)
            owned.append(duplicate)
            os.set_inheritable(duplicate, False)
        _require_native_maintenance(home, *owned)
        custody = StorageMaintenanceCustody(home, _key=_MAINTENANCE_KEY, _native=tuple(owned))
        yield custody
    except OSError as error:
        if custody is not None:
            raise
        raise CoreStorageUnavailable("Native maintenance descriptors are unavailable.") from error
    finally:
        if custody is not None:
            custody._active = False
        for value in reversed(owned):
            os.close(value)


@contextmanager
def resume_native_storage_runtime(home: Path, *, directory: int, descriptor: int):
    """Adopt a completed native update's exclusive gate for normal runtime.

    The caller first confirms the old holder retired and finishes maintenance.
    This scope owns duplicates; conversion changes their shared open-file
    description. Closing the scope never explicitly unlocks a caller's copy.
    """
    owned = []
    custody = None
    admitted = False
    try:
        with borrow_native_storage_maintenance(home, directory=directory, descriptor=descriptor):
            for value in (directory, descriptor):
                duplicate = os.dup(value)
                owned.append(duplicate)
                os.set_inheritable(duplicate, False)
            admission = _open_gate(owned[0], RUNTIME_ADMISSION_FILENAME, True)
            owned.append(admission)
            custody = StorageRuntimeCustody(home, *owned, _key=_MAINTENANCE_KEY)
            custody._exclusive = True
        custody._resume_after_native_update()
        admitted = True
        yield custody
    except OSError as error:
        if admitted:
            raise
        raise CoreStorageUnavailable("Native runtime admission is unavailable.") from error
    finally:
        if custody is not None:
            custody._active = False
        for value in reversed(owned):
            os.close(value)


def _require_directory(home, directory):
    home_status = home.lstat()
    opened, named = os.fstat(directory), (home / "config").lstat()
    if (
        not stat.S_ISDIR(home_status.st_mode)
        or not stat.S_ISDIR(opened.st_mode)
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


class WindowsStorageTransfer:
    """Keep admissions closed while an exact updater waits for old runtime exit.

    Windows byte-range locks remain with their acquiring process. This object
    retains the separate admission gate, then acquires its own exclusive storage
    lock after the old runtime releases it. It grants no shutdown, database
    mutation or application replacement; those belong to the caller's bound plan.
    """

    def __init__(self, home, admission, *, _key, admission_gate=None):
        if _key is not _MAINTENANCE_KEY:
            raise CoreStorageUnavailable("Windows storage transfer is unavailable.")
        self._home, self._admission = home, admission
        self._admission_gate, self._runtime = admission_gate, None
        self._owner = (os.getpid(), threading.get_ident())
        self._stack = ExitStack()
        self._state, self._maintenance = "reserved", None

    def _require(self, state):
        if self._state != state or self._owner != (os.getpid(), threading.get_ident()):
            raise CoreStorageUnavailable("Windows storage transfer is unavailable.")
        self._admission.require()

    def require_reserved(self, home):
        """Require the same live admission reservation before receiving resources."""
        if home != self._home:
            raise CoreStorageUnavailable("Windows storage transfer is unavailable.")
        self._require("reserved")

    def claim(self):
        """One acquisition after confirmed settlement; failure retains admission."""
        from branespace.bootstrap.windows.custody import locked_directory

        self._require("reserved")
        self._state = "claiming"
        retained = self._stack.enter_context(
            locked_directory(self._home / "config", filename=RUNTIME_LOCK_FILENAME, exclusive=True)
        )
        self._admission.require()
        self._maintenance = StorageMaintenanceCustody(
            self._home, _key=_MAINTENANCE_KEY, _windows=retained
        )
        self._state = "claimed"
        return self._maintenance

    def offer_runtime(self):
        """Let a replacement reserve admission while retaining exclusive storage.

        The app coordinator separately verifies the receiving service and its
        exact update. This method grants no startup, release or database action.
        """
        self._require("claimed")
        if self._admission_gate is None:
            raise CoreStorageUnavailable("Windows runtime handoff is unavailable.")
        self._maintenance.require(self._home)
        self._state = "offering"
        self._admission_gate.close()
        self._state = "offered"

    def yield_runtime(self):
        """Release storage once the verified receiver has reserved admission."""
        from branespace.bootstrap.windows.custody import (
            WindowsBootstrapBusyError,
            locked_directory,
        )

        if self._state != "offered" or self._owner != (os.getpid(), threading.get_ident()):
            raise CoreStorageUnavailable("Windows runtime handoff is unavailable.")
        self._maintenance.require(self._home)
        # The caller's authenticated handshake identifies the receiver; this
        # native check additionally prevents release through an unguarded gap.
        try:
            with locked_directory(
                self._home / "config", filename=RUNTIME_ADMISSION_FILENAME, exclusive=False
            ):
                raise CoreStorageUnavailable("Windows runtime admission is not reserved.")
        except WindowsBootstrapBusyError:
            pass
        self._state = "yielding"
        self._maintenance._active = False
        self._stack.close()
        self._state = "yielded"

    def resume_runtime(self):
        """Acquire shared runtime under this receiver's exclusive admission gate."""
        from branespace.bootstrap.windows.custody import locked_directory

        self._require("reserved")
        if self._admission_gate is None:
            raise CoreStorageUnavailable("Windows runtime handoff is unavailable.")
        self._state = "resuming"
        self._runtime = self._stack.enter_context(
            locked_directory(self._home / "config", filename=RUNTIME_LOCK_FILENAME, exclusive=False)
        )
        self._admission.require()
        self._runtime.require()
        self._admission_gate.close()
        self._state = "runtime"

    def require_runtime(self, home):
        if (
            home != self._home
            or self._state != "runtime"
            or self._owner != (os.getpid(), threading.get_ident())
            or self._runtime is None
        ):
            raise CoreStorageUnavailable("Windows runtime handoff is unavailable.")
        self._runtime.require()

    def close(self):
        if self._state == "closed":
            return
        if self._owner != (os.getpid(), threading.get_ident()):
            raise CoreStorageUnavailable("Windows storage transfer is unavailable.")
        self._state = "closed"
        if self._maintenance is not None:
            self._maintenance._active = False
        self._stack.close()
        if self._admission_gate is not None:
            self._admission_gate.close()


@contextmanager
def windows_storage_transfer(home: Path):
    """Trusted same-user updater scope; never creates a home or missing gate.

    Keep this context through exclusive acquisition and selected-storage work.
    Closing it settles this process's locks, not a durable update or another
    process's custody. The native update owner separately retains uncertain work.
    """
    if os.name != "nt":
        raise CoreStorageUnavailable("Windows storage transfer requires a Windows host.")
    from branespace.bootstrap.windows.custody import locked_directory

    with ExitStack() as admission_gate:
        admission = admission_gate.enter_context(
            locked_directory(home / "config", filename=RUNTIME_ADMISSION_FILENAME, exclusive=True)
        )
        transfer = WindowsStorageTransfer(
            home, admission, _key=_MAINTENANCE_KEY, admission_gate=admission_gate
        )
        try:
            yield transfer
        finally:
            transfer.close()


@contextmanager
def _windows_runtime_custody(home, *, shared, require_existing):
    from branespace.bootstrap.windows.custody import locked_directory

    custody = None
    with ExitStack() as retained:
        # Every new runtime and maintenance operation passes this gate. Release
        # shared admission only after its ordinary runtime lock is acquired.
        with locked_directory(
            home / "config",
            filename=RUNTIME_ADMISSION_FILENAME,
            exclusive=False,
            create=not require_existing,
        ) as admission:
            directory = retained.enter_context(
                locked_directory(
                    home / "config",
                    filename=RUNTIME_LOCK_FILENAME,
                    exclusive=not shared,
                    create=not require_existing,
                )
            )
            admission.require()
        if not shared:
            custody = StorageMaintenanceCustody(home, _key=_MAINTENANCE_KEY, _windows=directory)
        try:
            yield custody
        finally:
            if custody is not None:
                custody._active = False


@contextmanager
def _runtime_custody(home: Path, *, shared: bool, require_existing: bool = False):
    if os.name == "nt":
        with _windows_runtime_custody(
            home, shared=shared, require_existing=require_existing
        ) as custody:
            yield custody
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
            else StorageMaintenanceCustody(
                home, _key=_MAINTENANCE_KEY, _native=(directory, descriptor)
            )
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

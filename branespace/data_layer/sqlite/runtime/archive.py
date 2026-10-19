"""SQLite's native backup API, private archive custody and inert verification."""

import hashlib
import os
import sqlite3
import stat
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    connect_readonly_database,
)
from branespace.data_layer.sqlite.database.native_snapshot import file_identity, fingerprint
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.domain.substrate.storage import (
    CoreStorageFingerprint,
    CoreStorageUnavailable,
)

TOOL_VERSION = "branespace-sqlite-native-backup-v1"
_CHUNK_BYTES = 1024 * 1024


@dataclass(frozen=True, slots=True)
class NativeCoreArchive:
    fingerprint: CoreStorageFingerprint
    archive_digest: str
    size: int
    tool_version: str = TOOL_VERSION


@contextmanager
def _archive(path, *, create):
    if os.name == "nt":
        from branespace.data_layer.native_files.windows import private_database_file

        with private_database_file(path, create=create) as held:
            yield held
        return
    if os.name != "posix":
        raise CoreStorageUnavailable("Native SQLite archive custody is not qualified on this host.")
    if not isinstance(path, Path) or not path.is_absolute() or path.parent.resolve() != path.parent:
        raise CoreStorageUnavailable("SQLite archive path must be canonical and absolute.")
    directory = descriptor = None
    try:
        directory = os.open(
            path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        )
        parent = os.fstat(directory)
        if parent.st_uid != os.getuid() or stat.S_IMODE(parent.st_mode) != 0o700:
            raise CoreStorageUnavailable("SQLite archive directory must be private.")
        flags = (
            os.O_NOFOLLOW
            | os.O_CLOEXEC
            | os.O_NONBLOCK
            | (os.O_RDWR | os.O_CREAT | os.O_EXCL if create else os.O_RDONLY)
        )
        descriptor = os.open(path.name, flags, 0o600, dir_fd=directory)
        initial = os.fstat(descriptor)
        if initial.st_uid != os.getuid() or stat.S_IMODE(initial.st_mode) != 0o600:
            raise CoreStorageUnavailable("SQLite archive file must be private.")
        identity = initial.st_dev, initial.st_ino, initial.st_mode

        def require_held():
            current = os.fstat(descriptor)
            at_name = os.stat(path.name, dir_fd=directory, follow_symlinks=False)
            parent_at_name = path.parent.lstat()
            parent_held = os.fstat(directory)
            if (
                not stat.S_ISREG(current.st_mode)
                or current.st_nlink != 1
                or (current.st_dev, current.st_ino, current.st_mode) != identity
                or (at_name.st_dev, at_name.st_ino, at_name.st_mode) != identity
                or file_identity(path) != identity
                or (parent_at_name.st_dev, parent_at_name.st_ino) != (parent.st_dev, parent.st_ino)
                or parent_held.st_uid != os.getuid()
                or stat.S_IMODE(parent_held.st_mode) != 0o700
            ):
                raise CoreStorageUnavailable("SQLite archive custody changed.")

        require_held()
        yield descriptor, require_held
        require_held()
        if create:
            os.fsync(descriptor)
            os.fsync(directory)
    finally:
        if descriptor is not None:
            os.close(descriptor)
        if directory is not None:
            os.close(directory)


def _digest(descriptor, *, require_active):
    os.lseek(descriptor, 0, os.SEEK_SET)
    digest, size = hashlib.sha256(), 0
    before = os.fstat(descriptor)
    while True:
        require_active()
        chunk = os.read(descriptor, _CHUNK_BYTES)
        if not chunk:
            break
        digest.update(chunk)
        size += len(chunk)
    after = os.fstat(descriptor)
    if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
        after.st_size,
        after.st_mtime_ns,
        after.st_ctime_ns,
    ) or size != after.st_size:
        raise CoreStorageUnavailable("SQLite archive changed during verification.")
    return digest.hexdigest(), size


def _inspect(path, revision, history, *, require_active):
    with (
        closing(connect_readonly_database(path, busy_timeout_ms=0)) as connection,
        sqlite_read_snapshot(connection),
    ):
        connection.set_progress_handler(lambda: (require_active(), 0)[1], 1000)
        try:
            return fingerprint(connection, revision, history, require_active=require_active)
        finally:
            connection.set_progress_handler(None, 0)


def export_core(snapshot, archive_path, *, native_tool_directory=None):
    """Export an excluded, coherent database; no shell utility or whole-file buffer."""
    if native_tool_directory is not None:
        raise CoreStorageUnavailable(
            "SQLite native backup uses the admitted Python SQLite runtime."
        )
    snapshot.require_active()
    expected = snapshot.fingerprint()
    try:
        with _archive(archive_path, create=True) as (descriptor, require_held):

            def require_active():
                snapshot.require_active()
                require_held()

            with closing(connect_existing_database(archive_path, busy_timeout_ms=0)) as target:
                require_active()
                # This read connection is separate from the BEGIN IMMEDIATE
                # control connection: readers work while competing writers wait.
                snapshot._connection.backup(
                    target, pages=128, progress=lambda *_: require_active(), sleep=0
                )
                require_active()
            before = os.fstat(descriptor)
            actual = _inspect(
                archive_path, snapshot.revision, snapshot.history, require_active=require_active
            )
            if actual != expected:
                raise CoreStorageUnavailable("SQLite native copy differs from its source snapshot.")
            digest, size = _digest(descriptor, require_active=require_active)
            after = os.fstat(descriptor)
            if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                after.st_size,
                after.st_mtime_ns,
                after.st_ctime_ns,
            ):
                raise CoreStorageUnavailable("SQLite archive changed after native copy.")
            result = NativeCoreArchive(actual, digest, size)
        snapshot.require_active()
        return result
    except sqlite3.Error, OSError:
        raise CoreStorageUnavailable("SQLite native export could not be confirmed.") from None


def verify_core_archive(path, expected, revision, *, require_active):
    """Read back the native artifact without replacement, adoption or plugin loading."""
    if type(expected) is not NativeCoreArchive or expected.tool_version != TOOL_VERSION:
        raise CoreStorageUnavailable("SQLite archive format is unsupported.")
    try:
        with _archive(path, create=False) as (descriptor, require_held):

            def check():
                require_active()
                require_held()

            before = _digest(descriptor, require_active=check)
            if before != (expected.archive_digest, expected.size):
                raise CoreStorageUnavailable(
                    "SQLite archive bytes differ from the captured digest."
                )
            actual = _inspect(path, revision, expected.fingerprint.history, require_active=check)
            if (
                actual != expected.fingerprint
                or _digest(descriptor, require_active=check) != before
            ):
                raise CoreStorageUnavailable(
                    "SQLite archive contents differ from the captured snapshot."
                )
            check()
            return actual
    except sqlite3.Error, OSError:
        raise CoreStorageUnavailable("SQLite native archive verification failed.") from None

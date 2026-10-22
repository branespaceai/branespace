"""Native SQLite replacement and history publication under personal host custody."""

import os
import sqlite3
import stat
import time
from contextlib import closing, contextmanager
from threading import get_ident

from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationSession,
)
from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.data_layer.sqlite.database.native_snapshot import (
    file_identity,
    require_catalog,
)
from branespace.data_layer.sqlite.database.native_snapshot import (
    fingerprint as sqlite_fingerprint,
)
from branespace.data_layer.sqlite.runtime.archive import (
    TOOL_VERSION,
    NativeCoreArchive,
    _archive,
    _digest,
    verify_core_archive,
)
from branespace.data_layer.sqlite.runtime.exclusions import current_exclusions, publish_exclusions
from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryReader, SQLiteHistoryStore
from branespace.data_layer.sqlite.runtime.provider_selection import (
    _require_personal_namespace,
    migration_manifest_digest,
    require_selected_revision,
)
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreHistoryTransition,
    CoreStorageFingerprint,
    CoreStorageRecovery,
    CoreStorageRevision,
    CoreStorageUnavailable,
)


@contextmanager
def _target(path):
    """Hold the existing database inside its private data directory.

    Core database creation permits owner-writable 0644 files under a 0700
    directory. Archive outputs have their separate, stricter 0600 file policy.
    """
    if os.name == "nt":
        from branespace.data_layer.native_files.windows import private_database_file

        with private_database_file(path, writable=True) as held:
            yield held
        return
    directory = descriptor = None
    try:
        identity = file_identity(path)
        directory = os.open(
            path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        )
        parent = os.fstat(directory)
        descriptor = os.open(
            path.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=directory
        )

        def require_held():
            current, parent_held = os.fstat(descriptor), os.fstat(directory)
            at_name, parent_named = path.lstat(), path.parent.lstat()
            if (
                (current.st_dev, current.st_ino, current.st_mode) != identity
                or (at_name.st_dev, at_name.st_ino, at_name.st_mode) != identity
                or file_identity(path) != identity
                or current.st_uid != os.getuid()
                or current.st_nlink != 1
                or stat.S_IMODE(current.st_mode) & 0o022
                or (parent_named.st_dev, parent_named.st_ino) != (parent.st_dev, parent.st_ino)
                or parent_held.st_uid != os.getuid()
                or stat.S_IMODE(parent_held.st_mode) != 0o700
            ):
                raise CoreStorageUnavailable("SQLite restoration target custody changed.")

        require_held()
        yield descriptor, require_held
        require_held()
    except OSError:
        raise CoreStorageUnavailable("SQLite restoration target custody is unavailable.") from None
    finally:
        if descriptor is not None:
            os.close(descriptor)
        if directory is not None:
            os.close(directory)


def _selection(connection, revision, history):
    _require_personal_namespace(connection, expected_history=history)
    require_selected_revision(
        connection, revision, migration_digest=migration_manifest_digest(), expected_history=history
    )
    require_catalog(connection)


class SQLitePersonalCoreRestoration:
    def __init__(self, path, revision):
        self._path, self._revision = path, revision

    def recovery_plan(self, *, source_revision, fingerprint):
        if (
            type(source_revision) is not CoreStorageRevision
            or type(fingerprint) is not CoreStorageFingerprint
            or source_revision.identity != self._revision.identity
            or fingerprint.history.identity != self._revision.identity
            or fingerprint.migration_digest != migration_manifest_digest()
        ):
            raise CoreStorageUnavailable("SQLite recovery has no supported unchanged-schema route.")
        if source_revision == self._revision:
            return None
        return CoreStorageRecovery(
            source_revision, self._revision, fingerprint.digest, fingerprint.migration_digest
        )

    def _recovery(self, recovery, fingerprint=None):
        if recovery is None:
            return self._revision
        if (
            type(recovery) is not CoreStorageRecovery
            or recovery.target != self._revision
            or recovery.migration_digest != migration_manifest_digest()
            or fingerprint is not None
            and self.recovery_plan(source_revision=recovery.source, fingerprint=fingerprint)
            != recovery
        ):
            raise CoreStorageUnavailable("SQLite forward recovery differs from its fixed route.")
        return recovery.source

    def verify_backup(
        self,
        *,
        native_tool_directory,
        archive_path,
        archive_digest,
        fingerprint,
        tool_version,
        recovery=None,
    ):
        revision = self._recovery(recovery, fingerprint)
        if native_tool_directory is not None or tool_version != TOOL_VERSION:
            raise CoreStorageUnavailable("SQLite replacement archive identity is unsupported.")
        deadline = time.monotonic() + 300
        with _archive(archive_path, create=False) as (descriptor, require_held):

            def check():
                require_held()
                if time.monotonic() >= deadline:
                    raise CoreStorageUnavailable(
                        "SQLite archive verification exceeded its time budget."
                    )

            return verify_core_archive(
                archive_path,
                NativeCoreArchive(fingerprint, archive_digest, os.fstat(descriptor).st_size),
                revision,
                require_active=check,
            )

    def current_history(self, *, transition=None):
        with (
            _target(self._path) as (_, require_held),
            closing(connect_readonly_database(self._path, busy_timeout_ms=0)) as connection,
            sqlite_read_snapshot(connection),
        ):
            transactions = SQLiteUnitOfWork(connection)
            history = SQLiteHistoryReader(connection, transactions).current()
            revision = self._revision
            if transition is not None and history.transition_digest != transition.digest:
                revision = self._recovery(transition.recovery)
            _selection(connection, revision, history)
            require_held()
            return history

    def verify_publication(self, admission, retention):
        with (
            _target(self._path) as (_, require_held),
            closing(connect_readonly_database(self._path, busy_timeout_ms=0)) as connection,
            sqlite_read_snapshot(connection),
        ):
            transactions = SQLiteUnitOfWork(connection)
            _selection(connection, self._revision, admission)
            if current_exclusions(connection, transactions) != retention.exclusions:
                raise CoreStorageUnavailable("Personal restoration exclusions differ from review.")
            require_held()

    @contextmanager
    def restoration(self, *, expected_fingerprint, transition):
        if type(expected_fingerprint) is not CoreStorageFingerprint:
            raise CoreStorageUnavailable("Personal restoration requires an exact current snapshot.")
        expected_history = expected_fingerprint.history
        if (
            type(expected_history) is not CoreHistoryAdmission
            or type(transition) is not CoreHistoryTransition
            or transition.identity != self._revision.identity
            or expected_history.identity != transition.identity
            or expected_history.history_id
            not in {transition.departed_history_id, transition.backup_history_id}
            or (expected_history.anchor_id, expected_history.anchor_digest)
            != (transition.anchor_id, transition.anchor_digest)
            or transition.departed_generation != 0
        ):
            raise CoreStorageUnavailable("Personal restoration requires its exact fixed intent.")
        source_revision = self._recovery(transition.recovery)
        revision = (
            source_revision
            if expected_fingerprint.digest == transition.fingerprint_digest
            else self._revision
        )
        try:
            with (
                _target(self._path) as (descriptor, require_held),
                closing(
                    sqlite3.connect(
                        self._path.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=0
                    )
                ) as connection,
            ):
                connection.row_factory = sqlite3.Row
                connection.execute("PRAGMA foreign_keys=ON")
                if connection.execute("PRAGMA journal_mode").fetchone()[0].lower() != "delete":
                    raise CoreStorageUnavailable("SQLite restoration requires DELETE journal mode.")
                if connection.execute("PRAGMA locking_mode=EXCLUSIVE").fetchone()[0] != "exclusive":
                    raise CoreStorageUnavailable("SQLite restoration exclusion is unavailable.")
                connection.execute("BEGIN EXCLUSIVE")
                _selection(connection, revision, expected_history)
                if (
                    sqlite_fingerprint(
                        connection, revision, expected_history, require_active=require_held
                    )
                    != expected_fingerprint
                ):
                    raise CoreStorageUnavailable(
                        "Personal database changed after restore preparation."
                    )
                connection.execute("COMMIT")
                # Exclusive locking mode retains the native file lock across
                # commits, including the native backup API's replacement commit.
                lease = SQLitePersonalRestoreLease(
                    connection, self._revision, expected_history, transition, require_held
                )
                try:
                    yield lease
                    lease.require_active()
                    os.fsync(descriptor)
                finally:
                    lease._closed = True
        except sqlite3.Error, OSError:
            raise CoreStorageUnavailable("SQLite restoration could not be confirmed.") from None


class SQLitePersonalRestoreLease:
    def __init__(self, connection, revision, history, transition, require_held):
        self._connection, self._revision, self._history = connection, revision, history
        self._transition, self._require_held = transition, require_held
        self._source_revision = (
            revision if transition.recovery is None else transition.recovery.source
        )
        self._thread, self._deadline = get_ident(), time.monotonic() + 300
        self._closed, self._unknown, self._confirmed = False, False, None

    def _custody(self):
        # No destination SQL may run from a native backup progress callback.
        if self._closed or self._unknown or self._thread != get_ident():
            raise CoreStorageUnavailable("SQLite restoration custody is unavailable.")
        if time.monotonic() >= self._deadline:
            raise CoreStorageUnavailable("SQLite restoration exceeded its current time budget.")
        self._require_held()

    def require_active(self):
        self._custody()
        if self._connection.execute("PRAGMA locking_mode").fetchone()[0] != "exclusive":
            raise CoreStorageUnavailable("SQLite restoration lost native exclusion.")

    def _require_fingerprint(self, expected):
        if (
            type(expected) is not CoreStorageFingerprint
            or expected.digest != self._transition.fingerprint_digest
            or expected.history.identity != self._transition.identity
            or expected.history.history_id != self._transition.backup_history_id
            or (expected.event_id, expected.event_sequence)
            != (self._transition.backup_event_id, self._transition.backup_event_sequence)
        ):
            raise CoreStorageUnavailable("SQLite replacement differs from its exact backup intent.")

    @contextmanager
    def prepare_replacement(
        self, *, native_tool_directory, archive_path, archive_digest, fingerprint, tool_version
    ):
        self.require_active()
        self._require_fingerprint(fingerprint)
        if (
            native_tool_directory is not None
            or tool_version != TOOL_VERSION
            or archive_digest != self._transition.backup_digest
        ):
            raise CoreStorageUnavailable("SQLite replacement archive identity is unsupported.")
        with (
            _archive(archive_path, create=False) as (descriptor, require_held),
            closing(connect_readonly_database(archive_path, busy_timeout_ms=0)) as source,
            sqlite_read_snapshot(source),
        ):

            def check():
                self._custody()
                require_held()

            if _digest(descriptor, require_active=check)[0] != archive_digest:
                raise CoreStorageUnavailable("SQLite replacement archive bytes changed.")
            actual = sqlite_fingerprint(
                source, self._source_revision, fingerprint.history, require_active=check
            )
            if actual != fingerprint:
                raise CoreStorageUnavailable("SQLite replacement archive contents changed.")
            prepared = _PreparedReplacement(self, source, descriptor, check, archive_digest, actual)
            try:
                yield prepared
                check()
            finally:
                prepared._closed = True

    def confirm_replacement(self, expected):
        self.require_active()
        self._require_fingerprint(expected)
        with sqlite_read_snapshot(self._connection):
            actual = sqlite_fingerprint(
                self._connection,
                self._source_revision,
                expected.history,
                require_active=self._custody,
            )
        if actual != expected:
            raise CoreStorageUnavailable("SQLite replacement does not match the fixed backup.")
        self._history, self._confirmed = expected.history, expected
        return actual

    def publish_history(self, transition, retention):
        self.require_active()
        if transition != self._transition or self._confirmed is None:
            raise CoreStorageUnavailable("SQLite history publication lacks confirmed replacement.")
        session = SQLiteConversationSession(
            self._connection,
            self._revision.identity,
            self._source_revision,
            expected_history=self._history,
        )
        try:
            with session.transactions.transaction() as scope:
                session.require_participants(scope)
                admission = SQLiteHistoryStore(self._connection, session.transactions).publish(
                    transition, scope=scope
                )
                session._expected_history = admission
                session._expected_revision = self._revision
                publish_exclusions(session, scope, transition=transition, retention=retention)
                session.require_participants(scope)
                self.require_active()
            self._history = admission
            return admission
        except BaseException:
            self._unknown = True
            raise


class _PreparedReplacement:
    def __init__(self, lease, source, descriptor, check, digest, expected):
        self._lease, self._source, self._descriptor = lease, source, descriptor
        self._check, self._digest, self._expected = check, digest, expected
        self._closed, self._entered = False, False

    def replace(self):
        if self._closed or self._entered:
            raise CoreStorageUnavailable("SQLite replacement cannot be dispatched twice.")
        self._lease.require_active()
        self._check()
        if _digest(self._descriptor, require_active=self._check)[0] != self._digest:
            raise CoreStorageUnavailable("SQLite replacement archive changed before dispatch.")
        self._entered = True
        try:
            self._source.backup(
                self._lease._connection,
                pages=128,
                progress=lambda *_: self._check(),
                sleep=0,
            )
            self._check()
            if _digest(self._descriptor, require_active=self._check)[0] != self._digest:
                raise CoreStorageUnavailable("SQLite archive changed during replacement.")
            return self._lease.confirm_replacement(self._expected)
        except BaseException:
            self._lease._unknown = True
            raise

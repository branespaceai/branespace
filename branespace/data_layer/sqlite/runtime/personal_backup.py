"""Selected personal SQLite backup through the infrastructure capture contract."""

import sqlite3
from contextlib import closing, contextmanager

from branespace.data_layer.sqlite.database.native_snapshot import native_snapshot
from branespace.data_layer.sqlite.runtime.archive import export_core
from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryReader, SQLiteHistoryStore
from branespace.data_layer.sqlite.runtime.objects import capture_object_roster
from branespace.data_layer.sqlite.runtime.provider_selection import (
    _require_personal_namespace,
    _require_target_file,
    migration_manifest_digest,
    require_selected_revision,
)
from branespace.data_layer.sqlite.runtime.retained import capture_retained_tail
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.storage import (
    CoreAnchorEnrollment,
    CoreHistoryAdmission,
    CoreStorageUnavailable,
)
from branespace.kernel.ports.substrate.namespace import CapturedCoreBackup


class SQLitePersonalCoreBackup:
    def __init__(self, path, revision):
        self._path, self._revision = path, revision

    def enroll_anchor(self, enrollment):
        if (
            type(enrollment) is not CoreAnchorEnrollment
            or enrollment.identity != self._revision.identity
        ):
            raise CoreStorageUnavailable("Personal backup anchor belongs to another store.")
        _require_target_file(self._path)
        try:
            with closing(
                sqlite3.connect(
                    self._path.as_uri() + "?mode=rw",
                    uri=True,
                    isolation_level=None,
                    timeout=0,
                )
            ) as connection:
                connection.row_factory = sqlite3.Row
                connection.execute("PRAGMA foreign_keys=ON")
                if connection.execute("PRAGMA journal_mode").fetchone()[0].lower() != "delete":
                    raise CoreStorageUnavailable(
                        "SQLite backup enrollment requires DELETE journal mode."
                    )
                transactions = SQLiteUnitOfWork(connection)
                with transactions.transaction() as scope:
                    _require_target_file(self._path)
                    history = SQLiteHistoryReader(connection, transactions).current(scope=scope)
                    _require_personal_namespace(connection, expected_history=history)
                    require_selected_revision(
                        connection,
                        self._revision,
                        migration_digest=migration_manifest_digest(),
                        expected_history=history,
                    )
                    return SQLiteHistoryStore(connection, transactions).enroll_anchor(
                        enrollment, scope=scope
                    )
        except sqlite3.Error, OSError:
            raise CoreStorageUnavailable(
                "SQLite backup enrollment could not be confirmed."
            ) from None

    @contextmanager
    def capture(self, *, expected_history, native_tool_directory, archive_path, boundary=None):
        if (
            type(expected_history) is not CoreHistoryAdmission
            or expected_history.identity != self._revision.identity
            or expected_history.anchor_id is None
        ):
            raise CoreStorageUnavailable("Personal backup requires its exact enrolled history.")
        with native_snapshot(self._path, self._revision, expected_history) as snapshot:
            artifact = export_core(
                snapshot, archive_path, native_tool_directory=native_tool_directory
            )
            fingerprint = artifact.fingerprint
            history, event, sequence = boundary or (
                fingerprint.history.history_id,
                fingerprint.event_id,
                fingerprint.event_sequence,
            )
            retention = capture_retained_tail(
                snapshot,
                backup_history_id=history,
                backup_event_id=event,
                backup_event_sequence=sequence,
            )
            yield CapturedCoreBackup(
                fingerprint,
                artifact.archive_digest,
                artifact.tool_version,
                retention,
                capture_object_roster(snapshot),
            )
            snapshot.require_active()

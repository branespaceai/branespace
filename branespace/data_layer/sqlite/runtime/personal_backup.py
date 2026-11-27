"""Selected personal SQLite backup through the infrastructure capture contract."""

import sqlite3
from contextlib import closing, contextmanager

from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.data_layer.sqlite.database.native_snapshot import native_snapshot, require_catalog
from branespace.data_layer.sqlite.database.recovery_catalog import forward_recovery_catalog
from branespace.data_layer.sqlite.runtime.archive import export_core
from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryReader, SQLiteHistoryStore
from branespace.data_layer.sqlite.runtime.objects import capture_object_roster
from branespace.data_layer.sqlite.runtime.provider_selection import (
    _require_personal_namespace,
    _require_target_file,
    inspect_personal_maintenance,
    migration_manifest_digest,
    require_selected_revision,
)
from branespace.data_layer.sqlite.runtime.retained import capture_retained_tail
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.storage import (
    CoreAnchorEnrollment,
    CoreHistoryAdmission,
    CoreStorageUnavailable,
)
from branespace.kernel.ports.substrate.namespace import CapturedCoreBackup
from branespace.plugin_api.infrastructure.maintenance_v1 import CoreStorageMaintenanceScope


def backup_for_update(path, revision, scope, *, expected_history=None):
    """Use trusted historical SQL definitions to capture the still-installed schema.

    This is read-only inspection, not candidate admission or schema maintenance.
    The ordinary backup port continues to require its current selected revision.
    """
    if type(scope) is not CoreStorageMaintenanceScope or scope.after != revision:
        raise CoreStorageUnavailable("Update backup differs from its candidate revision.")
    scope.require_compatible_forward()
    if not scope.database_backup_required:
        raise CoreStorageUnavailable("Update backup requires pending reviewed schema work.")
    if (
        inspect_personal_maintenance(
            path, scope.before, revision, expected_history=expected_history
        )
        != scope
    ):
        raise CoreStorageUnavailable("Update backup scope changed before capture.")
    catalog = forward_recovery_catalog(scope.applied_migration_digest)
    if catalog.target_digest != scope.migration_digest or catalog.transformations != scope.pending:
        raise CoreStorageUnavailable("Update backup differs from its declared recovery route.")
    # A pending intent is not proof that DDL never began. Inspect actual native
    # schema as well as migration receipts before any normal admission or repair.
    with closing(connect_readonly_database(path)) as connection, sqlite_read_snapshot(connection):
        require_selected_revision(
            connection,
            scope.before,
            migration_digest=catalog.source_digest,
            expected_history=expected_history,
        )
        require_catalog(connection, migrations=catalog.source)
    return SQLitePersonalCoreBackup(path, scope.before, migrations=catalog.source)


class SQLitePersonalCoreBackup:
    def __init__(self, path, revision, *, migrations=None):
        self._path, self._revision, self._migrations = path, revision, migrations

    def enroll_anchor(self, enrollment):
        from branespace.data_layer.common.transactions.connections import (
            fence_local_storage_mutation,
        )

        with fence_local_storage_mutation(self._revision.identity):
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
                            migration_digest=migration_manifest_digest(self._migrations),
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
        with native_snapshot(
            self._path, self._revision, expected_history, migrations=self._migrations
        ) as snapshot:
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

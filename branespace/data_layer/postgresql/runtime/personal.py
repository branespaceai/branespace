"""Independent Core bootstrap and forward maintenance under trusted home custody."""

from contextlib import contextmanager

from branespace.data_layer.postgresql.database.catalog import require_catalog
from branespace.data_layer.postgresql.database.connection import open_connection
from branespace.data_layer.postgresql.database.migrations import (
    forward_recovery_catalog,
    load_migrations,
    require_migration_history,
)
from branespace.data_layer.postgresql.database.schema import (
    _initialization_lock,
    inspect_core_identity,
)
from branespace.data_layer.postgresql.runtime.history import (
    _require_history_admission,
    inspect_current_history,
)
from branespace.data_layer.postgresql.runtime.initialization import PostgreSQLCoreStorageBootstrap
from branespace.data_layer.postgresql.runtime.privileges import (
    grant_runtime_access,
    require_maintenance_privileges,
    require_runtime_privileges,
)
from branespace.data_layer.postgresql.runtime.provider_selection import (
    _maintain_selection,
    require_selected_revision,
    require_session_admission,
)
from branespace.data_layer.postgresql.transactions.unit_of_work import postgresql_read_snapshot
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.plugin_api.infrastructure.maintenance_v1 import (
    CoreStorageMaintenanceScope,
    CoreStorageMigration,
    require_maintenance_transition,
)

# Only explicitly reviewed, exact native migration identities belong here.
# An undeclared future migration requires recovery review before a normal update.
APPROVED_NORMAL_UPDATE_MIGRATIONS: tuple[CoreStorageMigration, ...] = ()


def _require_personal_namespace(connection):
    if connection.execute("SELECT to_regclass('managed_namespace_history') AS name").fetchone()[
        "name"
    ]:
        raise CoreStorageUnavailable(
            "Managed Core requires its explicit namespace drain and barrier."
        )


class PostgreSQLPersonalCoreStorageBootstrap:
    def __init__(self, operator, runtime, *, expected_history=None):
        self._operator, self._runtime = operator, runtime
        self._history = expected_history

    def _require_history(self, connection, identity):
        _require_history_admission(
            inspect_current_history(connection, expected_store_id=identity.store_id), self._history
        )

    def initialize(self, identity):
        with open_connection(self._operator, namespace_required=False) as connection:
            _require_personal_namespace(connection)
        applied = PostgreSQLCoreStorageBootstrap(self._operator).initialize(identity)
        self._provision_runtime(identity)
        return applied

    def _provision_runtime(self, identity):
        with (
            open_connection(self._operator) as connection,
            _initialization_lock(connection, self._operator.namespace),
        ):
            _require_personal_namespace(connection)
            if inspect_core_identity(connection, expected_store_id=identity.store_id) != identity:
                raise CoreStorageUnavailable("PostgreSQL maintenance identity differs.")
            grant_runtime_access(connection, self._runtime)

    def require_ready(self, identity):
        PostgreSQLCoreStorageBootstrap(self._runtime).require_ready(identity)
        with (
            open_connection(self._runtime, readonly=True) as connection,
            postgresql_read_snapshot(connection),
        ):
            _require_personal_namespace(connection)
            require_runtime_privileges(connection, self._runtime)

    def require_revision(self, revision):
        with (
            open_connection(self._runtime, readonly=True) as connection,
            postgresql_read_snapshot(connection),
        ):
            _require_personal_namespace(connection)
            require_session_admission(
                connection,
                expected_store_id=revision.identity.store_id,
                expected_revision=revision,
                expected_history=self._history,
            )

    def require_maintenance_target(self, identity):
        with (
            open_connection(self._operator, readonly=True) as connection,
            postgresql_read_snapshot(connection),
        ):
            _require_personal_namespace(connection)
            self._require_history(connection, identity)
            if inspect_core_identity(connection, expected_store_id=identity.store_id) != identity:
                raise CoreStorageUnavailable("PostgreSQL maintenance identity differs.")
            require_migration_history(connection, complete=False)

    def inspect_maintenance(self, before, after) -> CoreStorageMaintenanceScope:
        require_maintenance_transition(before, after)
        with (
            open_connection(self._operator, readonly=True) as connection,
            postgresql_read_snapshot(connection),
        ):
            _require_personal_namespace(connection)
            _require_history_admission(
                inspect_current_history(connection, expected_store_id=before.identity.store_id),
                self._history,
            )
            require_selected_revision(connection, before, current_schema=False)
            migrations = load_migrations()
            pending = require_migration_history(connection, complete=False, migrations=migrations)
            require_maintenance_privileges(connection, self._runtime)
            return CoreStorageMaintenanceScope(
                before,
                after,
                tuple(
                    CoreStorageMigration(item.version, item.name, item.checksum)
                    for item in migrations
                ),
                len(migrations) - len(pending),
                approved_forward_migrations=APPROVED_NORMAL_UPDATE_MIGRATIONS,
            )

    def maintain(self, before, after, migration_digest):
        # Supported personal processes are excluded by their common home owner.
        # This lock also serializes native initialization/maintenance; it is not
        # the managed deployment's separate drain and transaction barrier.
        from branespace.data_layer.common.transactions.connections import (
            fence_local_storage_mutation,
        )

        with fence_local_storage_mutation(before.identity):
            with (
                open_connection(self._operator) as connection,
                _initialization_lock(connection, self._operator.namespace),
            ):
                _require_personal_namespace(connection)
                self._require_history(connection, before.identity)
                require_maintenance_privileges(connection, self._runtime)
                count = _maintain_selection(
                    connection, before=before, after=after, migration_digest=migration_digest
                )
                grant_runtime_access(connection, self._runtime)
            return count


def backup_for_update(operator, runtime, revision, scope, *, expected_history=None):
    """Capture the verified original schema through the existing native backup port."""
    if type(scope) is not CoreStorageMaintenanceScope or scope.after != revision:
        raise CoreStorageUnavailable("Update backup differs from its candidate revision.")
    scope.require_compatible_forward()
    if not scope.database_backup_required:
        raise CoreStorageUnavailable("Update backup requires pending reviewed schema work.")
    bootstrap = PostgreSQLPersonalCoreStorageBootstrap(
        operator, runtime, expected_history=expected_history
    )
    if bootstrap.inspect_maintenance(scope.before, revision) != scope:
        raise CoreStorageUnavailable("Update backup scope changed before capture.")
    catalog = forward_recovery_catalog(scope.applied_migration_digest)
    if (
        catalog.target_digest != scope.migration_digest
        or catalog.declaration.transformations != scope.pending
    ):
        raise CoreStorageUnavailable("Update backup differs from its declared recovery route.")
    with (
        open_connection(operator, readonly=True) as connection,
        postgresql_read_snapshot(connection),
    ):
        require_selected_revision(connection, scope.before, migrations=catalog.source)
        require_catalog(
            connection,
            profile="personal",
            migrations=catalog.source,
            expected_profile=catalog.declaration.catalog_profile,
        )
    return PostgreSQLPersonalCoreBackup(operator, runtime, scope.before, recovery_catalog=catalog)


class PostgreSQLPersonalCoreBackup:
    """Database portion only; caller retains personal home and external anchor custody."""

    def __init__(self, operator, runtime, revision, *, recovery_catalog=None):
        self._operator, self._runtime, self._revision = operator, runtime, revision
        self._catalog = recovery_catalog
        self._migrations = None if recovery_catalog is None else recovery_catalog.source

    def enroll_anchor(self, enrollment):
        from branespace.data_layer.common.transactions.connections import (
            fence_local_storage_mutation,
        )

        with fence_local_storage_mutation(self._revision.identity):
            from branespace.data_layer.postgresql.runtime.history import PostgreSQLHistoryStore
            from branespace.data_layer.postgresql.transactions.unit_of_work import (
                PostgreSQLUnitOfWork,
            )
            from branespace.kernel.domain.substrate.storage import CoreAnchorEnrollment

            if (
                type(enrollment) is not CoreAnchorEnrollment
                or enrollment.identity != self._revision.identity
            ):
                raise CoreStorageUnavailable("Personal backup anchor belongs to another store.")
            with (
                open_connection(self._operator) as connection,
                _initialization_lock(connection, self._operator.namespace),
            ):
                _require_personal_namespace(connection)
                transactions = PostgreSQLUnitOfWork(connection)
                with transactions.transaction() as scope:
                    require_selected_revision(
                        connection, self._revision, migrations=self._migrations
                    )
                    require_maintenance_privileges(connection, self._runtime)
                    return PostgreSQLHistoryStore(connection, transactions).enroll_anchor(
                        enrollment, scope=scope
                    )

    def capture(self, *, expected_history, native_tool_directory, archive_path, boundary=None):
        return self._capture(expected_history, native_tool_directory, archive_path, boundary)

    @staticmethod
    def _tools(directory):
        from pathlib import Path

        from branespace.data_layer.postgresql.database.native_tools import PostgreSQLTools

        if not isinstance(directory, Path) or not directory.is_absolute():
            raise CoreStorageUnavailable("PostgreSQL backup requires its native tool directory.")
        return PostgreSQLTools(directory / "pg_dump", directory / "pg_restore")

    @contextmanager
    def _capture(self, expected_history, native_tool_directory, archive_path, boundary):
        from branespace.data_layer.postgresql.database.native_tools import export_core
        from branespace.data_layer.postgresql.database.object_manifest import capture_object_roster
        from branespace.data_layer.postgresql.runtime.history import PostgreSQLHistoryReader
        from branespace.data_layer.postgresql.runtime.retained import capture_retained_tail
        from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
        from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
        from branespace.kernel.ports.substrate.namespace import CapturedCoreBackup

        if (
            type(expected_history) is not CoreHistoryAdmission
            or expected_history.identity != self._revision.identity
            or expected_history.anchor_id is None
        ):
            raise CoreStorageUnavailable("Personal backup requires its exact enrolled history.")
        tools = self._tools(native_tool_directory)
        with (
            open_connection(self._operator) as control,
            _initialization_lock(control, self._operator.namespace),
            control.transaction(),
        ):
            control.execute("SET LOCAL idle_in_transaction_session_timeout = 300000")
            _require_personal_namespace(control)
            # Intersect the ordinary writer gate before observing history/catalogs.
            # No managed lifecycle table or managed membership is created here.
            row = control.execute(
                "SELECT singleton FROM core_write_serialization WHERE singleton=1 FOR UPDATE NOWAIT"
            ).fetchone()
            if row is None:
                raise CoreStorageUnavailable("Personal backup write exclusion is unavailable.")
            require_selected_revision(control, self._revision, migrations=self._migrations)
            require_maintenance_privileges(control, self._runtime)
            PostgreSQLHistoryReader(control, PostgreSQLUnitOfWork(control)).require_current(
                expected_history
            )
            # The writer row lock remains on control while the native utility
            # imports a separate coherent read-only snapshot. Hold it through yield.
            with open_connection(self._operator, readonly=True) as connection:
                lease = _PersonalCaptureLease(self, control, connection, expected_history)
                try:
                    with lease.snapshot() as snapshot:
                        artifact = export_core(
                            snapshot,
                            tools,
                            self._operator,
                            archive_path,
                            expected_archive_profile=None
                            if self._catalog is None
                            else self._catalog.declaration.archive_profile,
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
                finally:
                    lease.close()


class _PersonalCaptureLease:
    def __init__(self, owner, control, connection, history):
        from threading import get_ident

        self._namespace, self._control, self._connection = owner, control, connection
        self._history, self._thread, self._closed = history, get_ident(), False

    def _require_open(self):
        from threading import get_ident

        from psycopg.pq import TransactionStatus

        if (
            self._closed
            or self._thread != get_ident()
            or self._control.closed
            or self._connection.closed
            or self._control.info.transaction_status != TransactionStatus.INTRANS
        ):
            raise CoreStorageUnavailable("Personal backup custody is unavailable.")
        self._control.execute("SELECT 1")

    def snapshot(self):
        from branespace.data_layer.postgresql.database.snapshot import native_snapshot

        self._require_open()
        return native_snapshot(
            self,
            self._connection,
            self._history,
            self._namespace._revision,
            timeout=300,
            profile="personal",
            migrations=self._namespace._migrations,
            expected_profile=None
            if self._namespace._catalog is None
            else self._namespace._catalog.declaration.catalog_profile,
        )

    def close(self):
        self._closed = True

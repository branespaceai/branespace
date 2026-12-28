"""Personal MySQL bootstrap and maintenance under the host's independent custody."""

from contextlib import contextmanager

from branespace.data_layer.mysql.database.catalog import require_catalog
from branespace.data_layer.mysql.database.connection import open_connection
from branespace.data_layer.mysql.database.migrations import (
    TURN_COLLATION_MIGRATIONS,
    forward_recovery_catalog,
    load_migrations,
    require_migration_history,
)
from branespace.data_layer.mysql.database.schema import _initialization_lock
from branespace.data_layer.mysql.database.statements import row
from branespace.data_layer.mysql.runtime.history import (
    _require_history_admission,
    inspect_current_history,
)
from branespace.data_layer.mysql.runtime.identity import inspect_core_identity
from branespace.data_layer.mysql.runtime.privileges import (
    grant_runtime_access,
    require_maintenance_privileges,
    require_runtime_privileges,
)
from branespace.data_layer.mysql.runtime.provider import MySQLCoreStorageBootstrap
from branespace.data_layer.mysql.runtime.provider_selection import (
    _maintain_selection,
    require_selected_revision,
    require_session_admission,
)
from branespace.data_layer.mysql.transactions.connections import runtime_session
from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.infrastructure.maintenance import (
    CoreStorageMaintenanceScope,
    CoreStorageMigration,
    require_maintenance_transition,
)

# Only explicitly reviewed, exact native migration identities belong here.
# An undeclared future migration requires recovery review before a normal update.
APPROVED_NORMAL_UPDATE_MIGRATIONS = TURN_COLLATION_MIGRATIONS


def _require_personal_namespace(connection):
    present = row(
        connection,
        "SELECT 1 FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() "
        "AND TABLE_NAME='managed_namespace_history'",
    )
    if (
        present is not None
        and row(connection, "SELECT 1 FROM managed_namespace_history LIMIT 1") is not None
    ):
        raise CoreStorageUnavailable(
            "Managed Core requires its explicit namespace drain and barrier."
        )


class MySQLPersonalCoreStorageBootstrap:
    def __init__(
        self, operator, runtime, *, expected_history=None, expected_revision=None, resources=None
    ):
        self._operator, self._runtime = operator, runtime
        self._history = expected_history
        self._revision = expected_revision
        self._resources = resources

    def _require_history(self, connection, transactions, identity):
        _require_history_admission(
            inspect_current_history(connection, transactions, expected_store_id=identity.store_id),
            self._history,
        )

    def initialize(self, identity):
        with open_connection(self._operator, namespace_required=False) as connection:
            _require_personal_namespace(connection)
        applied = MySQLCoreStorageBootstrap(self._operator).initialize(identity)
        with (
            open_connection(self._operator) as connection,
            _initialization_lock(connection, self._operator.database),
        ):
            _require_personal_namespace(connection)
            if (
                inspect_core_identity(
                    connection, MySQLUnitOfWork(connection), expected_store_id=identity.store_id
                )
                != identity
            ):
                raise CoreStorageUnavailable("MySQL initialization identity differs.")
            grant_runtime_access(connection, self._runtime)
        return applied

    def require_ready(self, identity):
        MySQLCoreStorageBootstrap(
            self._runtime,
            resources=self._resources,
            expected_revision=self._revision,
            expected_history=self._history,
        ).require_ready(identity)
        with (
            runtime_session(
                self._runtime,
                resources=self._resources,
                readonly=True,
                expected_revision=self._revision,
                expected_history=self._history,
            ) as (
                connection,
                transactions,
            ),
            transactions.read_snapshot(),
        ):
            _require_personal_namespace(connection)
            require_runtime_privileges(connection, self._runtime)

    def require_revision(self, revision):
        with (
            runtime_session(
                self._runtime,
                resources=self._resources,
                readonly=True,
                expected_revision=revision,
                expected_history=self._history,
            ) as (
                connection,
                transactions,
            ),
            transactions.read_snapshot(),
        ):
            _require_personal_namespace(connection)
            require_session_admission(
                connection,
                expected_store_id=revision.identity.store_id,
                expected_revision=revision,
                expected_history=self._history,
                transactions=transactions,
            )

    def require_maintenance_target(self, identity):
        with open_connection(self._operator, maintenance=True) as connection:
            transactions = MySQLUnitOfWork(connection, readonly=True)
            with transactions.read_snapshot():
                _require_personal_namespace(connection)
                self._require_history(connection, transactions, identity)
                if (
                    inspect_core_identity(
                        connection, transactions, expected_store_id=identity.store_id
                    )
                    != identity
                ):
                    raise CoreStorageUnavailable("MySQL maintenance identity differs.")
                require_migration_history(connection, complete=False)

    def inspect_maintenance(self, before, after) -> CoreStorageMaintenanceScope:
        require_maintenance_transition(before, after)
        with open_connection(self._operator, maintenance=True) as connection:
            transactions = MySQLUnitOfWork(connection, readonly=True)
            with transactions.read_snapshot():
                _require_personal_namespace(connection)
                _require_history_admission(
                    inspect_current_history(
                        connection, transactions, expected_store_id=before.identity.store_id
                    ),
                    self._history,
                )
                require_selected_revision(
                    connection, before, transactions=transactions, current_schema=False
                )
                migrations = load_migrations()
                pending = require_migration_history(
                    connection, complete=False, migrations=migrations
                )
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
        from branespace.data_layer.common.transactions.connections import (
            fence_local_storage_mutation,
        )

        with (
            fence_local_storage_mutation(before.identity),
            open_connection(self._operator, maintenance=True) as connection,
            _initialization_lock(connection, self._operator.database) as lease,
        ):
            _require_personal_namespace(connection)
            self._require_history(connection, MySQLUnitOfWork(connection), before.identity)
            require_maintenance_privileges(connection, self._runtime)
            applied = _maintain_selection(
                connection,
                before=before,
                after=after,
                migration_digest=migration_digest,
                require_custody=lease.require_held,
            )
            grant_runtime_access(connection, self._runtime)
            return applied


def backup_for_update(operator, runtime, revision, scope, *, expected_history=None):
    """Capture the original schema through the candidate's trusted native backup port."""
    if type(scope) is not CoreStorageMaintenanceScope or scope.after != revision:
        raise CoreStorageUnavailable("Update backup differs from its candidate revision.")
    scope.require_compatible_forward()
    if not scope.database_backup_required:
        raise CoreStorageUnavailable("Update backup requires pending reviewed schema work.")
    bootstrap = MySQLPersonalCoreStorageBootstrap(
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
    from branespace.data_layer.mysql.runtime.privileges import _require_operator

    with open_connection(operator, maintenance=True) as connection:
        _require_operator(connection, operator.database, recovery=True)
        transactions = MySQLUnitOfWork(connection, readonly=True)
        with transactions.read_snapshot():
            require_selected_revision(
                connection, scope.before, transactions=transactions, migrations=catalog.source
            )
            require_catalog(
                connection,
                transactions=transactions,
                runtime=runtime,
                migrations=catalog.source,
                expected_profile=catalog.declaration.catalog_profile,
            )
    return MySQLPersonalCoreBackup(operator, runtime, scope.before, recovery_catalog=catalog)


class MySQLPersonalCoreBackup:
    """Native database capture while the host owns maintenance and recovery admission."""

    def __init__(self, operator, runtime, revision, *, recovery_catalog=None):
        self._operator, self._runtime, self._revision = operator, runtime, revision
        self._catalog = recovery_catalog
        self._migrations = None if recovery_catalog is None else recovery_catalog.source

    def enroll_anchor(self, enrollment):
        from branespace.data_layer.common.transactions.connections import (
            fence_local_storage_mutation,
        )

        with fence_local_storage_mutation(self._revision.identity):
            from branespace.data_layer.mysql.runtime.history import MySQLHistoryStore
            from branespace.kernel.domain.substrate.storage import CoreAnchorEnrollment

            if (
                type(enrollment) is not CoreAnchorEnrollment
                or enrollment.identity != self._revision.identity
            ):
                raise CoreStorageUnavailable("Personal backup anchor belongs to another store.")
            with (
                open_connection(self._operator, maintenance=True) as connection,
                _initialization_lock(connection, self._operator.database),
            ):
                _require_personal_namespace(connection)
                transactions = MySQLUnitOfWork(connection)
                with transactions.transaction(defer_unstarted=True) as scope:
                    require_selected_revision(
                        connection,
                        self._revision,
                        transactions=transactions,
                        migrations=self._migrations,
                    )
                    require_maintenance_privileges(connection, self._runtime)
                    return MySQLHistoryStore(connection, transactions).enroll_anchor(
                        enrollment, scope=scope
                    )

    def capture(self, *, expected_history, native_tool_directory, archive_path, boundary=None):
        return self._capture(expected_history, native_tool_directory, archive_path, boundary)

    @contextmanager
    def _capture(self, expected_history, native_tool_directory, archive_path, boundary):
        from branespace.data_layer.mysql.runtime.archive import export_core
        from branespace.data_layer.mysql.runtime.history import MySQLHistoryReader
        from branespace.data_layer.mysql.runtime.objects import capture_object_roster
        from branespace.data_layer.mysql.runtime.retained import capture_retained_tail
        from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
        from branespace.kernel.ports.substrate.namespace import CapturedCoreBackup

        if (
            type(expected_history) is not CoreHistoryAdmission
            or expected_history.identity != self._revision.identity
            or expected_history.anchor_id is None
        ):
            raise CoreStorageUnavailable("Personal backup requires its exact enrolled history.")
        with (
            open_connection(self._operator, maintenance=True) as control,
            _initialization_lock(control, self._operator.database) as ddl_lock,
        ):
            _require_personal_namespace(control)
            transactions = MySQLUnitOfWork(control)
            # The ordinary writer gate permits coherent native readers on other
            # connections. It remains held until every host archive domain is done.
            with transactions.transaction(defer_unstarted=True) as scope:
                require_selected_revision(
                    control, self._revision, transactions=transactions, migrations=self._migrations
                )
                require_maintenance_privileges(control, self._runtime)
                MySQLHistoryReader(control, transactions).require_current(expected_history)
                with open_connection(self._operator, maintenance=True) as connection:
                    lease = _PersonalCaptureLease(
                        self, connection, expected_history, ddl_lock, transactions, scope
                    )
                    try:
                        with lease.snapshot() as snapshot:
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
                    finally:
                        lease.close()


class _PersonalCaptureLease:
    def __init__(self, owner, connection, history, ddl_lock, transactions, scope):
        from threading import get_ident

        self._namespace, self._connection, self._history = owner, connection, history
        self._ddl_lock, self._transactions, self._scope = ddl_lock, transactions, scope
        self._thread, self._closed = get_ident(), False

    def _require_open(self):
        from threading import get_ident

        from branespace.kernel.ports.substrate.transactions import TransactionError

        if self._closed or self._thread != get_ident():
            raise CoreStorageUnavailable("Personal backup custody is unavailable.")
        self._ddl_lock.require_held()
        try:
            self._transactions.require_active(self._scope)
        except TransactionError:
            raise CoreStorageUnavailable("Personal backup writer exclusion was lost.") from None

    def snapshot(self):
        from branespace.data_layer.mysql.database.snapshot import native_snapshot

        self._require_open()
        return native_snapshot(
            self,
            self._connection,
            self._history,
            self._namespace._revision,
            timeout=300,
            migrations=self._namespace._migrations,
            expected_profile=None
            if self._namespace._catalog is None
            else self._namespace._catalog.declaration.catalog_profile,
        )

    def close(self):
        self._closed = True

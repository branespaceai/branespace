"""Personal Oracle bootstrap and maintenance under the host's independent custody."""

from branespace.data_layer.oracle.database.connection import open_connection
from branespace.data_layer.oracle.database.migrations import (
    load_migrations,
    require_migration_history,
)
from branespace.data_layer.oracle.database.schema import _initialization_lock
from branespace.data_layer.oracle.database.statements import row
from branespace.data_layer.oracle.runtime.history import (
    _require_history_admission,
    inspect_current_history,
)
from branespace.data_layer.oracle.runtime.identity import inspect_core_identity
from branespace.data_layer.oracle.runtime.privileges import (
    grant_runtime_access,
    require_maintenance_privileges,
    require_runtime_privileges,
)
from branespace.data_layer.oracle.runtime.provider import OracleCoreStorageBootstrap
from branespace.data_layer.oracle.runtime.provider_selection import (
    _maintain_selection,
    require_selected_revision,
    require_session_admission,
)
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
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
    present = row(
        connection,
        "SELECT 1 FROM all_tables WHERE owner=SYS_CONTEXT('USERENV','CURRENT_SCHEMA') "
        "AND table_name='MANAGED_NAMESPACE_HISTORY'",
    )
    if (
        present is not None
        and row(connection, "SELECT 1 FROM managed_namespace_history FETCH FIRST 1 ROW ONLY")
        is not None
    ):
        raise CoreStorageUnavailable(
            "Managed Core requires its explicit namespace drain and barrier."
        )


class OraclePersonalCoreStorageBootstrap:
    def __init__(self, operator, runtime, *, expected_history=None):
        self._operator, self._runtime = operator, runtime
        self._history = expected_history

    def _require_history(self, connection, transactions, identity):
        _require_history_admission(
            inspect_current_history(connection, transactions, expected_store_id=identity.store_id),
            self._history,
        )

    def initialize(self, identity):
        with open_connection(self._operator, namespace_required=False) as connection:
            _require_personal_namespace(connection)
        applied = OracleCoreStorageBootstrap(self._operator).initialize(identity)
        with (
            open_connection(self._operator) as connection,
            _initialization_lock(connection, self._operator.namespace),
        ):
            _require_personal_namespace(connection)
            if (
                inspect_core_identity(
                    connection, OracleUnitOfWork(connection), expected_store_id=identity.store_id
                )
                != identity
            ):
                raise CoreStorageUnavailable("Oracle initialization identity differs.")
            grant_runtime_access(connection, self._runtime)
        return applied

    def require_ready(self, identity):
        OracleCoreStorageBootstrap(self._runtime).require_ready(identity)
        with open_connection(self._runtime) as connection:
            transactions = OracleUnitOfWork(connection, readonly=True)
            with transactions.read_snapshot():
                _require_personal_namespace(connection)
                require_runtime_privileges(connection, self._runtime)

    def require_revision(self, revision):
        with open_connection(self._runtime) as connection:
            transactions = OracleUnitOfWork(connection, readonly=True)
            with transactions.read_snapshot():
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
            transactions = OracleUnitOfWork(connection, readonly=True)
            with transactions.read_snapshot():
                _require_personal_namespace(connection)
                self._require_history(connection, transactions, identity)
                if (
                    inspect_core_identity(
                        connection, transactions, expected_store_id=identity.store_id
                    )
                    != identity
                ):
                    raise CoreStorageUnavailable("Oracle maintenance identity differs.")
                require_migration_history(connection, complete=False)

    def inspect_maintenance(self, before, after) -> CoreStorageMaintenanceScope:
        require_maintenance_transition(before, after)
        with open_connection(self._operator, maintenance=True) as connection:
            transactions = OracleUnitOfWork(connection, readonly=True)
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
        with (
            open_connection(self._operator, maintenance=True) as connection,
            _initialization_lock(connection, self._operator.namespace) as lease,
        ):
            _require_personal_namespace(connection)
            self._require_history(connection, OracleUnitOfWork(connection), before.identity)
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

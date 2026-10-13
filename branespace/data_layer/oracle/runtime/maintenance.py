"""Captured managed maintenance under Oracle's session-lock DDL barrier."""

from branespace.data_layer.oracle.database.connection import open_connection
from branespace.data_layer.oracle.database.migrations import (
    manifest_digest,
    require_migration_history,
)
from branespace.data_layer.oracle.runtime.namespace import OracleManagedNamespace
from branespace.data_layer.oracle.runtime.provider_selection import (
    maintain_managed_selection,
    require_selected_revision,
)
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork


class OracleManagedStorageMaintenance:
    def __init__(self, operator, runtime, revision, *, expected_history=None):
        self._operator, self._runtime, self._revision = operator, runtime, revision
        self._namespace = OracleManagedNamespace(
            operator,
            runtime,
            expected_store_id=revision.identity.store_id,
            expected_identity=revision.identity,
            expected_revision=revision,
            expected_history=expected_history,
        )

    def require_recorded_revision(self):
        with open_connection(self._operator) as connection:
            transactions = OracleUnitOfWork(connection, readonly=True)
            with transactions.read_snapshot():
                require_migration_history(connection, complete=False)
                require_selected_revision(
                    connection, self._revision, transactions=transactions, current_schema=False
                )

    def migration_digest(self):
        return manifest_digest()

    def maintain(self, before, migration_digest, *, repair=False):
        with self._namespace.maintenance(repair=repair) as session:
            applied = maintain_managed_selection(
                session, before=before, after=self._revision, migration_digest=migration_digest
            )
            session.grant_runtime_access(self._runtime)
        return applied

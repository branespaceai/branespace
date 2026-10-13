"""Captured managed maintenance under PostgreSQL's native namespace barrier."""

from branespace.data_layer.postgresql.database.connection import (
    PostgreSQLDestination,
    open_connection,
)
from branespace.data_layer.postgresql.database.migrations import (
    manifest_digest,
    require_migration_history,
)
from branespace.data_layer.postgresql.runtime.namespace import PostgreSQLManagedNamespace
from branespace.data_layer.postgresql.runtime.provider_selection import (
    maintain_managed_selection,
    require_selected_revision,
)
from branespace.data_layer.postgresql.transactions.unit_of_work import postgresql_read_snapshot
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStorageRevision


class PostgreSQLManagedStorageMaintenance:
    def __init__(
        self,
        operator: PostgreSQLDestination,
        runtime: PostgreSQLDestination,
        revision: CoreStorageRevision,
        *,
        expected_history: CoreHistoryAdmission | None = None,
    ):
        self._operator = operator
        self._runtime = runtime
        self._revision = revision
        self._namespace = PostgreSQLManagedNamespace(
            operator,
            runtime,
            expected_store_id=revision.identity.store_id,
            expected_identity=revision.identity,
            expected_revision=revision,
            expected_history=expected_history,
        )

    def require_recorded_revision(self) -> None:
        with (
            open_connection(self._operator, readonly=True) as connection,
            postgresql_read_snapshot(connection),
        ):
            require_migration_history(connection, complete=False)
            require_selected_revision(connection, self._revision, current_schema=False)

    def migration_digest(self) -> str:
        return manifest_digest()

    def maintain(
        self, before: CoreStorageRevision, migration_digest: str, *, repair: bool = False
    ) -> int:
        with self._namespace.maintenance(repair=repair) as session:
            applied = maintain_managed_selection(
                session,
                before=before,
                after=self._revision,
                migration_digest=migration_digest,
            )
            session.grant_runtime_access(self._runtime)
        return applied

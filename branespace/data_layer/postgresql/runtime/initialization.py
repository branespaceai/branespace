"""Native implementation of exact Core initialization and read-only readiness."""

from branespace.data_layer.postgresql.database.connection import (
    PostgreSQLDestination,
    open_connection,
)
from branespace.data_layer.postgresql.database.migrations import require_migration_history
from branespace.data_layer.postgresql.database.schema import (
    initialize_postgresql_core,
    inspect_core_identity,
)
from branespace.data_layer.postgresql.transactions.unit_of_work import postgresql_read_snapshot
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable, CoreStoreIdentity
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError


class PostgreSQLCoreStorageBootstrap:
    def __init__(self, destination: PostgreSQLDestination):
        self._destination = destination

    def initialize(self, identity: CoreStoreIdentity) -> int:
        try:
            return initialize_postgresql_core(self._destination, identity)
        except ConversationStorageError:
            raise CoreStorageUnavailable(
                "Selected Core initialization requires recovery."
            ) from None

    def require_ready(self, identity: CoreStoreIdentity) -> None:
        try:
            with (
                open_connection(self._destination, readonly=True) as connection,
                postgresql_read_snapshot(connection),
            ):
                require_migration_history(connection, complete=True)
                actual = inspect_core_identity(connection, expected_store_id=identity.store_id)
                if actual != identity:
                    raise CoreStorageUnavailable(
                        "Selected Core namespace differs from its admitted identity."
                    )
        except ConversationStorageError:
            raise CoreStorageUnavailable(
                "Selected Core storage is unavailable; recovery is required."
            ) from None

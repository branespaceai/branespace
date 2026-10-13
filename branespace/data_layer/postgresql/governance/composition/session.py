"""Explicit authority-store proof; no normal PostgreSQL startup eligibility."""

from contextlib import contextmanager
from dataclasses import dataclass

from branespace.data_layer.postgresql.database.connection import (
    PostgreSQLDestination,
    open_connection,
)
from branespace.data_layer.postgresql.database.schema import inspect_conversation_proof
from branespace.data_layer.postgresql.governance.connections.store import PostgreSQLConnectionStore
from branespace.data_layer.postgresql.governance.permissions.grants import (
    PostgreSQLPermissionGrantStore,
)
from branespace.data_layer.postgresql.governance.permissions.scoped import (
    PostgreSQLScopedPermissionGrantStore,
)
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore
from branespace.data_layer.postgresql.transactions.unit_of_work import (
    PostgreSQLUnitOfWork,
    postgresql_read_snapshot,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.governance.authority_storage import AuthorityStorageError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class PostgreSQLAuthorityStorageSession:
    def __init__(self, connection):
        self._connection = connection
        self.transactions = PostgreSQLUnitOfWork(connection)
        self.grants = PostgreSQLPermissionGrantStore(connection, self.transactions)
        self.scoped_grants = PostgreSQLScopedPermissionGrantStore(connection, self.transactions)
        self.connections = PostgreSQLConnectionStore(connection, self.transactions)
        self.events = PostgreSQLEventStore(connection, self.transactions)

    def _participants(self):
        return self.grants, self.scoped_grants, self.connections, self.events

    def require_participants(self, scope):
        for participant in self._participants():
            self.transactions.require_active_for_connection(
                scope, connection=participant._connection
            )
            if participant._transactions is not self.transactions:
                raise TransactionScopeError("Authority participant has another transaction owner.")

    def require_active(self, scope):
        self.require_participants(scope)

    @contextmanager
    def transaction(self):
        with self.transactions.transaction() as scope:
            self.require_participants(scope)
            yield scope
            self.require_participants(scope)

    def _require_read_participants(self):
        for participant in self._participants():
            if (
                participant._connection is not self._connection
                or participant._transactions is not self.transactions
            ):
                raise TransactionScopeError(
                    "Authority read participant belongs to another session."
                )

    @contextmanager
    def read_snapshot(self):
        self._require_read_participants()
        with postgresql_read_snapshot(self._connection):
            yield
            self._require_read_participants()


@dataclass(frozen=True, slots=True)
class PostgreSQLAuthorityProofProvider:
    destination: PostgreSQLDestination
    expected_store_id: str

    @contextmanager
    def session(self, *, readonly=False):
        try:
            with open_connection(self.destination, readonly=readonly) as connection:
                inspect_conversation_proof(connection, expected_store_id=self.expected_store_id)
                yield PostgreSQLAuthorityStorageSession(connection)
        except ConversationStorageError:
            raise AuthorityStorageError("Authority persistence is unavailable.") from None

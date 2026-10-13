"""Explicit authority-store proof; no normal MySQL startup eligibility."""

from contextlib import contextmanager
from dataclasses import dataclass

from branespace.data_layer.mysql.database.connection import MySQLDestination, open_connection
from branespace.data_layer.mysql.governance.connections.store import MySQLConnectionStore
from branespace.data_layer.mysql.governance.permissions.grants import MySQLPermissionGrantStore
from branespace.data_layer.mysql.governance.permissions.scoped import (
    MySQLScopedPermissionGrantStore,
)
from branespace.data_layer.mysql.runtime.provider_selection import require_session_admission
from branespace.data_layer.mysql.substrate.events import MySQLEventStore
from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.governance.authority_storage import AuthorityStorageError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class MySQLAuthorityStorageSession:
    def __init__(self, connection, *, readonly=False):
        self._connection = connection
        self.transactions = MySQLUnitOfWork(connection, readonly=readonly)
        self.grants = MySQLPermissionGrantStore(connection, self.transactions)
        self.scoped_grants = MySQLScopedPermissionGrantStore(connection, self.transactions)
        self.connections = MySQLConnectionStore(connection, self.transactions)
        self.events = MySQLEventStore(connection, self.transactions)

    def _participants(self):
        return (self.grants, self.scoped_grants, self.connections, self.events)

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
        with self.transactions.read_snapshot():
            yield
            self._require_read_participants()


@dataclass(frozen=True, slots=True)
class MySQLAuthorityProofProvider:
    destination: MySQLDestination
    expected_store_id: str

    @contextmanager
    def session(self, *, readonly=False):
        try:
            with open_connection(self.destination) as connection:
                require_session_admission(connection, expected_store_id=self.expected_store_id)
                yield MySQLAuthorityStorageSession(connection, readonly=readonly)
        except ConversationStorageError:
            raise AuthorityStorageError("Authority persistence is unavailable.") from None

"""Explicit authority-store proof; no normal Oracle startup eligibility."""

from contextlib import contextmanager
from dataclasses import dataclass

from branespace.data_layer.oracle.database.connection import OracleDestination, open_connection
from branespace.data_layer.oracle.governance.connections.store import OracleConnectionStore
from branespace.data_layer.oracle.governance.permissions.grants import OraclePermissionGrantStore
from branespace.data_layer.oracle.governance.permissions.scoped import (
    OracleScopedPermissionGrantStore,
)
from branespace.data_layer.oracle.runtime.provider_selection import require_session_admission
from branespace.data_layer.oracle.substrate.events import OracleEventStore
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.governance.authority_storage import AuthorityStorageError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class OracleAuthorityStorageSession:
    def __init__(self, connection, *, readonly=False):
        self._connection = connection
        self.transactions = OracleUnitOfWork(connection, readonly=readonly)
        self.grants = OraclePermissionGrantStore(connection, self.transactions)
        self.scoped_grants = OracleScopedPermissionGrantStore(connection, self.transactions)
        self.connections = OracleConnectionStore(connection, self.transactions)
        self.events = OracleEventStore(connection, self.transactions)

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
class OracleAuthorityProofProvider:
    destination: OracleDestination
    expected_store_id: str

    @contextmanager
    def session(self, *, readonly=False):
        try:
            with open_connection(self.destination) as connection:
                require_session_admission(connection, expected_store_id=self.expected_store_id)
                yield OracleAuthorityStorageSession(connection, readonly=readonly)
        except ConversationStorageError:
            raise AuthorityStorageError("Authority persistence is unavailable.") from None

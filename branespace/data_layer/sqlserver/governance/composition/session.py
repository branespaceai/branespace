"""Explicit authority-store proof; no normal SQLServer startup eligibility."""

from contextlib import contextmanager
from dataclasses import dataclass, field

from branespace.data_layer.sqlserver.database.connection import (
    SQLServerDestination,
)
from branespace.data_layer.sqlserver.governance.connections.store import SQLServerConnectionStore
from branespace.data_layer.sqlserver.governance.permissions.grants import (
    SQLServerPermissionGrantStore,
)
from branespace.data_layer.sqlserver.governance.permissions.scoped import (
    SQLServerScopedPermissionGrantStore,
)
from branespace.data_layer.sqlserver.runtime.provider_selection import require_session_admission
from branespace.data_layer.sqlserver.substrate.events import SQLServerEventStore
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStorageRevision
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.governance.authority_storage import AuthorityStorageError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class SQLServerAuthorityStorageSession:
    def __init__(self, connection, *, readonly=False):
        self._connection = connection
        self.transactions = SQLServerUnitOfWork(connection, readonly=readonly)
        self.grants = SQLServerPermissionGrantStore(connection, self.transactions)
        self.scoped_grants = SQLServerScopedPermissionGrantStore(connection, self.transactions)
        self.connections = SQLServerConnectionStore(connection, self.transactions)
        self.events = SQLServerEventStore(connection, self.transactions)

    def _participants(self):
        return (self.grants, self.scoped_grants, self.connections, self.events)

    def require_participants(self, scope):
        self._require_read_participants()
        self.transactions.require_active_for_connection(scope, connection=self._connection)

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
class SQLServerAuthorityProofProvider:
    destination: SQLServerDestination
    expected_store_id: str
    connections: object = field(kw_only=True, repr=False, compare=False)
    expected_revision: CoreStorageRevision | None = None
    expected_history: CoreHistoryAdmission | None = None

    @contextmanager
    def session(self, *, readonly=False):
        try:
            with self.connections.borrow(
                self.destination,
                readonly=readonly,
                expected_revision=self.expected_revision,
                expected_history=self.expected_history,
            ) as connection:
                require_session_admission(
                    connection,
                    expected_store_id=self.expected_store_id,
                    expected_revision=self.expected_revision,
                    expected_history=self.expected_history,
                )
                yield SQLServerAuthorityStorageSession(connection, readonly=readonly)
        except ConversationStorageError:
            raise AuthorityStorageError("Authority persistence is unavailable.") from None

"""Permission and connection lifecycle owners share one native SQLite session."""

from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    DatabaseSessionError,
    SQLiteDatabaseSessionFactory,
)
from branespace.data_layer.sqlite.governance.connections.store import SQLiteConnectionStore
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.governance.permissions.store import SQLitePermissionGrantStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.ports.governance.authority_storage import AuthorityStorageError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class SQLiteAuthorityStorageSession:
    def __init__(self, connection):
        self._connection = connection
        self.transactions = SQLiteUnitOfWork(connection)
        self.grants = SQLitePermissionGrantStore(connection)
        self.scoped_grants = SQLiteScopedPermissionGrantStore(connection)
        self.connections = SQLiteConnectionStore(connection)
        self.events = SQLiteEventStore(connection)

    def _participants(self):
        return self.grants, self.scoped_grants, self.connections, self.events

    def require_participants(self, scope):
        for participant in self._participants():
            self.transactions.require_active_for_connection(
                scope, connection=participant._connection
            )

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
            if participant._connection is not self._connection:
                raise TransactionScopeError(
                    "Authority read participant belongs to another session."
                )

    @contextmanager
    def read_snapshot(self):
        self._require_read_participants()
        with sqlite_read_snapshot(self._connection):
            yield
            self._require_read_participants()


@dataclass(frozen=True, slots=True)
class SQLiteAuthorityStorageProvider:
    path: Path

    @contextmanager
    def session(self, *, readonly=False):
        sessions = SQLiteDatabaseSessionFactory(self.path)
        try:
            with sessions.readonly() if readonly else sessions.existing() as connection:
                yield SQLiteAuthorityStorageSession(connection)
        except DatabaseSessionError:
            raise AuthorityStorageError("Authority persistence is unavailable.") from None

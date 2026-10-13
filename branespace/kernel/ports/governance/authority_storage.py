"""Coherent persistence used by permission and connection lifecycle owners."""

from contextlib import AbstractContextManager
from typing import Protocol

from branespace.kernel.ports.governance.permissions import (
    PermissionGrantStore,
    ScopedPermissionGrantCurrentReader,
    ScopedPermissionGrantStore,
)
from branespace.kernel.ports.substrate.connections import ConnectionCurrentReader, ConnectionStore
from branespace.kernel.ports.substrate.events import EventAppender
from branespace.kernel.ports.substrate.transactions import (
    ScopedTransactionManager,
    TransactionScope,
)


class AuthorityStorageError(RuntimeError):
    """The selected authority persistence session is unavailable."""


class AuthorityScopedPermissions(
    ScopedPermissionGrantStore, ScopedPermissionGrantCurrentReader, Protocol
):
    pass


class AuthorityConnections(ConnectionStore, ConnectionCurrentReader, Protocol):
    pass


class AuthorityStorageSession(ScopedTransactionManager, Protocol):
    grants: PermissionGrantStore
    scoped_grants: AuthorityScopedPermissions
    connections: AuthorityConnections
    events: EventAppender

    def require_participants(self, scope: TransactionScope) -> None: ...

    def read_snapshot(self) -> AbstractContextManager[None]: ...


class AuthorityStorageProvider(Protocol):
    def session(
        self, *, readonly: bool = False
    ) -> AbstractContextManager[AuthorityStorageSession]: ...

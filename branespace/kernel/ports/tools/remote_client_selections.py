"""Canonical explicit client intent, independent of ephemeral option custody."""

from typing import Protocol

from branespace.kernel.domain.tools.remote.client_selections import SavedRemoteClientSelection
from branespace.kernel.ports.substrate.transactions import TransactionScope


class RemoteClientSelectionPersistenceError(RuntimeError):
    """Fixed diagnostic without source, connection, or provider contents."""


class RemoteClientSelectionConflict(RemoteClientSelectionPersistenceError):
    """An exact canonical predecessor or identity changed."""


class RemoteClientSelectionStore(Protocol):
    def get(self, selection_id: str) -> SavedRemoteClientSelection | None: ...

    def connection_event_id(self, revision: int) -> str: ...

    def compare_and_set(
        self,
        *,
        scope: TransactionScope,
        expected: SavedRemoteClientSelection | None,
        replacement: SavedRemoteClientSelection,
    ) -> SavedRemoteClientSelection: ...

    def rebuild(
        self, *, scope: TransactionScope, selection_id: str
    ) -> SavedRemoteClientSelection: ...

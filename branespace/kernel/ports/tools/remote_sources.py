"""Canonical custom source metadata and its rebuildable graph projections."""

from typing import Protocol

from branespace.kernel.domain.tools.remote.sources import CustomRemoteSource
from branespace.kernel.ports.substrate.transactions import TransactionScope


class RemoteSourcePersistenceError(RuntimeError):
    """No database or source content crosses this diagnostic boundary."""


class RemoteSourceCompareAndSetError(RemoteSourcePersistenceError):
    """A source identity or expected canonical revision no longer matches."""


class RemoteSourceStore(Protocol):
    def connection_creation_event_id(self, connection_id: str) -> str: ...

    def get(self, source_brane_id: str) -> CustomRemoteSource | None: ...

    def list_page(
        self, *, limit: int, after_source_id: str | None = None
    ) -> tuple[CustomRemoteSource, ...]: ...

    def create(
        self, *, scope: TransactionScope, source: CustomRemoteSource
    ) -> CustomRemoteSource: ...

    def compare_and_set(
        self,
        *,
        scope: TransactionScope,
        expected: CustomRemoteSource,
        replacement: CustomRemoteSource,
    ) -> CustomRemoteSource: ...

    def rebuild(self, *, scope: TransactionScope, source_brane_id: str) -> CustomRemoteSource: ...

"""Catalog lineage and currentness; historical reads never authorize dispatch."""

from dataclasses import dataclass
from types import NotImplementedType
from typing import Protocol

from branespace.kernel.domain.substrate.connections import ConnectionRecord
from branespace.kernel.domain.tools.remote.catalog import McpCatalogReadResponse
from branespace.kernel.domain.tools.remote.client_selections import SavedRemoteClientSelection
from branespace.kernel.domain.tools.remote.operations import (
    CatalogOperation,
    CatalogOperationRecord,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope


class CatalogPersistenceUnavailable(RuntimeError):
    """Fixed diagnostic; canonical payloads and database errors stay private."""


class CatalogObservationChanged(CatalogPersistenceUnavailable):
    """A validated later catalog permanently invalidated the selected lineage."""


class CatalogCompareAndSetLost(CatalogPersistenceUnavailable):
    """The exact catalog prefix cannot make the requested transition."""


@dataclass(frozen=True, slots=True)
class PublicSavedBindingFacts:
    """Canonical facts from one phase; no capability, readiness or release decision."""

    original: CatalogOperation
    readiness_revision: int
    readiness: CatalogOperation
    selection: SavedRemoteClientSelection | None
    connection: ConnectionRecord
    connection_revision: int


class CatalogOperationStore(Protocol):
    def get(self, operation_id: str) -> CatalogOperation | None: ...

    def get_many(self, operation_ids: tuple[str, ...]) -> tuple[CatalogOperation | None, ...]: ...

    def historical_observation_at(self, revision: int) -> CatalogOperation: ...

    def public_saved_binding_facts(
        self, revision: int, *, source_id: str, readiness_revision: int,
        scope: TransactionScope | None = None,
    ) -> PublicSavedBindingFacts | NotImplementedType:
        """Optional complete pinned public facts in the caller's exact phase.

        Unsupported composition returns NotImplemented before acquiring facts;
        callers retain ordinary repository dispatch. This never renews readiness.
        """
        return NotImplemented

    def observation_at(self, revision: int) -> CatalogOperation: ...

    def latest_for_source(
        self, *, source_id: str, connection_id: str
    ) -> CatalogOperation | None: ...

    def saved_observation_with_readiness(self, revision: int, *, readiness_revision=None): ...

    def saved_observation_with_readiness_and_authorization(
        self, revision: int, *, readiness_revision=None
    ): ...

    def require_observation_current(self, expected: CatalogOperation) -> int: ...

    def require_dispatch_current(self, expected: CatalogOperation) -> CatalogOperation: ...

    def require_oauth_dispatch_current(self, expected: CatalogOperation): ...

    def reserve(
        self, *, scope: TransactionScope, record: CatalogOperationRecord
    ) -> CatalogOperation: ...

    def mark_dispatch_started(
        self, *, scope: TransactionScope, expected: CatalogOperation, dispatched_at_epoch_ms: int
    ) -> CatalogOperation: ...

    def observe(
        self,
        *,
        scope: TransactionScope,
        expected: CatalogOperation,
        response: McpCatalogReadResponse,
        observed_at_epoch_ms: int,
        response_admission_digest: str | None,
    ) -> CatalogOperation: ...

    def reject(
        self, *, scope: TransactionScope, expected: CatalogOperation, diagnostic_code: str
    ) -> CatalogOperation: ...

    def rebuild(self, *, scope: TransactionScope, operation_id: str) -> CatalogOperation: ...

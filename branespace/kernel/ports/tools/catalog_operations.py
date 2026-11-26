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


@dataclass(frozen=True, slots=True)
class CatalogBindingRows:
    """Fresh direct binding rows, compared with proven canonical lineage."""

    connection: ConnectionRecord
    connection_revision: int
    heads: tuple


class CatalogOperationStore(Protocol):
    def get(self, operation_id: str) -> CatalogOperation | None: ...

    def get_many(self, operation_ids: tuple[str, ...]) -> tuple[CatalogOperation | None, ...]: ...

    def historical_observation_at(self, revision: int) -> CatalogOperation: ...

    def public_saved_binding_facts(
        self,
        revision: int,
        *,
        source_id: str,
        readiness_revision: int,
        scope: TransactionScope | None = None,
        selected_definitions: tuple[tuple[str, str], ...] | None = None,
    ) -> PublicSavedBindingFacts | NotImplementedType:
        """Optional complete pinned public facts in the caller's exact phase.

        Unsupported composition returns NotImplemented before acquiring facts;
        callers retain ordinary repository dispatch. This never renews readiness.
        """
        return NotImplemented

    def observation_at(self, revision: int) -> CatalogOperation: ...

    def acquire_client_selection(
        self, source_id: str, connection_id: str, *, include_saved: bool = True
    ):
        """Supply current source, connection and intent to this native phase's getters."""
        return NotImplemented

    def acquire_client_selection_for_grant(self, source_id, connection_id, grant):
        """Supply selection facts and the direct grant from this callback's current snapshot."""
        return NotImplemented

    def latest_for_source(
        self, *, source_id: str, connection_id: str
    ) -> CatalogOperation | None: ...

    def saved_observation_with_readiness(
        self,
        revision: int,
        *,
        readiness_revision=None,
        selected_definitions=None,
    ): ...

    def saved_observation_with_readiness_and_authorization(
        self,
        revision: int,
        *,
        readiness_revision=None,
        selected_definitions=None,
    ): ...

    def saved_observation_lineage(
        self,
        revision: int,
        *,
        readiness_revision=None,
        selected_definitions=None,
    ):
        """Canonical lineage only; recipient and exit authorization remain fresh."""
        return NotImplemented

    def require_saved_observation_authorization(self, original: CatalogOperation):
        """Current recipient checks for lineage validated under this prompt's proof."""
        return NotImplemented

    def can_read_saved_binding_guard(self):
        """Whether this exact session supports the fresh binding-row guard."""
        return False

    def saved_binding_guard(self, original: CatalogOperation):
        """Fresh direct binding rows; compare only under a complete prompt proof."""
        return NotImplemented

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

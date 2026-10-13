from __future__ import annotations

from typing import Protocol

from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationKind,
    RelevanceQueryOperationRecord,
    RelevanceQueryOperationState,
)


class RelevanceQueryOperationConflict(RuntimeError):
    """Durable query custody lost an exact compare-and-set fence."""


class RelevanceQueryRouteBusy(RelevanceQueryOperationConflict):
    """An active operation owns this route; this insert did not occur."""


class RelevanceQueryOperationStore(Protocol):
    def capture_availability_revision(self) -> object:
        """Capture opaque local-change evidence outside a transaction; never authority."""
        ...

    def availability_revision_matches(self, revision: object) -> bool:
        """Compare in the caller's settlement writer before any write; false is not proof."""
        ...

    def create(
        self,
        *,
        operation_id: str,
        operation_nonce: str,
        operation_kind: RelevanceQueryOperationKind,
        runtime_generation: str,
        route_key_digest: str,
        operation_route_digest: str,
        source_plugin_id: str,
        authority_id: str,
        caller_plugin_id: str,
        purpose_id: str,
        focus_digest: str,
        now: str,
        focus_session_id: str | None = None,
        provider_plugin_id: str | None = None,
    ) -> RelevanceQueryOperationRecord: ...

    def get(self, operation_id: str) -> RelevanceQueryOperationRecord | None: ...

    def bind_authority_scope(
        self,
        *,
        operation_id: str,
        operation_nonce: str,
        authority_scope_digest: str,
        now: str,
    ) -> RelevanceQueryOperationRecord: ...

    def consume_nonce(
        self,
        *,
        operation_id: str,
        operation_nonce: str,
        operation_kind: RelevanceQueryOperationKind,
        authority_scope_digest: str,
        now: str,
    ) -> RelevanceQueryOperationRecord: ...

    def terminalize(
        self,
        *,
        operation_id: str,
        expected_state: RelevanceQueryOperationState,
        terminal_state: RelevanceQueryOperationState,
        failure_code: str | None,
        now: str,
        availability_proven: bool = False,
    ) -> RelevanceQueryOperationRecord: ...

    def recover_prior_runtime(
        self,
        *,
        runtime_generation: str,
        now: str,
    ) -> tuple[int, int]: ...

    def list_prior_runtime_pending(
        self, *, runtime_generation: str, limit: int = 100
    ) -> tuple[RelevanceQueryOperationRecord, ...]: ...


__all__ = (
    "RelevanceQueryOperationStore",
    "RelevanceQueryOperationConflict",
    "RelevanceQueryRouteBusy",
)

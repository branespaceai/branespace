from __future__ import annotations

from typing import Protocol

from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationKind,
    RelevanceQueryOperationRecord,
    RelevanceQueryOperationState,
)


class RelevanceQueryOperationStore(Protocol):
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
    ) -> RelevanceQueryOperationRecord: ...

    def recover_prior_runtime(
        self,
        *,
        runtime_generation: str,
        now: str,
    ) -> tuple[int, int]: ...


__all__ = ("RelevanceQueryOperationStore",)

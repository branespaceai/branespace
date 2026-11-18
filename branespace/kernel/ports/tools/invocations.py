"""Canonical serial invocation journal records, not executable effect custody."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from branespace.kernel.domain.extensions.runtime import Move
from branespace.kernel.domain.tools.agent.execution.operations import (
    RunToolLimits,
    ToolInvocationReservation,
)
from branespace.kernel.domain.tools.agent.execution.worker_values import ToolObservation
from branespace.kernel.ports.substrate.transactions import TransactionScope

if TYPE_CHECKING:
    from branespace.kernel.ports.tools.invocation_commands import ToolInvocationCommand


class ToolInvocationPersistenceError(RuntimeError):
    """A fixed reason, never a database exception or tool payload."""


@dataclass(frozen=True, slots=True, repr=False)
class ToolInvocationRecord:
    reservation: ToolInvocationReservation
    dispatch: Mapping[str, Any] | None
    settlement: Mapping[str, Any] | None
    move: Move
    reservation_event_id: str
    dispatch_event_id: str | None
    settlement_event_id: str | None

    @property
    def revision(self) -> int:
        return 1 + int(self.dispatch is not None) + int(self.settlement is not None)


class ToolInvocationStore(Protocol):
    def apply_command(
        self, command: ToolInvocationCommand, *, scope: TransactionScope
    ) -> ToolInvocationRecord:
        """Apply one typed invocation command in its original admitted writer.

        The host retains policy and effect custody. Failure poisons the entire
        command; success is provisional until outer confirmation and commit.
        """
        ...

    def get(self, invocation_id: str) -> ToolInvocationRecord | None: ...

    def get_many(self, invocation_ids: tuple[str, ...]) -> tuple[ToolInvocationRecord | None, ...]:
        """Read at most MAX_TOOL_CALLS complete receipts in order, preserving missing entries."""
        ...

    def prepare_oauth_fences(
        self, *, scope: TransactionScope, operation_fields: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        """Derive credential custody from canonical authority in the active writer."""
        ...

    def require_oauth_fence(self, reservation: ToolInvocationReservation) -> None: ...

    def invalidate_oauth_recipient(
        self,
        *,
        scope: TransactionScope,
        expected: ToolInvocationRecord,
        require_evidence: Callable[[ToolInvocationRecord], None],
    ) -> Mapping[str, Any]: ...

    def inspect_oauth_recipient_rejection(self, invocation_id: str) -> Mapping[str, Any]: ...

    def close_credential_custody(
        self,
        *,
        scope: TransactionScope,
        expected: ToolInvocationRecord,
        closure_method: str,
        require_evidence: Callable[[ToolInvocationRecord], None],
    ) -> Mapping[str, Any]:
        """Record exact host closure without settling or retrying an external effect."""
        ...

    def inspect_credential_custody_closure(
        self, invocation_id: str, *, required: bool = True
    ) -> Mapping[str, Any] | None: ...

    def list_for_run(self, run_id: str) -> tuple[ToolInvocationRecord, ...]: ...

    def list_remote_dispatches(
        self, *, after_invocation_id: str = "", limit: int = 100
    ) -> tuple[ToolInvocationRecord, ...]:
        """Retained dispatches, including validated settlements, for startup inspection."""
        ...

    def available_call_ordinal(
        self,
        *,
        job_id: str,
        run_id: str,
        worker_generation: str,
        source_model_move_id: str,
        proposal_id: str,
        binding_digest: str,
        limits: RunToolLimits,
        argument_bytes: int,
        result_limit_bytes: int,
    ) -> int:
        """Inspect a bounded settled prefix without reserving an allowance."""
        ...

    def create_reserved(
        self, *, scope: TransactionScope, reservation: ToolInvocationReservation
    ) -> ToolInvocationRecord: ...

    def mark_dispatch_started(
        self,
        *,
        scope: TransactionScope,
        expected: ToolInvocationRecord,
        dispatched_at: str,
        protected_resource_dispatch: Mapping[str, Any] | None = None,
    ) -> ToolInvocationRecord: ...

    def record_settlement(
        self,
        *,
        scope: TransactionScope,
        expected: ToolInvocationRecord,
        observation: ToolObservation,
        response_admission_digest: str | None,
        result_bytes: int,
        settled_at: str,
    ) -> ToolInvocationRecord: ...

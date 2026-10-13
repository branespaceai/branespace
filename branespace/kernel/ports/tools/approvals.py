"""Canonical tool consent persistence, with no presenter or dispatch authority."""

from typing import Protocol

from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from branespace.kernel.domain.tools.agent.authority.delegation_records import (
    ToolDelegationPublication,
)
from branespace.kernel.domain.tools.agent.authority.remembered_approvals import (
    RememberedToolApproval,
)
from branespace.kernel.domain.tools.agent.execution.operations import ToolInvocationReservation
from branespace.kernel.ports.substrate.transactions import TransactionScope


class ToolApprovalPersistenceError(RuntimeError):
    """No raw database, record or proposal values cross this failure boundary."""


class ToolApprovalCompareAndSetError(ToolApprovalPersistenceError):
    """The caller's expected approval revision no longer matches canonical state."""


class RememberedToolApprovalUnavailable(RuntimeError):
    """Content-free persistence or lineage failure; never permission to dispatch."""


class ToolDelegationPersistenceError(RuntimeError):
    """Content-free failure, never replacement consent or retry authority."""


class ToolDelegationStore(Protocol):
    """Canonical Run allowance and usage in the approval store's transaction."""

    def get(self, allowance_id: str) -> ToolDelegationPublication | None: ...

    def publish(
        self, *, scope: TransactionScope, publication: ToolDelegationPublication
    ) -> ToolDelegationPublication: ...

    def require_operation(self, approval: ToolOperationApproval) -> ToolDelegationPublication: ...

    def require_available(self, approval: ToolOperationApproval, *, now: str) -> None: ...

    def request_ordinal(
        self, publication: ToolDelegationPublication, commitment: str, *, now: str
    ) -> int: ...


class RememberedToolApprovalStore(Protocol):
    """Canonical consent in the approval store's own transaction and read snapshot."""

    def get(
        self,
        consent_id: str,
        *,
        revision: int | None = None,
        principal_scope: PrincipalScope | None = None,
    ) -> RememberedToolApproval | None: ...

    def list_for_profile(
        self,
        profile_id: str,
        *,
        limit: int = 100,
        after_id: str = "",
        principal_scope: PrincipalScope | None = None,
    ) -> tuple[RememberedToolApproval, ...]: ...

    def find_active(
        self,
        *,
        profile_id: str,
        conversation_id: str,
        identity: str,
        principal_scope: PrincipalScope | None = None,
    ) -> RememberedToolApproval | None: ...

    def publish(
        self, *, scope: TransactionScope, record: RememberedToolApproval
    ) -> RememberedToolApproval: ...

    def revoke(
        self, *, scope: TransactionScope, expected: RememberedToolApproval, now: str
    ) -> RememberedToolApproval: ...

    def require_operation(
        self, approval: ToolOperationApproval, *, current: bool = False
    ) -> RememberedToolApproval: ...


class ToolOperationApprovalStore(Protocol):
    remembered: RememberedToolApprovalStore
    delegations: ToolDelegationStore

    def get_by_id(self, approval_id: str) -> ToolOperationApproval | None: ...

    def source_event_id(self, approval: ToolOperationApproval) -> str:
        """Canonical event for this exact current record; reject stale or invalid state."""
        ...

    def list_for_run(self, run_id: str) -> tuple[ToolOperationApproval, ...]: ...

    def create_prepared(
        self, *, scope: TransactionScope, approval: ToolOperationApproval
    ) -> ToolOperationApproval: ...

    def create_delegated_approved(
        self, *, scope: TransactionScope, approval: ToolOperationApproval
    ) -> ToolOperationApproval:
        """Derive a fresh operation from supported, canonically proven prior consent."""
        ...

    def compare_and_set(
        self,
        *,
        scope: TransactionScope,
        expected: ToolOperationApproval,
        replacement: ToolOperationApproval,
        transitioned_at: str,
        reservation: ToolInvocationReservation | None = None,
    ) -> ToolOperationApproval: ...

    def rebuild_projection(
        self, *, scope: TransactionScope, approval_id: str
    ) -> ToolOperationApproval:
        """Reconstruct exact canonical metadata without renewed authority."""
        ...

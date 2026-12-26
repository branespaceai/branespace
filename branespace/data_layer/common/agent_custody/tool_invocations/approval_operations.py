"""Store-bound approval operations shared by the five native journals.

Each store retains its snapshots, writer scopes and database statements.
"""

from __future__ import annotations

from branespace.kernel.domain.tools.agent.authority.approvals import (
    TOOL_APPROVAL_EVENT_SOURCE,
    TOOL_APPROVAL_EVENT_TYPE,
    ToolOperationApproval,
    tool_approval_transition_fact,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope
from branespace.kernel.ports.tools.approvals import (
    ToolApprovalCompareAndSetError,
    ToolApprovalPersistenceError,
)


def create_prepared(
    self, *, scope: TransactionScope, approval: ToolOperationApproval
) -> ToolOperationApproval:
    return self._create(scope=scope, approval=approval, delegated=False)


def create_delegated_approved(self, *, scope, approval):
    """Derive an operation from published initial consent, without a new human decision."""
    return self._create(scope=scope, approval=approval, delegated=True)


def create(self, *, scope, approval, delegated):
    with self._mutation(scope):
        if (
            type(approval) is not ToolOperationApproval
            or approval.derived != delegated
            or approval.payload["state"] != ("approved" if delegated else "prepared")
        ):
            raise ToolApprovalPersistenceError("approval_initial_state_invalid")
        existing = self.get_by_id(approval.payload["approval_id"])
        if existing is not None:
            _, _, first = self._lineage(approval.payload["approval_id"])
            event = self._events.get_event(first)
            if event is None or event.payload["record_digest"] != approval.digest:
                raise ToolApprovalCompareAndSetError("approval_identity_reused")
            return existing
        self._require_live_parents(approval)
        if approval.delegated:
            self._delegations.require_available(approval, now=approval.payload["issued_at"])
        if approval.remembered:
            self._remembered.require_operation(approval, current=True)
        event = self._events.append(
            event_type=TOOL_APPROVAL_EVENT_TYPE,
            source=TOOL_APPROVAL_EVENT_SOURCE,
            actor_id=approval.actor_id,
            payload=tool_approval_transition_fact(
                None, approval, transitioned_at=approval.payload["issued_at"]
            ),
        )
        self._branes.create_brane(
            brane_id=approval.payload["approval_id"],
            brane_type=approval.payload["schema_id"],
            source_event_id=event.id,
        )
        self._insert_projection(approval, event.id)
        return self._readback(approval)

"""Append tool invocation transitions and verify their receipts inside the native mutation."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from branespace.data_layer.common.agent_custody.tool_invocations.readback_set import (
    final_invocation_record,
    transition_prefix,
)
from branespace.kernel.domain.tools.agent.execution.operations import (
    TOOL_INVOCATION_DISPATCH_EVENT,
    TOOL_INVOCATION_EVENT_SOURCE,
    TOOL_INVOCATION_RELATION_TYPE,
    TOOL_INVOCATION_RESERVATION_SCHEMA_ID,
    TOOL_INVOCATION_RESERVED_EVENT,
    TOOL_INVOCATION_SETTLED_EVENT,
    tool_invocation_dispatch_fact,
    tool_invocation_settlement_fact,
)
from branespace.kernel.domain.tools.agent.execution.worker_values import ToolObservation
from branespace.kernel.ports.substrate.transactions import TransactionScope
from branespace.kernel.ports.tools.invocations import (
    ToolInvocationPersistenceError,
    ToolInvocationRecord,
)


def record_reservation(
    store, scope, exact, approved, *, participants, dialect, implementations
) -> ToolInvocationRecord:
    from branespace.data_layer.common.agent_custody.tool_invocations.reservation import (
        publish_consumed_reservation,
    )

    if not publish_consumed_reservation(store, scope, exact, participants):
        event = store._events.append(
            event_type=TOOL_INVOCATION_RESERVED_EVENT,
            source=TOOL_INVOCATION_EVENT_SOURCE,
            actor_id=approved.actor_id,
            payload=exact.reserved_fact(),
        )
        store._branes.create_brane(
            brane_id=exact.payload["invocation_id"],
            brane_type=TOOL_INVOCATION_RESERVATION_SCHEMA_ID,
            source_event_id=event.id,
        )
        store._relations.create_relation(
            relation_id=exact.payload["invocation_id"],
            relation_type=TOOL_INVOCATION_RELATION_TYPE,
            participants=participants(exact, event.id),
            source_event_id=event.id,
        )
        store._approvals.compare_and_set(
            scope=scope,
            expected=approved,
            replacement=approved.transition(
                "consumed", expected_revision=2, now=exact.payload["issued_at"]
            ),
            transitioned_at=exact.payload["issued_at"],
            reservation=exact,
        )
    result = final_invocation_record(
        store,
        exact.payload["invocation_id"],
        dialect=dialect,
        implementations=implementations,
    )
    if result is None or result.reservation != exact or result.revision != 1:
        raise ToolInvocationPersistenceError("tool_reservation_readback_uncertain")
    return result


def mark_dispatch_started(
    self,
    *,
    scope: TransactionScope,
    expected: ToolInvocationRecord,
    dispatched_at: str,
    protected_resource_dispatch: Mapping[str, Any] | None = None,
) -> ToolInvocationRecord:
    with self._mutation(scope):
        dialect, implementations = self._invocation_readers()
        current = transition_prefix(
            self, expected, settling=False, dialect=dialect, implementations=implementations
        )
        self.require_oauth_fence(current.reservation)
        fact = tool_invocation_dispatch_fact(
            current.reservation,
            dispatched_at=dispatched_at,
            protected_resource_dispatch=protected_resource_dispatch,
        )
        self._events.append(
            event_type=TOOL_INVOCATION_DISPATCH_EVENT,
            source=TOOL_INVOCATION_EVENT_SOURCE,
            actor_id=current.reservation.approval.actor_id,
            payload=fact,
        )
        result = final_invocation_record(
            self,
            current.reservation.payload["invocation_id"],
            dialect=dialect,
            implementations=implementations,
        )
        if result is None or result.dispatch != fact:
            raise ToolInvocationPersistenceError("tool_dispatch_readback_uncertain")
        return result


def record_settlement(
    self,
    *,
    scope: TransactionScope,
    expected: ToolInvocationRecord,
    observation: ToolObservation,
    response_admission_digest: str | None,
    result_bytes: int,
    settled_at: str,
) -> ToolInvocationRecord:
    with self._mutation(scope):
        # The app has completed the Move inside this same transaction.
        dialect, implementations = self._invocation_readers()
        current = transition_prefix(
            self, expected, settling=True, dialect=dialect, implementations=implementations
        )
        fact = tool_invocation_settlement_fact(
            current.reservation,
            observation=observation,
            dispatched=current.dispatch is not None,
            response_admission_digest=response_admission_digest,
            result_bytes=result_bytes,
            settled_at=settled_at,
        )
        self._events.append(
            event_type=TOOL_INVOCATION_SETTLED_EVENT,
            source=TOOL_INVOCATION_EVENT_SOURCE,
            actor_id=current.reservation.approval.actor_id,
            payload=fact,
        )
        result = final_invocation_record(
            self,
            current.reservation.payload["invocation_id"],
            dialect=dialect,
            implementations=implementations,
        )
        if result is None or result.settlement != fact:
            raise ToolInvocationPersistenceError("tool_settlement_readback_uncertain")
        return result

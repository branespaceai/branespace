"""Append tool invocation transitions and verify their receipts inside the native mutation."""

from branespace.data_layer.common.agent_custody.tool_invocations.readback_set import (
    final_invocation_record,
    transition_prefix,
)
from branespace.kernel.domain.tools.agent.execution.operations import (
    TOOL_INVOCATION_DISPATCH_EVENT,
    TOOL_INVOCATION_EVENT_SOURCE,
    TOOL_INVOCATION_SETTLED_EVENT,
    tool_invocation_dispatch_fact,
    tool_invocation_settlement_fact,
)
from branespace.kernel.ports.tools.invocations import (
    ToolInvocationPersistenceError,
    ToolInvocationRecord,
)


def record_dispatch(
    store, expected, *, dispatched_at, protected_resource_dispatch, dialect, implementations
) -> ToolInvocationRecord:
    current = transition_prefix(
        store, expected, settling=False, dialect=dialect, implementations=implementations
    )
    store.require_oauth_fence(current.reservation)
    fact = tool_invocation_dispatch_fact(
        current.reservation,
        dispatched_at=dispatched_at,
        protected_resource_dispatch=protected_resource_dispatch,
    )
    store._events.append(
        event_type=TOOL_INVOCATION_DISPATCH_EVENT,
        source=TOOL_INVOCATION_EVENT_SOURCE,
        actor_id=current.reservation.approval.actor_id,
        payload=fact,
    )
    result = final_invocation_record(
        store,
        current.reservation.payload["invocation_id"],
        dialect=dialect,
        implementations=implementations,
    )
    if result is None or result.dispatch != fact:
        raise ToolInvocationPersistenceError("tool_dispatch_readback_uncertain")
    return result


def record_settlement(
    store,
    expected,
    *,
    observation,
    response_admission_digest,
    result_bytes,
    settled_at,
    dialect,
    implementations,
) -> ToolInvocationRecord:
    current = transition_prefix(
        store, expected, settling=True, dialect=dialect, implementations=implementations
    )
    fact = tool_invocation_settlement_fact(
        current.reservation,
        observation=observation,
        dispatched=current.dispatch is not None,
        response_admission_digest=response_admission_digest,
        result_bytes=result_bytes,
        settled_at=settled_at,
    )
    store._events.append(
        event_type=TOOL_INVOCATION_SETTLED_EVENT,
        source=TOOL_INVOCATION_EVENT_SOURCE,
        actor_id=current.reservation.approval.actor_id,
        payload=fact,
    )
    result = final_invocation_record(
        store,
        current.reservation.payload["invocation_id"],
        dialect=dialect,
        implementations=implementations,
    )
    if result is None or result.settlement != fact:
        raise ToolInvocationPersistenceError("tool_settlement_readback_uncertain")
    return result

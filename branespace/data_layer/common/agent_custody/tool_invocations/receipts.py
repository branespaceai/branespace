"""Verify the complete invocation receipt inside the selecting store's snapshot."""

from branespace.data_layer.common.agent_custody.tool_invocations.readback import (
    read_invocation_dependencies,
)
from branespace.data_layer.common.agent_custody.tool_invocations.readback_set import (
    read_invocation_history,
    read_invocations,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.tools.agent.execution.operations import (
    TOOL_INVOCATION_DISPATCH_EVENT,
    TOOL_INVOCATION_EVENT_SOURCE,
    TOOL_INVOCATION_MOVE_TYPE,
    TOOL_INVOCATION_RELATION_TYPE,
    TOOL_INVOCATION_RESERVATION_SCHEMA_ID,
    TOOL_INVOCATION_RESERVED_EVENT,
    TOOL_INVOCATION_SETTLED_EVENT,
    ToolInvocationReservation,
    tool_invocation_move_metadata,
    validate_tool_invocation_dispatch_fact,
    validate_tool_invocation_settlement_fact,
)
from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json
from branespace.kernel.domain.tools.agent.values.primitives import (
    MAX_TOOL_CALLS,
    require_correlation_id,
)
from branespace.kernel.ports.tools.invocations import (
    ToolInvocationPersistenceError,
    ToolInvocationRecord,
)


def invocation_record(
    store,
    invocation_id,
    rows,
    acquired,
    *,
    check_move_state,
    participants,
    dialect,
    implementations,
) -> ToolInvocationRecord | None:
    if not rows:
        return None
    if len(rows) > 3 or rows[0]["event_type"] != TOOL_INVOCATION_RESERVED_EVENT:
        raise ToolInvocationPersistenceError("tool_invocation_lineage_invalid")
    reservation = ToolInvocationReservation.from_reserved_fact(
        parse_bounded_json(rows[0]["payload_json"], maximum_bytes=49152)
    )
    if reservation.payload["invocation_id"] != invocation_id:
        raise ToolInvocationPersistenceError("tool_invocation_lineage_invalid")
    dispatch = settlement = None
    dispatch_id = settlement_id = None
    for row in rows[1:]:
        fact = parse_bounded_json(row["payload_json"], maximum_bytes=16384)
        if (
            row["event_type"] == TOOL_INVOCATION_DISPATCH_EVENT
            and dispatch is None
            and (settlement is None)
        ):
            validate_tool_invocation_dispatch_fact(reservation, fact)
            dispatch = fact
            dispatch_id = row["id"]
        elif row["event_type"] == TOOL_INVOCATION_SETTLED_EVENT and settlement is None:
            validate_tool_invocation_settlement_fact(
                reservation, fact, dispatched=dispatch is not None
            )
            if dispatch is not None and fact["settled_at"] < dispatch["dispatched_at"]:
                raise ToolInvocationPersistenceError("tool_settlement_time_invalid")
            settlement = fact
            settlement_id = row["id"]
        else:
            raise ToolInvocationPersistenceError("tool_invocation_lineage_invalid")
    dependencies = read_invocation_dependencies(
        store,
        reservation,
        dialect=dialect,
        implementations=implementations,
        groups=acquired,
    )
    if dependencies is None:
        brane = store._branes.get_brane(invocation_id)
        relation = store._relations.get_relation(invocation_id)
    else:
        brane, relation, consumed_approval, move = dependencies
    if (
        brane is None
        or brane.brane_type != TOOL_INVOCATION_RESERVATION_SCHEMA_ID
        or brane.source_event_id != rows[0]["id"]
        or (relation is None)
        or (relation.relation_type != TOOL_INVOCATION_RELATION_TYPE)
        or (relation.source_event_id != rows[0]["id"])
        or (relation.participants != participants(reservation, rows[0]["id"]))
    ):
        raise ToolInvocationPersistenceError("tool_invocation_causality_missing")
    approval = reservation.approval
    consumed = approval.transition(
        "consumed", expected_revision=2, now=reservation.payload["issued_at"]
    )
    if dependencies is None:
        consumed_approval = store._approvals.get_by_id(approval.payload["approval_id"])
    if consumed_approval != consumed:
        raise ToolInvocationPersistenceError("tool_invocation_approval_missing")
    if dependencies is None:
        move = store._runtime.get_move(reservation.payload["move_id"])
    if (
        move is None
        or move.run_id != approval.payload["run_id"]
        or move.move_type != TOOL_INVOCATION_MOVE_TYPE
        or (
            move.payload
            != tool_invocation_move_metadata(invocation_id=invocation_id, approval=approval)
        )
        or (
            check_move_state
            and move.state
            is not (MoveState.COMPLETED if settlement is not None else MoveState.RUNNING)
        )
    ):
        raise ToolInvocationPersistenceError("tool_invocation_move_mismatch")
    return ToolInvocationRecord(
        reservation, dispatch, settlement, move, rows[0]["id"], dispatch_id, settlement_id
    )


def require_dispatch_page(after_invocation_id, limit) -> None:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ToolInvocationPersistenceError("tool_dispatch_page_invalid")
    if after_invocation_id:
        require_correlation_id(after_invocation_id)
    elif type(after_invocation_id) is not str:
        raise ToolInvocationPersistenceError("tool_dispatch_page_invalid")


def remote_dispatches(store, rows, *, dialect, implementations) -> tuple[ToolInvocationRecord, ...]:
    records = read_invocation_history(store, rows, dialect=dialect, implementations=implementations)
    if any(
        record is None
        or record.dispatch is None
        or record.reservation.approval.payload["source_class"] != "remote_mcp"
        for record in records
    ):
        raise ToolInvocationPersistenceError("tool_dispatch_page_invalid")
    return records


def run_invocations(
    store, run_id, rows, *, dialect, implementations
) -> tuple[ToolInvocationRecord, ...]:
    ids = tuple(dict.fromkeys(row["invocation_id"] for row in rows))
    if (
        len(rows) > MAX_TOOL_CALLS * 3
        or len(ids) > MAX_TOOL_CALLS
        or any(row["source"] != TOOL_INVOCATION_EVENT_SOURCE for row in rows)
    ):
        raise ToolInvocationPersistenceError("tool_run_history_invalid")
    records = read_invocations(
        store, ids, dialect=dialect, implementations=implementations, fallback=store._read
    )
    if any(
        record is None or record.reservation.approval.payload["run_id"] != run_id
        for record in records
    ):
        raise ToolInvocationPersistenceError("tool_run_history_invalid")
    expected = {
        event_id
        for record in records
        for event_id in (
            record.reservation_event_id,
            record.dispatch_event_id,
            record.settlement_event_id,
        )
        if event_id is not None
    }
    if {row["id"] for row in rows} != expected:
        raise ToolInvocationPersistenceError("tool_run_history_invalid")
    return records

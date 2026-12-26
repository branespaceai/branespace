"""Validate bounded approval evidence after native reads.

Stores pin these pure functions as static methods alongside their reader methods.
"""

from branespace.kernel.domain.tools.agent.authority.approvals import (
    ToolOperationApproval,
    replay_tool_approval_transition,
)
from branespace.kernel.domain.tools.agent.execution.operations import ToolInvocationReservation
from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json
from branespace.kernel.ports.tools.approvals import ToolApprovalPersistenceError


def replay_lineage(rows, approval_id):
    if len(rows) > 3:
        raise ToolApprovalPersistenceError("approval_event_lineage_invalid")
    current = None
    for row in rows:
        fact = parse_bounded_json(row["payload_json"], maximum_bytes=32_768)
        current = replay_tool_approval_transition(current, fact)
        if current.payload["approval_id"] != approval_id:
            raise ToolApprovalPersistenceError("approval_event_lineage_invalid")
    return current, rows[-1]["id"] if rows else None, rows[0]["id"] if rows else None


def require_projection(row, canonical, latest):
    if row is None:
        raise ToolApprovalPersistenceError("approval_projection_missing")
    projected = ToolOperationApproval(
        parse_bounded_json(row["record_json"], maximum_bytes=16_384, require_canonical=True)
    )
    if (
        projected.payload != canonical.payload
        or row["source_event_id"] != latest
        or row["record_digest"] != canonical.digest
        or any(
            row[key] != canonical.payload[key]
            for key in (
                "approval_id",
                "run_id",
                "source_model_move_id",
                "state",
                "revision",
            )
        )
    ):
        raise ToolApprovalPersistenceError("approval_projection_mismatch")


def require_reservation(row, approved, reservation):
    if (
        len(row) != 1
        or reservation.approval != approved
        or ToolInvocationReservation.from_reserved_fact(
            parse_bounded_json(row[0]["payload_json"], maximum_bytes=49_152)
        )
        != reservation
    ):
        raise ToolApprovalPersistenceError("approval_reservation_missing")
    if row[0]["parent_live"] != 1:
        raise ToolApprovalPersistenceError("approval_reservation_parent_not_live")

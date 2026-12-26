"""Validate bounded approval evidence after native reads.

Stores pin these pure functions as static methods alongside their reader methods.
"""

from branespace.kernel.domain.tools.agent.authority.approvals import (
    TOOL_APPROVAL_EVENT_SOURCE,
    ToolOperationApproval,
    replay_tool_approval_transition,
)
from branespace.kernel.domain.tools.agent.authority.remembered_approvals import (
    RememberedToolApproval,
)
from branespace.kernel.domain.tools.agent.execution.operations import ToolInvocationReservation
from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json
from branespace.kernel.domain.tools.agent.values.primitives import MAX_TOOL_CALLS
from branespace.kernel.ports.tools.approvals import (
    RememberedToolApprovalUnavailable,
    ToolApprovalPersistenceError,
    ToolDelegationPersistenceError,
)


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


def remembered_versions(rows, consent_id):
    if len(rows) > 2:
        raise RememberedToolApprovalUnavailable("remembered_consent_lineage_invalid")
    versions = []
    for index, row in enumerate(rows, 1):
        fact = parse_bounded_json(row["payload_json"], maximum_bytes=24_576)
        record = RememberedToolApproval(fact["record"])
        if (
            set(fact) != {"schema_version", "consent_id", "record_digest", "record"}
            or type(fact["schema_version"]) is not int
            or fact["schema_version"] != 1
            or row["source"] != TOOL_APPROVAL_EVENT_SOURCE
            or fact["consent_id"] != consent_id
            or record.payload["consent_id"] != consent_id
            or fact["record_digest"] != record.digest
            or record.payload["revision"] != index
            or versions
            and versions[0].revoke(now=record.payload["updated_at"]) != record
        ):
            raise RememberedToolApprovalUnavailable("remembered_consent_lineage_invalid")
        versions.append(record)
    return versions


def require_remembered_source(rows, source, record):
    if len(rows) != 1 or rows[0]["source"] != TOOL_APPROVAL_EVENT_SOURCE:
        raise RememberedToolApprovalUnavailable("remembered_consent_source_missing")
    fact = parse_bounded_json(rows[0]["payload_json"], maximum_bytes=24_576)
    if (
        fact["record"] != source.payload
        or fact["record_digest"] != source.digest
        or fact["transitioned_at"] != record.payload["issued_at"]
    ):
        raise RememberedToolApprovalUnavailable("remembered_consent_source_changed")


def consumed_calls(rows, publication):
    if len(rows) > MAX_TOOL_CALLS:
        raise ToolDelegationPersistenceError("tool_allowance_usage_invalid")
    seen, consumed = set(), 0
    for row in rows:
        if row["source"] != TOOL_APPROVAL_EVENT_SOURCE:
            raise ToolDelegationPersistenceError("tool_allowance_usage_invalid")
        reservation = ToolInvocationReservation.from_reserved_fact(
            parse_bounded_json(row["payload_json"], maximum_bytes=49_152)
        )
        if reservation.payload["invocation_id"] in seen:
            raise ToolDelegationPersistenceError("tool_allowance_usage_invalid")
        seen.add(reservation.payload["invocation_id"])
        if (
            reservation.approval.payload.get("delegation_allowance_id")
            == publication.payload["allowance_id"]
        ):
            publication.require_operation(reservation.approval)
            consumed += 1
    if consumed > publication.allowance.payload["maximum_call_count"]:
        raise ToolDelegationPersistenceError("tool_allowance_count_exceeded")
    return consumed


def require_allowance_parent(challenge, value, allowance):
    if challenge is None:
        raise ToolDelegationPersistenceError("tool_allowance_challenge_missing")
    parent = challenge.payload
    if (
        parent["state"] != "consumed"
        or any(parent[key] != value[key] for key in ("job_id", "run_id", "agent_binding_digest"))
        or parent["plan_commitment"] != value["initial_plan_commitment"]
        or parent["command_origin"] != allowance["presenter_origin"]
        or parent["execution_profile"] != allowance["execution_profile"]
        or parent["issued_at"] != allowance["issued_at"]
        or parent["consumed_at"] >= allowance["deadline"]
        or (parent["presenter_session_id"] or parent["challenge_id"])
        != allowance["presenter_session_id"]
    ):
        raise ToolDelegationPersistenceError("tool_allowance_challenge_mismatch")

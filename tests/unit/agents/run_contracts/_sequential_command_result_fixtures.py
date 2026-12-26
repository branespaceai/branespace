"""Shared synthetic identities and metadata for sequential command results."""

from typing import Any

_COMMON_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "state",
        "lifecycle_present",
        "challenge_id",
        "invocation_id",
        "job_id",
        "run_id",
        "delegation_id",
        "reason_code",
        "duplicate_state",
        "resource_quarantined",
        "observation_lane_state",
    }
)
_LIFECYCLE_FALSE = frozenset(
    {
        "command_denied",
        "challenge_required",
        "challenge_expired",
        "approval_denied",
        "duplicate_failed",
        "idempotency_conflict",
    }
)
_LIFECYCLE_EITHER = frozenset({"unavailable", "duplicate_in_progress", "outcome_unknown"})
_START_PRE_LIFECYCLE_PAIR = frozenset(
    {
        "challenge_required",
        "challenge_expired",
        "approval_denied",
        "duplicate_in_progress",
    }
)
_COMMON_REASONS = {
    "command_denied": "authority_denied",
    "unavailable": "unavailable",
    "challenge_required": "approval_required",
    "challenge_expired": "challenge_expired",
    "approval_denied": "approval_denied",
    "duplicate_in_progress": "duplicate_in_progress",
    "duplicate_completed": "duplicate_completed",
    "duplicate_failed": "duplicate_failed",
    "idempotency_conflict": "idempotency_conflict",
    "already_running": "already_running",
    "already_terminal": "already_terminal",
    "cancelled": "operator_cancelled",
    "failed": "worker_failed",
    "outcome_unknown": "outcome_unknown",
    "succeeded": None,
}
_DUPLICATES = {
    "duplicate_in_progress": "in_progress",
    "duplicate_completed": "completed",
    "duplicate_failed": "failed",
}


def _id(ordinal: int) -> str:
    return f"00000000-0000-4000-8000-{ordinal:012d}"


def _command_fields(
    state: str,
    *,
    start: bool,
    lifecycle_present: bool | None,
    reason_code: str | None,
) -> dict[str, Any]:
    if lifecycle_present is None:
        lifecycle_present = state not in _LIFECYCLE_FALSE | _LIFECYCLE_EITHER
    pair_present = start and (lifecycle_present or state in _START_PRE_LIFECYCLE_PAIR)
    return {
        "state": state,
        "lifecycle_present": lifecycle_present,
        "challenge_id": _id(1) if pair_present else None,
        "invocation_id": _id(2) if lifecycle_present or pair_present else None,
        "job_id": _id(3) if lifecycle_present else None,
        "run_id": _id(4) if lifecycle_present else None,
        "delegation_id": _id(5) if lifecycle_present else None,
        "reason_code": reason_code,
        "duplicate_state": _DUPLICATES.get(state),
        "resource_quarantined": False,
    }

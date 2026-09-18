"""Closed ADR-123 public command-result contract."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    AGENT_RUN_SEQUENTIAL_COMMAND_RESULT_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_SCHEMA_VERSION,
    CANCELLATION_REASONS,
    FAILURE_REASONS,
    AgentRunSequentialContractValidationError,
    exact_object,
    literal,
    strict_json_snapshot,
    uuid,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_lifecycle_contracts import (
    AgentRunSequentialResponse,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible

_COMMAND_RESULT_FIELDS = frozenset(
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
        "response",
        "observation_lane_state",
    }
)


class AgentRunSequentialCommandNamespace(StrEnum):
    """Out-of-band command context required by the closed wire union."""

    START = "start"
    CANCELLATION = "cancellation"


class AgentRunSequentialCommandResultState(StrEnum):
    COMMAND_DENIED = "command_denied"
    UNAVAILABLE = "unavailable"
    CHALLENGE_REQUIRED = "challenge_required"
    CHALLENGE_EXPIRED = "challenge_expired"
    APPROVAL_DENIED = "approval_denied"
    DUPLICATE_IN_PROGRESS = "duplicate_in_progress"
    DUPLICATE_COMPLETED = "duplicate_completed"
    DUPLICATE_FAILED = "duplicate_failed"
    IDEMPOTENCY_CONFLICT = "idempotency_conflict"
    ALREADY_RUNNING = "already_running"
    CANCELLATION_IN_PROGRESS = "cancellation_in_progress"
    REVISION_CONFLICT = "revision_conflict"
    ALREADY_TERMINAL = "already_terminal"
    CANCELLED = "cancelled"
    FAILED = "failed"
    OUTCOME_UNKNOWN = "outcome_unknown"
    SUCCEEDED = "succeeded"


class AgentRunSequentialCommandDuplicateState(StrEnum):
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"


class AgentRunSequentialObservationLaneState(StrEnum):
    DISABLED = "disabled"
    IN_PROGRESS = "in_progress"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    OUTCOME_UNKNOWN = "outcome_unknown"
    NOT_RECORDED = "not_recorded"


_START_ONLY_STATES = frozenset(
    {
        AgentRunSequentialCommandResultState.CHALLENGE_REQUIRED,
        AgentRunSequentialCommandResultState.CHALLENGE_EXPIRED,
        AgentRunSequentialCommandResultState.APPROVAL_DENIED,
        AgentRunSequentialCommandResultState.ALREADY_RUNNING,
        AgentRunSequentialCommandResultState.FAILED,
        AgentRunSequentialCommandResultState.SUCCEEDED,
    }
)
_CANCELLATION_ONLY_STATES = frozenset(
    {
        AgentRunSequentialCommandResultState.CANCELLATION_IN_PROGRESS,
        AgentRunSequentialCommandResultState.REVISION_CONFLICT,
    }
)
_LIFECYCLE_FALSE_STATES = frozenset(
    {
        AgentRunSequentialCommandResultState.COMMAND_DENIED,
        AgentRunSequentialCommandResultState.CHALLENGE_REQUIRED,
        AgentRunSequentialCommandResultState.CHALLENGE_EXPIRED,
        AgentRunSequentialCommandResultState.APPROVAL_DENIED,
        AgentRunSequentialCommandResultState.DUPLICATE_FAILED,
        AgentRunSequentialCommandResultState.IDEMPOTENCY_CONFLICT,
    }
)
_LIFECYCLE_EITHER_STATES = frozenset(
    {
        AgentRunSequentialCommandResultState.UNAVAILABLE,
        AgentRunSequentialCommandResultState.DUPLICATE_IN_PROGRESS,
        AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN,
    }
)
_LIFECYCLE_TRUE_STATES = frozenset(AgentRunSequentialCommandResultState) - (
    _LIFECYCLE_FALSE_STATES | _LIFECYCLE_EITHER_STATES
)
_START_PRE_LIFECYCLE_PAIR_STATES = frozenset(
    {
        AgentRunSequentialCommandResultState.CHALLENGE_REQUIRED,
        AgentRunSequentialCommandResultState.CHALLENGE_EXPIRED,
        AgentRunSequentialCommandResultState.APPROVAL_DENIED,
        AgentRunSequentialCommandResultState.DUPLICATE_IN_PROGRESS,
    }
)
_REASON_BY_STATE = {
    AgentRunSequentialCommandResultState.COMMAND_DENIED: "authority_denied",
    AgentRunSequentialCommandResultState.UNAVAILABLE: "unavailable",
    AgentRunSequentialCommandResultState.CHALLENGE_REQUIRED: "approval_required",
    AgentRunSequentialCommandResultState.CHALLENGE_EXPIRED: "challenge_expired",
    AgentRunSequentialCommandResultState.APPROVAL_DENIED: "approval_denied",
    AgentRunSequentialCommandResultState.DUPLICATE_IN_PROGRESS: "duplicate_in_progress",
    AgentRunSequentialCommandResultState.DUPLICATE_COMPLETED: "duplicate_completed",
    AgentRunSequentialCommandResultState.DUPLICATE_FAILED: "duplicate_failed",
    AgentRunSequentialCommandResultState.IDEMPOTENCY_CONFLICT: "idempotency_conflict",
    AgentRunSequentialCommandResultState.ALREADY_RUNNING: "already_running",
    AgentRunSequentialCommandResultState.CANCELLATION_IN_PROGRESS: ("cancellation_in_progress"),
    AgentRunSequentialCommandResultState.REVISION_CONFLICT: ("delegation_revision_changed"),
    AgentRunSequentialCommandResultState.ALREADY_TERMINAL: "already_terminal",
    AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN: "outcome_unknown",
}
_DUPLICATE_BY_STATE = {
    AgentRunSequentialCommandResultState.DUPLICATE_IN_PROGRESS: (
        AgentRunSequentialCommandDuplicateState.IN_PROGRESS
    ),
    AgentRunSequentialCommandResultState.DUPLICATE_COMPLETED: (
        AgentRunSequentialCommandDuplicateState.COMPLETED
    ),
    AgentRunSequentialCommandResultState.DUPLICATE_FAILED: (
        AgentRunSequentialCommandDuplicateState.FAILED
    ),
}
_MODE_LANE_STATES = frozenset(
    {
        AgentRunSequentialCommandResultState.ALREADY_RUNNING,
        AgentRunSequentialCommandResultState.CANCELLATION_IN_PROGRESS,
        AgentRunSequentialCommandResultState.REVISION_CONFLICT,
    }
)
_TERMINAL_LANE_STATES = frozenset(
    {
        AgentRunSequentialCommandResultState.DUPLICATE_COMPLETED,
        AgentRunSequentialCommandResultState.CANCELLED,
        AgentRunSequentialCommandResultState.FAILED,
        AgentRunSequentialCommandResultState.SUCCEEDED,
    }
)
_TERMINAL_LANES = frozenset(
    {
        AgentRunSequentialObservationLaneState.DISABLED,
        AgentRunSequentialObservationLaneState.SUCCEEDED,
        AgentRunSequentialObservationLaneState.FAILED,
        AgentRunSequentialObservationLaneState.OUTCOME_UNKNOWN,
    }
)
_MODE_LANES = frozenset(
    {
        AgentRunSequentialObservationLaneState.DISABLED,
        AgentRunSequentialObservationLaneState.NOT_RECORDED,
    }
)


@dataclass(frozen=True, slots=True, repr=False)
class AgentRunSequentialCommandResult:
    """One exact command result plus its non-wire namespace context.

    No command state alone proves quarantine. Every lifecycle-present state
    permits either quarantine Boolean because the coherent metadata snapshot
    is authoritative; every lifecycle-absent state requires ``false``.
    """

    schema_id: str
    schema_version: int
    state: AgentRunSequentialCommandResultState
    lifecycle_present: bool
    challenge_id: str | None
    invocation_id: str | None
    job_id: str | None
    run_id: str | None
    delegation_id: str | None
    reason_code: str | None
    duplicate_state: AgentRunSequentialCommandDuplicateState | None
    resource_quarantined: bool
    response: AgentRunSequentialResponse | None
    observation_lane_state: AgentRunSequentialObservationLaneState | None
    command_namespace: AgentRunSequentialCommandNamespace

    def __post_init__(self) -> None:
        literal("schema_id", self.schema_id, AGENT_RUN_SEQUENTIAL_COMMAND_RESULT_SCHEMA_ID)
        literal("schema_version", self.schema_version, AGENT_RUN_SEQUENTIAL_SCHEMA_VERSION)
        _require_exact_enum("state", self.state, AgentRunSequentialCommandResultState)
        _require_exact_enum(
            "command_namespace",
            self.command_namespace,
            AgentRunSequentialCommandNamespace,
        )
        if type(self.lifecycle_present) is not bool:
            raise AgentRunSequentialContractValidationError("lifecycle_present must be a Boolean.")
        for field_name in (
            "challenge_id",
            "invocation_id",
            "job_id",
            "run_id",
            "delegation_id",
        ):
            value = getattr(self, field_name)
            if value is not None:
                uuid(field_name, value)
        if self.duplicate_state is not None:
            _require_exact_enum(
                "duplicate_state",
                self.duplicate_state,
                AgentRunSequentialCommandDuplicateState,
            )
        if type(self.resource_quarantined) is not bool:
            raise AgentRunSequentialContractValidationError(
                "resource_quarantined must be a Boolean."
            )
        if self.response is not None and type(self.response) is not AgentRunSequentialResponse:
            raise AgentRunSequentialContractValidationError(
                "response must be an exact sequential response."
            )
        if self.observation_lane_state is not None:
            _require_exact_enum(
                "observation_lane_state",
                self.observation_lane_state,
                AgentRunSequentialObservationLaneState,
            )
        _validate_command_result_matrix(self)

    def to_payload(self) -> dict[str, Any]:
        """Serialize only the exact 14-field wire contract."""

        response = None
        if self.response is not None:
            response = to_json_compatible(self.response.payload)
        return {
            "schema_id": self.schema_id,
            "schema_version": self.schema_version,
            "state": self.state.value,
            "lifecycle_present": self.lifecycle_present,
            "challenge_id": self.challenge_id,
            "invocation_id": self.invocation_id,
            "job_id": self.job_id,
            "run_id": self.run_id,
            "delegation_id": self.delegation_id,
            "reason_code": self.reason_code,
            "duplicate_state": (
                None if self.duplicate_state is None else self.duplicate_state.value
            ),
            "resource_quarantined": self.resource_quarantined,
            "response": response,
            "observation_lane_state": (
                None if self.observation_lane_state is None else self.observation_lane_state.value
            ),
        }

    def __repr__(self) -> str:
        return "<AgentRunSequentialCommandResult redacted>"


def parse_agent_run_sequential_command_result(
    value: Any,
    *,
    command_namespace: AgentRunSequentialCommandNamespace,
) -> AgentRunSequentialCommandResult:
    """Parse one exact JSON result under its start or cancellation context."""

    _require_exact_enum(
        "command_namespace",
        command_namespace,
        AgentRunSequentialCommandNamespace,
    )
    payload = exact_object(
        strict_json_snapshot(value, "sequential command result"),
        _COMMAND_RESULT_FIELDS,
        "sequential command result",
    )
    response_payload = payload["response"]
    return AgentRunSequentialCommandResult(
        schema_id=payload["schema_id"],
        schema_version=payload["schema_version"],
        state=_parse_exact_enum("state", payload["state"], AgentRunSequentialCommandResultState),
        lifecycle_present=payload["lifecycle_present"],
        challenge_id=payload["challenge_id"],
        invocation_id=payload["invocation_id"],
        job_id=payload["job_id"],
        run_id=payload["run_id"],
        delegation_id=payload["delegation_id"],
        reason_code=payload["reason_code"],
        duplicate_state=(
            None
            if payload["duplicate_state"] is None
            else _parse_exact_enum(
                "duplicate_state",
                payload["duplicate_state"],
                AgentRunSequentialCommandDuplicateState,
            )
        ),
        resource_quarantined=payload["resource_quarantined"],
        response=(
            None if response_payload is None else AgentRunSequentialResponse(response_payload)
        ),
        observation_lane_state=(
            None
            if payload["observation_lane_state"] is None
            else _parse_exact_enum(
                "observation_lane_state",
                payload["observation_lane_state"],
                AgentRunSequentialObservationLaneState,
            )
        ),
        command_namespace=command_namespace,
    )


def serialize_agent_run_sequential_command_result(
    value: AgentRunSequentialCommandResult,
) -> dict[str, Any]:
    """Serialize an exact command result without its route context."""

    _require_exact_result(value)
    return value.to_payload()


def revalidate_agent_run_sequential_command_result(
    value: AgentRunSequentialCommandResult,
) -> AgentRunSequentialCommandResult:
    """Prove the exact in-memory value through its closed wire form."""

    _require_exact_result(value)
    snapshot = parse_agent_run_sequential_command_result(
        value.to_payload(),
        command_namespace=value.command_namespace,
    )
    if snapshot != value:
        raise AgentRunSequentialContractValidationError(
            "sequential command result failed exact revalidation."
        )
    return value


def _validate_command_result_matrix(result: AgentRunSequentialCommandResult) -> None:
    state = result.state
    namespace = result.command_namespace
    if namespace is AgentRunSequentialCommandNamespace.START:
        if state in _CANCELLATION_ONLY_STATES:
            raise AgentRunSequentialContractValidationError(
                "result state is unavailable in the start namespace."
            )
    elif state in _START_ONLY_STATES:
        raise AgentRunSequentialContractValidationError(
            "result state is unavailable in the cancellation namespace."
        )

    if state in _LIFECYCLE_FALSE_STATES and result.lifecycle_present:
        raise AgentRunSequentialContractValidationError("result state forbids a lifecycle.")
    if state in _LIFECYCLE_TRUE_STATES and not result.lifecycle_present:
        raise AgentRunSequentialContractValidationError("result state requires a lifecycle.")
    _validate_reason(result)
    expected_duplicate = _DUPLICATE_BY_STATE.get(state)
    if result.duplicate_state is not expected_duplicate:
        raise AgentRunSequentialContractValidationError(
            "duplicate_state is inconsistent with command state."
        )
    _validate_lifecycle_identity(result)
    _validate_response(result)
    _validate_observation_lane(result)


def _validate_reason(result: AgentRunSequentialCommandResult) -> None:
    if result.state is AgentRunSequentialCommandResultState.SUCCEEDED:
        if result.reason_code is not None:
            raise AgentRunSequentialContractValidationError(
                "successful result reason_code must be null."
            )
        return
    if result.state is AgentRunSequentialCommandResultState.CANCELLED:
        accepted = CANCELLATION_REASONS
    elif result.state is AgentRunSequentialCommandResultState.FAILED:
        accepted = FAILURE_REASONS
    else:
        literal("reason_code", result.reason_code, _REASON_BY_STATE[result.state])
        return
    if type(result.reason_code) is not str or result.reason_code not in accepted:
        raise AgentRunSequentialContractValidationError(
            "reason_code is unsupported for command state."
        )


def _validate_lifecycle_identity(result: AgentRunSequentialCommandResult) -> None:
    lifecycle_ids = (result.invocation_id, result.job_id, result.run_id, result.delegation_id)
    if result.lifecycle_present:
        if any(value is None for value in lifecycle_ids):
            raise AgentRunSequentialContractValidationError(
                "lifecycle-present result requires all lifecycle ids."
            )
        if result.command_namespace is AgentRunSequentialCommandNamespace.START:
            if result.challenge_id is None:
                raise AgentRunSequentialContractValidationError(
                    "start lifecycle requires its challenge id."
                )
        elif result.challenge_id is not None:
            raise AgentRunSequentialContractValidationError(
                "cancellation lifecycle forbids a challenge id."
            )
        return

    if any(value is not None for value in (result.job_id, result.run_id, result.delegation_id)):
        raise AgentRunSequentialContractValidationError(
            "lifecycle-absent result forbids Job, Run, and delegation ids."
        )
    pair_required = (
        result.command_namespace is AgentRunSequentialCommandNamespace.START
        and result.state in _START_PRE_LIFECYCLE_PAIR_STATES
    )
    if pair_required:
        if result.challenge_id is None or result.invocation_id is None:
            raise AgentRunSequentialContractValidationError(
                "start result requires its challenge and invocation pair."
            )
    elif result.challenge_id is not None or result.invocation_id is not None:
        raise AgentRunSequentialContractValidationError(
            "result forbids a challenge or invocation identity."
        )
    if result.resource_quarantined:
        raise AgentRunSequentialContractValidationError(
            "lifecycle-absent result cannot prove resource quarantine."
        )


def _validate_response(result: AgentRunSequentialCommandResult) -> None:
    if result.state is AgentRunSequentialCommandResultState.SUCCEEDED:
        if result.response is None:
            raise AgentRunSequentialContractValidationError(
                "successful result requires its transient response."
            )
        assert result.job_id is not None
        assert result.run_id is not None
        if (
            result.response.payload["job_id"] != result.job_id
            or result.response.payload["run_id"] != result.run_id
        ):
            raise AgentRunSequentialContractValidationError(
                "response does not match the command lifecycle."
            )
    elif result.response is not None:
        raise AgentRunSequentialContractValidationError(
            "only the first live successful result may carry a response."
        )


def _validate_observation_lane(result: AgentRunSequentialCommandResult) -> None:
    lane = result.observation_lane_state
    if not result.lifecycle_present:
        if lane is not None:
            raise AgentRunSequentialContractValidationError(
                "lifecycle-absent result forbids an observation lane."
            )
        return
    if lane is None:
        raise AgentRunSequentialContractValidationError(
            "lifecycle-present result requires an observation lane."
        )
    if result.state in _MODE_LANE_STATES and lane not in _MODE_LANES:
        raise AgentRunSequentialContractValidationError(
            "running race result requires the exact mode lane."
        )
    if result.state in _TERMINAL_LANE_STATES and lane not in _TERMINAL_LANES:
        raise AgentRunSequentialContractValidationError(
            "effect-owning terminal result requires a terminal observation lane."
        )


def _require_exact_result(value: Any) -> None:
    if type(value) is not AgentRunSequentialCommandResult:
        raise AgentRunSequentialContractValidationError(
            "result must be an exact AgentRunSequentialCommandResult."
        )


def _require_exact_enum(field_name: str, value: Any, enum_type: type[StrEnum]) -> None:
    if type(value) is not enum_type:
        raise AgentRunSequentialContractValidationError(
            f"{field_name} must be an exact {enum_type.__name__}."
        )


def _parse_exact_enum(field_name: str, value: Any, enum_type: type[StrEnum]) -> Any:
    if type(value) is not str:
        raise AgentRunSequentialContractValidationError(
            f"{field_name} must be a supported exact string."
        )
    try:
        return enum_type(value)
    except ValueError as exc:
        raise AgentRunSequentialContractValidationError(f"{field_name} is unsupported.") from exc

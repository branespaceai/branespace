"""Closed ADR-125 sequential response-construction command results."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AgentRunSequentialPublicResponseDisclosure,
    parse_agent_run_sequential_public_response_disclosure,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialCommandDuplicateState,
    AgentRunSequentialObservationLaneState,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    CANCELLATION_REASONS,
    FAILURE_REASONS,
    AgentRunSequentialContractValidationError,
    exact_object,
    literal,
    strict_json_snapshot,
    uuid,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import to_json_compatible

AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_ID = (
    "agent.run.sequential.command_result.v2"
)
AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_VERSION = 2
AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_MAX_COMMAND_RESULT_BYTES = 4_194_304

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
        "disclosure_disposition",
        "disclosure",
        "observation_lane_state",
    }
)


class AgentRunSequentialResponseConstructionCommandResultState(StrEnum):
    """Closed selected-start state vocabulary for the ADR-125 v2 result."""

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
    ALREADY_TERMINAL = "already_terminal"
    CANCELLED = "cancelled"
    FAILED = "failed"
    OUTCOME_UNKNOWN = "outcome_unknown"
    SUCCEEDED = "succeeded"
    DISCLOSURE_WITHHELD = "disclosure_withheld"
    DISCLOSURE_FAILED = "disclosure_failed"


class AgentRunSequentialDisclosureDisposition(StrEnum):
    """Closed public-disclosure disposition carried by the v2 result."""

    NOT_APPLICABLE = "not_applicable"
    RELEASED = "released"
    WITHHELD = "withheld"
    FAILED = "failed"
    OUTCOME_UNKNOWN = "outcome_unknown"
    NOT_REPLAYED = "not_replayed"


_LIFECYCLE_FALSE_STATES = frozenset(
    {
        AgentRunSequentialResponseConstructionCommandResultState.COMMAND_DENIED,
        AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_REQUIRED,
        AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_EXPIRED,
        AgentRunSequentialResponseConstructionCommandResultState.APPROVAL_DENIED,
        AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_FAILED,
        AgentRunSequentialResponseConstructionCommandResultState.IDEMPOTENCY_CONFLICT,
    }
)
_LIFECYCLE_EITHER_STATES = frozenset(
    {
        AgentRunSequentialResponseConstructionCommandResultState.UNAVAILABLE,
        AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_IN_PROGRESS,
        AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN,
    }
)
_LIFECYCLE_TRUE_STATES = frozenset(AgentRunSequentialResponseConstructionCommandResultState) - (
    _LIFECYCLE_FALSE_STATES | _LIFECYCLE_EITHER_STATES
)
_START_PRE_LIFECYCLE_PAIR_STATES = frozenset(
    {
        AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_REQUIRED,
        AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_EXPIRED,
        AgentRunSequentialResponseConstructionCommandResultState.APPROVAL_DENIED,
        AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_IN_PROGRESS,
    }
)
_REASON_BY_STATE = {
    AgentRunSequentialResponseConstructionCommandResultState.COMMAND_DENIED: ("authority_denied"),
    AgentRunSequentialResponseConstructionCommandResultState.UNAVAILABLE: "unavailable",
    AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_REQUIRED: (
        "approval_required"
    ),
    AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_EXPIRED: (
        "challenge_expired"
    ),
    AgentRunSequentialResponseConstructionCommandResultState.APPROVAL_DENIED: ("approval_denied"),
    AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_IN_PROGRESS: (
        "duplicate_in_progress"
    ),
    AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_COMPLETED: (
        "duplicate_completed"
    ),
    AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_FAILED: ("duplicate_failed"),
    AgentRunSequentialResponseConstructionCommandResultState.IDEMPOTENCY_CONFLICT: (
        "idempotency_conflict"
    ),
    AgentRunSequentialResponseConstructionCommandResultState.ALREADY_RUNNING: ("already_running"),
    AgentRunSequentialResponseConstructionCommandResultState.ALREADY_TERMINAL: ("already_terminal"),
    AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN: ("outcome_unknown"),
    AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_WITHHELD: (
        "disclosure_withheld"
    ),
    AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_FAILED: (
        "disclosure_failed"
    ),
}
_DUPLICATE_BY_STATE = {
    AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_IN_PROGRESS: (
        AgentRunSequentialCommandDuplicateState.IN_PROGRESS
    ),
    AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_COMPLETED: (
        AgentRunSequentialCommandDuplicateState.COMPLETED
    ),
    AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_FAILED: (
        AgentRunSequentialCommandDuplicateState.FAILED
    ),
}
_NOT_REPLAYED_STATES = frozenset(
    {
        AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_IN_PROGRESS,
        AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_COMPLETED,
        AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_FAILED,
        AgentRunSequentialResponseConstructionCommandResultState.ALREADY_RUNNING,
        AgentRunSequentialResponseConstructionCommandResultState.ALREADY_TERMINAL,
    }
)
_MODE_LANE_STATES = frozenset(
    {AgentRunSequentialResponseConstructionCommandResultState.ALREADY_RUNNING}
)
_TERMINAL_LANE_STATES = frozenset(
    {
        AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_COMPLETED,
        AgentRunSequentialResponseConstructionCommandResultState.CANCELLED,
        AgentRunSequentialResponseConstructionCommandResultState.FAILED,
        AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED,
        AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_WITHHELD,
        AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_FAILED,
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
class AgentRunSequentialResponseConstructionCommandResult:
    """One exact selected-start v2 result with transient disclosure custody."""

    schema_id: str
    schema_version: int
    state: AgentRunSequentialResponseConstructionCommandResultState
    lifecycle_present: bool
    challenge_id: str | None
    invocation_id: str | None
    job_id: str | None
    run_id: str | None
    delegation_id: str | None
    reason_code: str | None
    duplicate_state: AgentRunSequentialCommandDuplicateState | None
    resource_quarantined: bool
    disclosure_disposition: AgentRunSequentialDisclosureDisposition
    disclosure: AgentRunSequentialPublicResponseDisclosure | None
    observation_lane_state: AgentRunSequentialObservationLaneState | None

    def __post_init__(self) -> None:
        literal(
            "schema_id",
            self.schema_id,
            AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_ID,
        )
        literal(
            "schema_version",
            self.schema_version,
            AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_VERSION,
        )
        _require_exact_enum(
            "state",
            self.state,
            AgentRunSequentialResponseConstructionCommandResultState,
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
        _require_exact_enum(
            "disclosure_disposition",
            self.disclosure_disposition,
            AgentRunSequentialDisclosureDisposition,
        )
        if self.disclosure is not None and (
            type(self.disclosure) is not AgentRunSequentialPublicResponseDisclosure
        ):
            raise AgentRunSequentialContractValidationError(
                "disclosure must be an exact public response disclosure."
            )
        if self.observation_lane_state is not None:
            _require_exact_enum(
                "observation_lane_state",
                self.observation_lane_state,
                AgentRunSequentialObservationLaneState,
            )
        _validate_command_result_matrix(self)
        _canonical_result_bytes(self)

    def to_payload(self) -> dict[str, Any]:
        """Serialize the exact 15-field wire contract."""

        disclosure = None
        if self.disclosure is not None:
            disclosure = to_json_compatible(self.disclosure.payload)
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
            "disclosure_disposition": self.disclosure_disposition.value,
            "disclosure": disclosure,
            "observation_lane_state": (
                None if self.observation_lane_state is None else self.observation_lane_state.value
            ),
        }

    def __repr__(self) -> str:
        return "<AgentRunSequentialResponseConstructionCommandResult redacted>"


def parse_agent_run_sequential_response_construction_command_result(
    value: Any,
) -> AgentRunSequentialResponseConstructionCommandResult:
    """Parse one exact selected-start v2 result."""

    payload = exact_object(
        strict_json_snapshot(value, "sequential response construction command result"),
        _COMMAND_RESULT_FIELDS,
        "sequential response construction command result",
    )
    disclosure_payload = payload["disclosure"]
    return AgentRunSequentialResponseConstructionCommandResult(
        schema_id=payload["schema_id"],
        schema_version=payload["schema_version"],
        state=_parse_exact_enum(
            "state",
            payload["state"],
            AgentRunSequentialResponseConstructionCommandResultState,
        ),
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
        disclosure_disposition=_parse_exact_enum(
            "disclosure_disposition",
            payload["disclosure_disposition"],
            AgentRunSequentialDisclosureDisposition,
        ),
        disclosure=(
            None
            if disclosure_payload is None
            else parse_agent_run_sequential_public_response_disclosure(disclosure_payload)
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
    )


def serialize_agent_run_sequential_response_construction_command_result(
    value: AgentRunSequentialResponseConstructionCommandResult,
) -> dict[str, Any]:
    """Serialize one exact result as its JSON-compatible wire object."""

    _require_exact_result(value)
    return value.to_payload()


def canonical_agent_run_sequential_response_construction_command_result_bytes(
    value: AgentRunSequentialResponseConstructionCommandResult,
) -> bytes:
    """Return the complete bounded canonical result bytes with no trailing LF."""

    _require_exact_result(value)
    return _canonical_result_bytes(value)


def revalidate_agent_run_sequential_response_construction_command_result(
    value: AgentRunSequentialResponseConstructionCommandResult,
) -> AgentRunSequentialResponseConstructionCommandResult:
    """Prove the exact in-memory value through its closed bounded wire form."""

    _require_exact_result(value)
    snapshot = parse_agent_run_sequential_response_construction_command_result(value.to_payload())
    if snapshot != value:
        raise AgentRunSequentialContractValidationError(
            "sequential response construction command result failed exact revalidation."
        )
    return value


def _validate_command_result_matrix(
    result: AgentRunSequentialResponseConstructionCommandResult,
) -> None:
    state = result.state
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
    _validate_disclosure(result)
    _validate_observation_lane(result)


def _validate_reason(
    result: AgentRunSequentialResponseConstructionCommandResult,
) -> None:
    if result.state is AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED:
        if result.reason_code is not None:
            raise AgentRunSequentialContractValidationError(
                "successful result reason_code must be null."
            )
        return
    if result.state is AgentRunSequentialResponseConstructionCommandResultState.CANCELLED:
        accepted = CANCELLATION_REASONS
    elif result.state is AgentRunSequentialResponseConstructionCommandResultState.FAILED:
        accepted = FAILURE_REASONS
    else:
        literal("reason_code", result.reason_code, _REASON_BY_STATE[result.state])
        return
    if type(result.reason_code) is not str or result.reason_code not in accepted:
        raise AgentRunSequentialContractValidationError(
            "reason_code is unsupported for command state."
        )


def _validate_lifecycle_identity(
    result: AgentRunSequentialResponseConstructionCommandResult,
) -> None:
    lifecycle_ids = (
        result.invocation_id,
        result.job_id,
        result.run_id,
        result.delegation_id,
    )
    if result.lifecycle_present:
        if result.challenge_id is None or any(value is None for value in lifecycle_ids):
            raise AgentRunSequentialContractValidationError(
                "lifecycle-present result requires its challenge and all lifecycle ids."
            )
        return

    if any(value is not None for value in (result.job_id, result.run_id, result.delegation_id)):
        raise AgentRunSequentialContractValidationError(
            "lifecycle-absent result forbids Job, Run, and delegation ids."
        )
    pair_required = result.state in _START_PRE_LIFECYCLE_PAIR_STATES
    if pair_required:
        if result.challenge_id is None or result.invocation_id is None:
            raise AgentRunSequentialContractValidationError(
                "pre-lifecycle result requires its challenge and invocation pair."
            )
    elif result.challenge_id is not None or result.invocation_id is not None:
        raise AgentRunSequentialContractValidationError(
            "result forbids a challenge or invocation identity."
        )
    if result.resource_quarantined:
        raise AgentRunSequentialContractValidationError(
            "lifecycle-absent result cannot prove resource quarantine."
        )


def _validate_disclosure(
    result: AgentRunSequentialResponseConstructionCommandResult,
) -> None:
    state = result.state
    disposition = result.disclosure_disposition
    if state is AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED:
        accepted = frozenset({AgentRunSequentialDisclosureDisposition.RELEASED})
    elif state is AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_WITHHELD:
        accepted = frozenset({AgentRunSequentialDisclosureDisposition.WITHHELD})
    elif state is AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_FAILED:
        accepted = frozenset({AgentRunSequentialDisclosureDisposition.FAILED})
    elif state is AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN:
        accepted = frozenset(
            {
                AgentRunSequentialDisclosureDisposition.NOT_APPLICABLE,
                AgentRunSequentialDisclosureDisposition.OUTCOME_UNKNOWN,
            }
        )
    elif state in _NOT_REPLAYED_STATES:
        accepted = frozenset({AgentRunSequentialDisclosureDisposition.NOT_REPLAYED})
    else:
        accepted = frozenset({AgentRunSequentialDisclosureDisposition.NOT_APPLICABLE})
    if disposition not in accepted:
        raise AgentRunSequentialContractValidationError(
            "disclosure_disposition is inconsistent with command state."
        )
    if disposition is AgentRunSequentialDisclosureDisposition.OUTCOME_UNKNOWN and (
        not result.lifecycle_present
    ):
        raise AgentRunSequentialContractValidationError(
            "construction outcome uncertainty requires a lifecycle."
        )
    released = disposition is AgentRunSequentialDisclosureDisposition.RELEASED
    if released != (result.disclosure is not None):
        raise AgentRunSequentialContractValidationError(
            "disclosure is required if and only if its disposition is released."
        )


def _validate_observation_lane(
    result: AgentRunSequentialResponseConstructionCommandResult,
) -> None:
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
    terminal_required = result.state in _TERMINAL_LANE_STATES or (
        result.state is AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN
        and result.disclosure_disposition is AgentRunSequentialDisclosureDisposition.OUTCOME_UNKNOWN
    )
    if terminal_required and lane not in _TERMINAL_LANES:
        raise AgentRunSequentialContractValidationError(
            "terminal result requires a terminal observation lane."
        )


def _canonical_result_bytes(
    value: AgentRunSequentialResponseConstructionCommandResult,
) -> bytes:
    try:
        encoded = canonical_json_bytes(value.to_payload())
    except Exception as exc:
        raise AgentRunSequentialContractValidationError(
            "sequential response construction command result is not canonical JSON."
        ) from exc
    if len(encoded) > AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_MAX_COMMAND_RESULT_BYTES:
        raise AgentRunSequentialContractValidationError(
            "sequential response construction command result exceeds its byte limit."
        )
    return encoded


def _require_exact_result(value: Any) -> None:
    if type(value) is not AgentRunSequentialResponseConstructionCommandResult:
        raise AgentRunSequentialContractValidationError(
            "result must be an exact AgentRunSequentialResponseConstructionCommandResult."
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
    parsed = None
    failed = False
    try:
        parsed = enum_type(value)
    except ValueError:
        failed = True
    if failed or parsed is None:
        value = None
        raise AgentRunSequentialContractValidationError(f"{field_name} is unsupported.") from None
    return parsed

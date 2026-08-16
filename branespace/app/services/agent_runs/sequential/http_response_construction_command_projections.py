"""Metadata-only ADR-125 HTTP selected-start projections."""

from __future__ import annotations

from branespace.app.services.agent_runs.sequential.http_command_metadata import (
    SequentialHttpDurableMetadataState,
    SequentialHttpMetadataReadPurpose,
)
from branespace.app.services.agent_runs.sequential.http_response_construction_metadata import (
    SequentialHttpResponseConstructionMetadataEvidence,
    revalidate_sequential_http_response_construction_metadata,
)
from branespace.kernel.domain.agents.sequential_command_results import (
    AgentRunSequentialCommandDuplicateState,
    AgentRunSequentialObservationLaneState,
)
from branespace.kernel.domain.agents.sequential_http_idempotency import (
    SequentialHttpConstructionStartIdempotencyInput,
)
from branespace.kernel.domain.agents.sequential_response_construction_command_results import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_VERSION,
    AgentRunSequentialDisclosureDisposition,
    AgentRunSequentialResponseConstructionCommandResult,
    AgentRunSequentialResponseConstructionCommandResultState,
    parse_agent_run_sequential_response_construction_command_result,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyReservationState,
)


class SequentialHttpResponseConstructionCommandProjectionError(ValueError):
    """Selected-v2 durable metadata cannot prove the requested projection."""


_STRICT_TERMINAL_LANES = frozenset(
    {
        AgentRunSequentialObservationLaneState.DISABLED,
        AgentRunSequentialObservationLaneState.SUCCEEDED,
        AgentRunSequentialObservationLaneState.FAILED,
        AgentRunSequentialObservationLaneState.OUTCOME_UNKNOWN,
    }
)


def sequential_http_response_construction_unavailable_result() -> (
    AgentRunSequentialResponseConstructionCommandResult
):
    """Return the identity-free selected-v2 unavailable result."""

    return _result(
        state=AgentRunSequentialResponseConstructionCommandResultState.UNAVAILABLE,
    )


def project_sequential_http_response_construction_reservation(
    *,
    reservation_state: CommandIdempotencyReservationState,
    command_input: SequentialHttpConstructionStartIdempotencyInput,
    evidence: SequentialHttpResponseConstructionMetadataEvidence | None = None,
) -> AgentRunSequentialResponseConstructionCommandResult:
    """Project a non-fresh reservation without replaying construction or bytes."""

    input_candidate = command_input
    del command_input
    exact_input = _exact_input_or_none(input_candidate)
    del input_candidate
    if exact_input is None:
        del reservation_state, evidence
        raise SequentialHttpResponseConstructionCommandProjectionError(
            "construction start input is unavailable."
        ) from None
    if type(reservation_state) is not CommandIdempotencyReservationState:
        del reservation_state, evidence, exact_input
        raise SequentialHttpResponseConstructionCommandProjectionError(
            "construction reservation state must be exact."
        ) from None
    if reservation_state is CommandIdempotencyReservationState.CONFLICT:
        return _result(
            state=(AgentRunSequentialResponseConstructionCommandResultState.IDEMPOTENCY_CONFLICT),
        )
    if reservation_state is CommandIdempotencyReservationState.DUPLICATE_FAILED:
        return _result(
            state=AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_FAILED,
        )
    if reservation_state is CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS:
        exact = _evidence_or_none(
            evidence,
            command_input=exact_input,
            purpose=SequentialHttpMetadataReadPurpose.DUPLICATE_IN_PROGRESS,
        )
        return _result(
            state=(AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_IN_PROGRESS),
            evidence=exact if exact is not None and exact.lifecycle_present else None,
            retain_start_pair=True,
            command_input=exact_input,
        )
    if reservation_state is CommandIdempotencyReservationState.DUPLICATE_COMPLETED:
        exact = _evidence_or_none(
            evidence,
            command_input=exact_input,
            purpose=SequentialHttpMetadataReadPurpose.DUPLICATE_COMPLETED,
        )
        if (
            exact is None
            or exact.state is not SequentialHttpDurableMetadataState.COMPLETED
            or not exact.lifecycle_present
            or exact.observation_lane_state not in _STRICT_TERMINAL_LANES
        ):
            return sequential_http_response_construction_unavailable_result()
        return _result(
            state=AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_COMPLETED,
            evidence=exact,
        )
    del reservation_state, evidence, exact_input
    raise SequentialHttpResponseConstructionCommandProjectionError(
        "fresh construction reservations cannot use duplicate projection."
    ) from None


def project_sequential_http_response_construction_fresh_classification(
    *,
    command_input: SequentialHttpConstructionStartIdempotencyInput,
    evidence: SequentialHttpResponseConstructionMetadataEvidence,
) -> AgentRunSequentialResponseConstructionCommandResult:
    """Map one fresh CAS-loser or owner-missing read through the closed race table."""

    input_candidate = command_input
    evidence_candidate = evidence
    del command_input, evidence
    exact_input = _exact_input_or_none(input_candidate)
    del input_candidate
    if exact_input is None:
        del evidence_candidate
        raise SequentialHttpResponseConstructionCommandProjectionError(
            "construction start input is unavailable."
        ) from None
    exact = _evidence_or_none(
        evidence_candidate,
        command_input=exact_input,
        purpose=SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION,
    )
    del evidence_candidate
    if exact is None:
        del exact, exact_input
        raise SequentialHttpResponseConstructionCommandProjectionError(
            "construction classification is unavailable."
        ) from None
    if exact.state is SequentialHttpDurableMetadataState.RUNNING:
        return _result(
            state=AgentRunSequentialResponseConstructionCommandResultState.ALREADY_RUNNING,
            evidence=exact,
        )
    if exact.state in {
        SequentialHttpDurableMetadataState.COMPLETED,
        SequentialHttpDurableMetadataState.FAILED,
        SequentialHttpDurableMetadataState.CANCELLED,
    }:
        return _result(
            state=AgentRunSequentialResponseConstructionCommandResultState.ALREADY_TERMINAL,
            evidence=exact,
        )
    if exact.state is SequentialHttpDurableMetadataState.CHALLENGE_EXPIRED:
        return _result(
            state=AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_EXPIRED,
            retain_start_pair=True,
            command_input=exact_input,
        )
    if exact.state is SequentialHttpDurableMetadataState.PROVEN_NO_LIFECYCLE:
        return sequential_http_response_construction_unavailable_result()
    return project_sequential_http_response_construction_outcome_unknown(
        command_input=exact_input,
        evidence=exact,
    )


def project_sequential_http_response_construction_outcome_unknown(
    *,
    command_input: SequentialHttpConstructionStartIdempotencyInput,
    evidence: SequentialHttpResponseConstructionMetadataEvidence | None,
) -> AgentRunSequentialResponseConstructionCommandResult:
    """Withhold content and retain identity only when one lifecycle was proven."""

    input_candidate = command_input
    evidence_candidate = evidence
    del command_input, evidence
    exact_input = _exact_input_or_none(input_candidate)
    del input_candidate
    if exact_input is None:
        del evidence_candidate
        raise SequentialHttpResponseConstructionCommandProjectionError(
            "construction start input is unavailable."
        ) from None
    candidate_purpose = (
        evidence_candidate.purpose
        if type(evidence_candidate) is SequentialHttpResponseConstructionMetadataEvidence
        else None
    )
    accepted_purpose = (
        candidate_purpose
        if (
            candidate_purpose is SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION
            or candidate_purpose is SequentialHttpMetadataReadPurpose.FRESH_OUTCOME_UNKNOWN
        )
        else SequentialHttpMetadataReadPurpose.FRESH_OUTCOME_UNKNOWN
    )
    exact = _evidence_or_none(
        evidence_candidate,
        command_input=exact_input,
        purpose=accepted_purpose,
    )
    del candidate_purpose, evidence_candidate
    return _result(
        state=AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN,
        evidence=exact if exact is not None and exact.lifecycle_present else None,
    )


def _evidence_or_none(
    value: object,
    *,
    command_input: SequentialHttpConstructionStartIdempotencyInput,
    purpose: SequentialHttpMetadataReadPurpose,
) -> SequentialHttpResponseConstructionMetadataEvidence | None:
    candidate = value
    input_candidate = command_input
    requested_purpose = purpose
    del value, command_input, purpose
    if candidate is None:
        del candidate, input_candidate, requested_purpose
        return None
    result: SequentialHttpResponseConstructionMetadataEvidence | None = None
    try:
        result = revalidate_sequential_http_response_construction_metadata(
            candidate,
            command_input=input_candidate,
            purpose=requested_purpose,
        )
    except Exception:
        result = None
    del candidate, input_candidate, requested_purpose
    return result


def _result(
    *,
    state: AgentRunSequentialResponseConstructionCommandResultState,
    evidence: SequentialHttpResponseConstructionMetadataEvidence | None = None,
    retain_start_pair: bool = False,
    command_input: SequentialHttpConstructionStartIdempotencyInput | None = None,
) -> AgentRunSequentialResponseConstructionCommandResult:
    lifecycle = evidence is not None and evidence.lifecycle_present
    pair = (
        not lifecycle
        and retain_start_pair
        and type(command_input) is SequentialHttpConstructionStartIdempotencyInput
    )
    challenge_id = (
        evidence.challenge_id if lifecycle else command_input.challenge_id if pair else None
    )
    invocation_id = (
        evidence.invocation_id if lifecycle else command_input.invocation_id if pair else None
    )
    duplicate = {
        AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_IN_PROGRESS: (
            AgentRunSequentialCommandDuplicateState.IN_PROGRESS.value
        ),
        AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_COMPLETED: (
            AgentRunSequentialCommandDuplicateState.COMPLETED.value
        ),
        AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_FAILED: (
            AgentRunSequentialCommandDuplicateState.FAILED.value
        ),
    }.get(state)
    disposition = (
        AgentRunSequentialDisclosureDisposition.NOT_REPLAYED
        if state
        in {
            AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_IN_PROGRESS,
            AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_COMPLETED,
            AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_FAILED,
            AgentRunSequentialResponseConstructionCommandResultState.ALREADY_RUNNING,
            AgentRunSequentialResponseConstructionCommandResultState.ALREADY_TERMINAL,
        }
        else AgentRunSequentialDisclosureDisposition.NOT_APPLICABLE
    )
    reason = {
        AgentRunSequentialResponseConstructionCommandResultState.UNAVAILABLE: "unavailable",
        AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_IN_PROGRESS: (
            "duplicate_in_progress"
        ),
        AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_COMPLETED: (
            "duplicate_completed"
        ),
        AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_FAILED: (
            "duplicate_failed"
        ),
        AgentRunSequentialResponseConstructionCommandResultState.IDEMPOTENCY_CONFLICT: (
            "idempotency_conflict"
        ),
        AgentRunSequentialResponseConstructionCommandResultState.ALREADY_RUNNING: (
            "already_running"
        ),
        AgentRunSequentialResponseConstructionCommandResultState.ALREADY_TERMINAL: (
            "already_terminal"
        ),
        AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_EXPIRED: (
            "challenge_expired"
        ),
        AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN: (
            "outcome_unknown"
        ),
    }[state]
    return parse_agent_run_sequential_response_construction_command_result(
        {
            "schema_id": (AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_ID),
            "schema_version": (
                AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_VERSION
            ),
            "state": state.value,
            "lifecycle_present": lifecycle,
            "challenge_id": challenge_id,
            "invocation_id": invocation_id,
            "job_id": evidence.job_id if lifecycle else None,
            "run_id": evidence.run_id if lifecycle else None,
            "delegation_id": evidence.delegation_id if lifecycle else None,
            "reason_code": reason,
            "duplicate_state": duplicate,
            "resource_quarantined": evidence.resource_quarantined if lifecycle else False,
            "disclosure_disposition": disposition.value,
            "disclosure": None,
            "observation_lane_state": (
                evidence.observation_lane_state.value if lifecycle else None
            ),
        }
    )


def _exact_input(
    value: object,
) -> SequentialHttpConstructionStartIdempotencyInput:
    candidate = value
    del value
    if type(candidate) is not SequentialHttpConstructionStartIdempotencyInput:
        del candidate
        raise SequentialHttpResponseConstructionCommandProjectionError(
            "construction start input must be exact."
        ) from None
    snapshot: SequentialHttpConstructionStartIdempotencyInput | None = None
    malformed = False
    coherent = False
    try:
        snapshot = SequentialHttpConstructionStartIdempotencyInput(candidate.payload)
        coherent = snapshot == candidate
    except Exception:
        malformed = True
    if malformed:
        del candidate, snapshot, coherent
        raise SequentialHttpResponseConstructionCommandProjectionError(
            "construction start input is invalid."
        ) from None
    if not coherent:
        del candidate, snapshot, coherent
        raise SequentialHttpResponseConstructionCommandProjectionError(
            "construction start input drifted."
        ) from None
    result = candidate
    del candidate, snapshot, coherent
    return result


def _exact_input_or_none(
    value: object,
) -> SequentialHttpConstructionStartIdempotencyInput | None:
    candidate = value
    del value
    result: SequentialHttpConstructionStartIdempotencyInput | None = None
    try:
        result = _exact_input(candidate)
    except Exception:
        result = None
    del candidate
    return result


__all__ = (
    "SequentialHttpResponseConstructionCommandProjectionError",
    "project_sequential_http_response_construction_fresh_classification",
    "project_sequential_http_response_construction_outcome_unknown",
    "project_sequential_http_response_construction_reservation",
    "sequential_http_response_construction_unavailable_result",
)

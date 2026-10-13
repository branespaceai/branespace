"""Transport-neutral non-construction projection for selected ADR-125 Runs."""

from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass
from typing import NoReturn

from branespace.app.services.agents.runs.sequential.execution.coordinator.results import (
    SequentialAgentRunExecutionResult,
)
from branespace.app.services.agents.runs.sequential.execution.foreground.command_projection import (
    _SequentialExecutionStrictReadbackEvidence,
    _strictly_read_sequential_execution_evidence,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallenge,
    SequentialRunResponseConstructionSupervisedChallengeInvalidationCode,
    revalidate_sequential_run_response_construction_supervised_challenge,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_VERSION,
    AgentRunSequentialDisclosureDisposition,
    AgentRunSequentialResponseConstructionCommandResult,
    AgentRunSequentialResponseConstructionCommandResultState,
    revalidate_agent_run_sequential_response_construction_command_result,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialObservationLaneState,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import uuid
from branespace.kernel.domain.agents.sequential.contracts.sequential_lifecycle_contracts import (
    AgentRunSequentialResponse,
)

_PROJECTION_INVALID = "selected sequential Run command-result projection is invalid."
_STRICT_SUCCESS_UNAVAILABLE = "selected sequential Run strict-success marker is unavailable."
_SESSION_TERMINAL_EVIDENCE_GUARD = object()

_IDENTITY_FREE_PRE_LIFECYCLE_STATES = frozenset(
    {
        AgentRunSequentialResponseConstructionCommandResultState.COMMAND_DENIED,
        AgentRunSequentialResponseConstructionCommandResultState.UNAVAILABLE,
        AgentRunSequentialResponseConstructionCommandResultState.IDEMPOTENCY_CONFLICT,
        AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN,
    }
)
_CHALLENGE_PRE_LIFECYCLE_STATES = frozenset(
    {
        AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_REQUIRED,
        AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_EXPIRED,
        AgentRunSequentialResponseConstructionCommandResultState.APPROVAL_DENIED,
    }
)
_PRE_LIFECYCLE_REASONS = {
    AgentRunSequentialResponseConstructionCommandResultState.COMMAND_DENIED: ("authority_denied"),
    AgentRunSequentialResponseConstructionCommandResultState.UNAVAILABLE: "unavailable",
    AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_REQUIRED: (
        "approval_required"
    ),
    AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_EXPIRED: (
        "challenge_expired"
    ),
    AgentRunSequentialResponseConstructionCommandResultState.APPROVAL_DENIED: ("approval_denied"),
    AgentRunSequentialResponseConstructionCommandResultState.IDEMPOTENCY_CONFLICT: (
        "idempotency_conflict"
    ),
    AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN: ("outcome_unknown"),
}
_NON_SUCCESS_EXECUTION_STATES = frozenset(
    {
        AgentRunSequentialResponseConstructionCommandResultState.CANCELLED,
        AgentRunSequentialResponseConstructionCommandResultState.FAILED,
        AgentRunSequentialResponseConstructionCommandResultState.UNAVAILABLE,
        AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN,
    }
)
_APPROVAL_DENIAL_INVALIDATION_CODES = frozenset(
    {
        SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.GENERATION_CHANGED,
        SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED,
        SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.COMPUTER_BINDING_CHANGED,
        SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.POLICY_CHANGED,
        SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.LIMITS_CHANGED,
        SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.PREDICATE_CHANGED,
        SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.PRESENTER_DENIED,
        SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.MEMORY_OWNER_UNAVAILABLE,
        SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.RESPONSE_CONSTRUCTION_CHANGED,
    }
)

# Duplicate and inspection projection remains intentionally absent until the
# selected path has an exact v2 start/idempotency evidence contract. The
# existing HTTP metadata reader is correlated only to the v1 start input.


class SequentialResponseConstructionCommandProjectionError(ValueError):
    """An input cannot prove one exact selected-v2 public result."""

    def __init__(self) -> None:
        super().__init__(_PROJECTION_INVALID)


@dataclass(frozen=True, slots=True, repr=False, init=False)
class _SequentialResponseConstructionSessionTerminalEvidence:
    challenge_id: str
    invocation_id: str
    job_id: str
    run_id: str
    delegation_id: str
    resource_quarantined: bool
    observation_lane_state: AgentRunSequentialObservationLaneState

    def __init__(self, *, _guard: object, **values: object) -> None:
        names = (
            "challenge_id",
            "invocation_id",
            "job_id",
            "run_id",
            "delegation_id",
            "resource_quarantined",
            "observation_lane_state",
        )
        if (
            _guard is not _SESSION_TERMINAL_EVIDENCE_GUARD
            or set(values) != set(names)
            or type(values["resource_quarantined"]) is not bool
            or type(values["observation_lane_state"]) is not AgentRunSequentialObservationLaneState
        ):
            del _guard, values
            raise TypeError(_PROJECTION_INVALID) from None
        invalid = False
        try:
            for name in names[:5]:
                uuid(name, values[name])
        except BaseException:
            invalid = True
        if invalid:
            del _guard, values, names
            raise TypeError(_PROJECTION_INVALID) from None
        for name in names:
            object.__setattr__(self, name, values[name])

    def __repr__(self) -> str:
        return "<selected v2 session terminal evidence content-free>"


@dataclass(frozen=True, slots=True, repr=False)
class SequentialResponseConstructionRequired:
    """Response-free proof that strict success may enter construction next."""

    challenge_id: str
    invocation_id: str
    job_id: str
    run_id: str
    delegation_id: str
    resource_quarantined: bool
    observation_lane_state: AgentRunSequentialObservationLaneState

    def __post_init__(self) -> None:
        invalid = False
        try:
            for field_name in (
                "challenge_id",
                "invocation_id",
                "job_id",
                "run_id",
                "delegation_id",
            ):
                uuid(field_name, getattr(self, field_name))
        except BaseException:
            invalid = True
        field_name = None
        if invalid:
            raise TypeError(_STRICT_SUCCESS_UNAVAILABLE)
        if (
            type(self.resource_quarantined) is not bool
            or type(self.observation_lane_state) is not AgentRunSequentialObservationLaneState
            or self.observation_lane_state
            not in {
                AgentRunSequentialObservationLaneState.DISABLED,
                AgentRunSequentialObservationLaneState.SUCCEEDED,
                AgentRunSequentialObservationLaneState.FAILED,
                AgentRunSequentialObservationLaneState.OUTCOME_UNKNOWN,
            }
        ):
            raise TypeError(_STRICT_SUCCESS_UNAVAILABLE)

    def __repr__(self) -> str:
        return "<SequentialResponseConstructionRequired content-free>"

    def __copy__(self) -> NoReturn:
        raise TypeError(_STRICT_SUCCESS_UNAVAILABLE)

    def __deepcopy__(self, memo: object) -> NoReturn:
        del memo
        raise TypeError(_STRICT_SUCCESS_UNAVAILABLE)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_STRICT_SUCCESS_UNAVAILABLE)

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError(_STRICT_SUCCESS_UNAVAILABLE)


def project_sequential_response_construction_pre_lifecycle_result(
    *,
    state: AgentRunSequentialResponseConstructionCommandResultState,
    challenge: SequentialRunResponseConstructionSupervisedChallenge | None = None,
) -> AgentRunSequentialResponseConstructionCommandResult:
    """Project one exact selected-v2 refusal before lifecycle creation."""

    if type(state) is not AgentRunSequentialResponseConstructionCommandResultState:
        state = None
        challenge = None
        raise SequentialResponseConstructionCommandProjectionError
    challenge_id: str | None = None
    invocation_id: str | None = None
    if state in _IDENTITY_FREE_PRE_LIFECYCLE_STATES:
        if challenge is not None:
            challenge = None
            raise SequentialResponseConstructionCommandProjectionError
    elif state in _CHALLENGE_PRE_LIFECYCLE_STATES:
        challenge_invalid = False
        exact = None
        try:
            exact = _pre_lifecycle_challenge(challenge, state=state)
        except SequentialResponseConstructionCommandProjectionError:
            challenge_invalid = True
        challenge = None
        if challenge_invalid or exact is None:
            exact = None
            raise SequentialResponseConstructionCommandProjectionError
        challenge_id = exact.challenge_id
        invocation_id = exact.payload["invocation_id"]
        exact = None
    else:
        challenge = None
        raise SequentialResponseConstructionCommandProjectionError
    return _result(
        state=state,
        lifecycle_present=False,
        challenge_id=challenge_id,
        invocation_id=invocation_id,
        job_id=None,
        run_id=None,
        delegation_id=None,
        reason_code=_PRE_LIFECYCLE_REASONS[state],
        resource_quarantined=False,
        observation_lane_state=None,
    )


def project_sequential_response_construction_execution_result(
    *,
    inspection_reader,
    consumed_challenge: SequentialRunResponseConstructionSupervisedChallenge,
    execution: SequentialAgentRunExecutionResult,
) -> AgentRunSequentialResponseConstructionCommandResult | SequentialResponseConstructionRequired:
    """Project strict non-success or mark exact strict success for construction."""

    if not callable(getattr(inspection_reader, "read_sequential_inspection_snapshot", None)):
        inspection_reader = None
        consumed_challenge = None
        execution = None
        raise SequentialResponseConstructionCommandProjectionError
    challenge_invalid = False
    challenge = None
    try:
        challenge = _consumed_challenge(consumed_challenge, execution=execution)
    except SequentialResponseConstructionCommandProjectionError:
        challenge_invalid = True
    consumed_challenge = None
    if challenge_invalid or challenge is None:
        challenge = None
        execution = None
        raise SequentialResponseConstructionCommandProjectionError
    readback_failed = False
    evidence = None
    try:
        evidence = _strictly_read_sequential_execution_evidence(
            inspection_reader=inspection_reader,
            invocation_id=challenge.payload["invocation_id"],
            memory_mode=challenge.payload["memory_mode"],
            execution=execution,
        )
    except BaseException:
        readback_failed = True
    inspection_reader = None
    execution = None
    if readback_failed or evidence is None:
        challenge = None
        evidence = None
        return _preconstruction_outcome_unknown()
    projection_failed = False
    projected = None
    try:
        projected = _project_execution_evidence(evidence, challenge=challenge)
    except BaseException:
        projection_failed = True
    evidence = None
    challenge = None
    if projection_failed or projected is None:
        return _preconstruction_outcome_unknown()
    return projected


def _pre_lifecycle_challenge(
    value: object,
    *,
    state: AgentRunSequentialResponseConstructionCommandResultState,
) -> SequentialRunResponseConstructionSupervisedChallenge:
    exact = None
    valid = False
    invalid = False
    try:
        exact = revalidate_sequential_run_response_construction_supervised_challenge(value)
        valid = {
            AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_REQUIRED: (
                exact.state is SequentialRunSupervisedChallengeState.PREPARED
            ),
            AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_EXPIRED: (
                exact.state is SequentialRunSupervisedChallengeState.EXPIRED
            ),
            AgentRunSequentialResponseConstructionCommandResultState.APPROVAL_DENIED: (
                exact.state is SequentialRunSupervisedChallengeState.INVALIDATED
                and exact.invalidation_code in _APPROVAL_DENIAL_INVALIDATION_CODES
            ),
        }[state]
    except BaseException:
        invalid = True
    value = None
    if invalid or not valid:
        exact = None
        raise SequentialResponseConstructionCommandProjectionError
    if exact is None:
        raise SequentialResponseConstructionCommandProjectionError
    return exact


def _consumed_challenge(
    value: object,
    *,
    execution: object,
) -> SequentialRunResponseConstructionSupervisedChallenge:
    exact = None
    invalid = False
    try:
        exact = revalidate_sequential_run_response_construction_supervised_challenge(value)
        invalid = (
            exact.state is not SequentialRunSupervisedChallengeState.CONSUMED
            or type(execution) is not SequentialAgentRunExecutionResult
            or type(execution.job_id) is not str
            or type(execution.run_id) is not str
            or exact.payload["job_id"] != execution.job_id
            or exact.payload["run_id"] != execution.run_id
        )
    except BaseException:
        invalid = True
    value = None
    execution = None
    if invalid:
        exact = None
        raise SequentialResponseConstructionCommandProjectionError
    if exact is None:
        raise SequentialResponseConstructionCommandProjectionError
    return exact


def _project_execution_evidence(
    evidence: object,
    *,
    challenge: SequentialRunResponseConstructionSupervisedChallenge,
) -> AgentRunSequentialResponseConstructionCommandResult | SequentialResponseConstructionRequired:
    if (
        type(evidence) is not _SequentialExecutionStrictReadbackEvidence
        or type(evidence.state) is not str
        or type(evidence.lifecycle_present) is not bool
        or (evidence.reason_code is not None and type(evidence.reason_code) is not str)
    ):
        raise SequentialResponseConstructionCommandProjectionError
    if not evidence.lifecycle_present:
        if (
            evidence.state not in {"unavailable", "outcome_unknown"}
            or any(
                value is not None
                for value in (
                    evidence.invocation_id,
                    evidence.job_id,
                    evidence.run_id,
                    evidence.delegation_id,
                    evidence.response,
                    evidence.observation_lane_state,
                )
            )
            or evidence.resource_quarantined is not False
        ):
            raise SequentialResponseConstructionCommandProjectionError
        return _result(
            state=AgentRunSequentialResponseConstructionCommandResultState(evidence.state),
            lifecycle_present=False,
            challenge_id=None,
            invocation_id=None,
            job_id=None,
            run_id=None,
            delegation_id=None,
            reason_code=evidence.reason_code,
            resource_quarantined=False,
            observation_lane_state=None,
        )

    for value in (
        evidence.invocation_id,
        evidence.job_id,
        evidence.run_id,
        evidence.delegation_id,
    ):
        if type(value) is not str:
            raise SequentialResponseConstructionCommandProjectionError
    lane = _lane(evidence.observation_lane_state)
    if (
        evidence.invocation_id != challenge.payload["invocation_id"]
        or evidence.job_id != challenge.payload["job_id"]
        or evidence.run_id != challenge.payload["run_id"]
        or evidence.delegation_id != challenge.payload["delegation_id"]
        or type(evidence.resource_quarantined) is not bool
    ):
        raise SequentialResponseConstructionCommandProjectionError
    if evidence.state == "succeeded":
        if (
            evidence.reason_code is not None
            or type(evidence.response) is not AgentRunSequentialResponse
            or evidence.response.payload["job_id"] != evidence.job_id
            or evidence.response.payload["run_id"] != evidence.run_id
        ):
            raise SequentialResponseConstructionCommandProjectionError
        return SequentialResponseConstructionRequired(
            challenge_id=challenge.challenge_id,
            invocation_id=evidence.invocation_id,
            job_id=evidence.job_id,
            run_id=evidence.run_id,
            delegation_id=evidence.delegation_id,
            resource_quarantined=evidence.resource_quarantined,
            observation_lane_state=lane,
        )
    if evidence.response is not None:
        raise SequentialResponseConstructionCommandProjectionError
    state = None
    invalid_state = False
    raw_state = evidence.state
    try:
        state = AgentRunSequentialResponseConstructionCommandResultState(raw_state)
    except ValueError:
        invalid_state = True
    raw_state = None
    if invalid_state or state is None:
        evidence = None
        challenge = None
        raise SequentialResponseConstructionCommandProjectionError
    if state not in _NON_SUCCESS_EXECUTION_STATES:
        raise SequentialResponseConstructionCommandProjectionError
    try:
        return _result(
            state=state,
            lifecycle_present=True,
            challenge_id=challenge.challenge_id,
            invocation_id=evidence.invocation_id,
            job_id=evidence.job_id,
            run_id=evidence.run_id,
            delegation_id=evidence.delegation_id,
            reason_code=evidence.reason_code,
            resource_quarantined=evidence.resource_quarantined,
            observation_lane_state=lane,
        )
    except BaseException:
        return _result(
            state=AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN,
            lifecycle_present=True,
            challenge_id=challenge.challenge_id,
            invocation_id=evidence.invocation_id,
            job_id=evidence.job_id,
            run_id=evidence.run_id,
            delegation_id=evidence.delegation_id,
            reason_code="outcome_unknown",
            resource_quarantined=evidence.resource_quarantined,
            observation_lane_state=lane,
        )


def _lane(value: object) -> AgentRunSequentialObservationLaneState:
    if type(value) is not str:
        value = None
        raise SequentialResponseConstructionCommandProjectionError
    lane = None
    invalid = False
    try:
        lane = AgentRunSequentialObservationLaneState(value)
    except ValueError:
        invalid = True
    value = None
    if invalid or lane is None:
        raise SequentialResponseConstructionCommandProjectionError
    return lane


def _preconstruction_outcome_unknown() -> AgentRunSequentialResponseConstructionCommandResult:
    return _result(
        state=AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN,
        lifecycle_present=False,
        challenge_id=None,
        invocation_id=None,
        job_id=None,
        run_id=None,
        delegation_id=None,
        reason_code="outcome_unknown",
        resource_quarantined=False,
        observation_lane_state=None,
    )


def _mint_sequential_response_construction_session_terminal_evidence(
    **values: object,
) -> _SequentialResponseConstructionSessionTerminalEvidence:
    evidence = None
    with suppress(BaseException):
        evidence = _SequentialResponseConstructionSessionTerminalEvidence(
            _guard=_SESSION_TERMINAL_EVIDENCE_GUARD,
            **values,
        )
    values = None
    if evidence is None:
        raise TypeError(_PROJECTION_INVALID) from None
    return evidence


def _project_sequential_response_construction_session_cleanup_terminal(
    evidence: _SequentialResponseConstructionSessionTerminalEvidence,
) -> AgentRunSequentialResponseConstructionCommandResult:
    if type(evidence) is not _SequentialResponseConstructionSessionTerminalEvidence:
        evidence = None
        raise SequentialResponseConstructionCommandProjectionError
    return _result(
        state=AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN,
        lifecycle_present=True,
        challenge_id=evidence.challenge_id,
        invocation_id=evidence.invocation_id,
        job_id=evidence.job_id,
        run_id=evidence.run_id,
        delegation_id=evidence.delegation_id,
        reason_code="outcome_unknown",
        resource_quarantined=evidence.resource_quarantined,
        observation_lane_state=evidence.observation_lane_state,
    )


def _result(
    *,
    state: AgentRunSequentialResponseConstructionCommandResultState,
    lifecycle_present: bool,
    challenge_id: str | None,
    invocation_id: str | None,
    job_id: str | None,
    run_id: str | None,
    delegation_id: str | None,
    reason_code: str | None,
    resource_quarantined: bool,
    observation_lane_state: AgentRunSequentialObservationLaneState | None,
) -> AgentRunSequentialResponseConstructionCommandResult:
    result = AgentRunSequentialResponseConstructionCommandResult(
        schema_id=(AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_ID),
        schema_version=(AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_VERSION),
        state=state,
        lifecycle_present=lifecycle_present,
        challenge_id=challenge_id,
        invocation_id=invocation_id,
        job_id=job_id,
        run_id=run_id,
        delegation_id=delegation_id,
        reason_code=reason_code,
        duplicate_state=None,
        resource_quarantined=resource_quarantined,
        disclosure_disposition=AgentRunSequentialDisclosureDisposition.NOT_APPLICABLE,
        disclosure=None,
        observation_lane_state=observation_lane_state,
    )
    return revalidate_agent_run_sequential_response_construction_command_result(result)


__all__ = (
    "SequentialResponseConstructionCommandProjectionError",
    "SequentialResponseConstructionRequired",
    "project_sequential_response_construction_execution_result",
    "project_sequential_response_construction_pre_lifecycle_result",
)

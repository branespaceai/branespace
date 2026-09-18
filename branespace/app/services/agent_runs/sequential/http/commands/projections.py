"""Exact metadata-only projections for ADR-123 HTTP sequential commands."""

from __future__ import annotations

from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialCommandDuplicateState,
    AgentRunSequentialCommandNamespace,
    AgentRunSequentialCommandResult,
    AgentRunSequentialCommandResultState,
    AgentRunSequentialObservationLaneState,
    parse_agent_run_sequential_command_result,
    revalidate_agent_run_sequential_command_result,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpCancelIdempotencyInput,
    SequentialHttpStartIdempotencyInput,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    AGENT_RUN_SEQUENTIAL_COMMAND_RESULT_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_SCHEMA_VERSION,
    CANCELLATION_REASONS,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyReservationState,
)

from .metadata import (
    SequentialHttpDurableMetadataEvidence,
    SequentialHttpDurableMetadataState,
    SequentialHttpMetadataReadPurpose,
    revalidate_sequential_http_durable_metadata,
)


class SequentialHttpCommandProjectionError(ValueError):
    """Raised when a private result cannot support a public projection."""


_STRICT_TERMINAL_LANES = frozenset(
    {
        AgentRunSequentialObservationLaneState.DISABLED,
        AgentRunSequentialObservationLaneState.SUCCEEDED,
        AgentRunSequentialObservationLaneState.FAILED,
        AgentRunSequentialObservationLaneState.OUTCOME_UNKNOWN,
    }
)


def sequential_http_unavailable_result(
    namespace: AgentRunSequentialCommandNamespace,
) -> AgentRunSequentialCommandResult:
    return _result(
        namespace=namespace,
        state=AgentRunSequentialCommandResultState.UNAVAILABLE,
    )


def project_sequential_http_reservation(
    *,
    reservation_state: CommandIdempotencyReservationState,
    command_input: SequentialHttpStartIdempotencyInput | SequentialHttpCancelIdempotencyInput,
    evidence: SequentialHttpDurableMetadataEvidence | None = None,
) -> AgentRunSequentialCommandResult:
    """Project a non-fresh reservation without replaying any effect or output."""

    namespace = _namespace(command_input)
    if reservation_state is CommandIdempotencyReservationState.CONFLICT:
        return _result(
            namespace=namespace,
            state=AgentRunSequentialCommandResultState.IDEMPOTENCY_CONFLICT,
        )
    if reservation_state is CommandIdempotencyReservationState.DUPLICATE_FAILED:
        return _result(
            namespace=namespace,
            state=AgentRunSequentialCommandResultState.DUPLICATE_FAILED,
        )
    if reservation_state is CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS:
        retained = evidence if evidence is not None and evidence.lifecycle_present else None
        return _result(
            namespace=namespace,
            state=AgentRunSequentialCommandResultState.DUPLICATE_IN_PROGRESS,
            evidence=retained,
            retain_start_pair=True,
            command_input=command_input,
        )
    if reservation_state is CommandIdempotencyReservationState.DUPLICATE_COMPLETED:
        expected = (
            SequentialHttpDurableMetadataState.COMPLETED
            if namespace is AgentRunSequentialCommandNamespace.START
            else SequentialHttpDurableMetadataState.CANCELLED
        )
        if (
            evidence is None
            or evidence.state is not expected
            or not evidence.lifecycle_present
            or evidence.observation_lane_state not in _STRICT_TERMINAL_LANES
        ):
            return sequential_http_unavailable_result(namespace)
        return _result(
            namespace=namespace,
            state=AgentRunSequentialCommandResultState.DUPLICATE_COMPLETED,
            evidence=evidence,
        )
    raise SequentialHttpCommandProjectionError(
        "fresh reservations cannot use duplicate projection."
    )


def project_sequential_http_fresh_classification(
    *,
    command_input: SequentialHttpStartIdempotencyInput | SequentialHttpCancelIdempotencyInput,
    evidence: SequentialHttpDurableMetadataEvidence,
) -> AgentRunSequentialCommandResult:
    """Map one fresh CAS-loser/no-owner read through the closed race table."""

    namespace = _namespace(command_input)
    state = evidence.state
    if namespace is AgentRunSequentialCommandNamespace.START:
        if state is SequentialHttpDurableMetadataState.RUNNING:
            result_state = AgentRunSequentialCommandResultState.ALREADY_RUNNING
        elif state in {
            SequentialHttpDurableMetadataState.COMPLETED,
            SequentialHttpDurableMetadataState.FAILED,
            SequentialHttpDurableMetadataState.CANCELLED,
        }:
            result_state = AgentRunSequentialCommandResultState.ALREADY_TERMINAL
        elif state is SequentialHttpDurableMetadataState.CHALLENGE_EXPIRED:
            return _result(
                namespace=namespace,
                state=AgentRunSequentialCommandResultState.CHALLENGE_EXPIRED,
                retain_start_pair=True,
                command_input=command_input,
            )
        elif state is SequentialHttpDurableMetadataState.PROVEN_NO_LIFECYCLE:
            return sequential_http_unavailable_result(namespace)
        else:
            return project_sequential_http_outcome_unknown(
                command_input=command_input,
                evidence=evidence,
            )
    elif state is SequentialHttpDurableMetadataState.CANCELLATION_IN_PROGRESS:
        result_state = AgentRunSequentialCommandResultState.CANCELLATION_IN_PROGRESS
    elif state is SequentialHttpDurableMetadataState.REVISION_CONFLICT:
        result_state = AgentRunSequentialCommandResultState.REVISION_CONFLICT
    elif state in {
        SequentialHttpDurableMetadataState.COMPLETED,
        SequentialHttpDurableMetadataState.FAILED,
        SequentialHttpDurableMetadataState.CANCELLED,
    }:
        result_state = AgentRunSequentialCommandResultState.ALREADY_TERMINAL
    else:
        return project_sequential_http_outcome_unknown(
            command_input=command_input,
            evidence=evidence,
        )
    return _result(namespace=namespace, state=result_state, evidence=evidence)


def project_sequential_http_outcome_unknown(
    *,
    command_input: SequentialHttpStartIdempotencyInput | SequentialHttpCancelIdempotencyInput,
    evidence: SequentialHttpDurableMetadataEvidence | None,
) -> AgentRunSequentialCommandResult:
    """Withhold output and retain identity only when one lifecycle was proven."""

    return _result(
        namespace=_namespace(command_input),
        state=AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN,
        evidence=(evidence if evidence is not None and evidence.lifecycle_present else None),
    )


def project_sequential_http_cancellation_control_result(
    *,
    command_input: SequentialHttpCancelIdempotencyInput,
    evidence: SequentialHttpDurableMetadataEvidence,
    state: str,
    reason_code: str,
) -> AgentRunSequentialCommandResult:
    """Translate one sanitized live cancellation result through durable truth."""

    if type(command_input) is not SequentialHttpCancelIdempotencyInput:
        raise SequentialHttpCommandProjectionError("cancellation command input must be exact.")
    try:
        if evidence.purpose is not SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION:
            raise ValueError("cancellation read purpose is unsupported.")
        exact = revalidate_sequential_http_durable_metadata(
            evidence,
            command_input=command_input,
            purpose=SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION,
        )
    except AttributeError, TypeError, ValueError:
        exact = None
    if type(state) is not str or type(reason_code) is not str or not reason_code:
        return project_sequential_http_outcome_unknown(
            command_input=command_input,
            evidence=exact,
        )
    if state == "cancelled":
        if (
            exact is not None
            and exact.state is SequentialHttpDurableMetadataState.CANCELLED
            and exact.observation_lane_state in _STRICT_TERMINAL_LANES
            and reason_code in CANCELLATION_REASONS
        ):
            return _result(
                namespace=AgentRunSequentialCommandNamespace.CANCELLATION,
                state=AgentRunSequentialCommandResultState.CANCELLED,
                evidence=exact,
                explicit_reason_code=reason_code,
            )
    elif state == "cancellation_in_progress":
        if (
            exact is not None
            and exact.state is SequentialHttpDurableMetadataState.CANCELLATION_IN_PROGRESS
            and reason_code == "cancellation_in_progress"
        ):
            return _result(
                namespace=AgentRunSequentialCommandNamespace.CANCELLATION,
                state=AgentRunSequentialCommandResultState.CANCELLATION_IN_PROGRESS,
                evidence=exact,
            )
    elif state == "revision_conflict":
        if (
            exact is not None
            and exact.state is SequentialHttpDurableMetadataState.REVISION_CONFLICT
            and reason_code == "delegation_revision_changed"
        ):
            return _result(
                namespace=AgentRunSequentialCommandNamespace.CANCELLATION,
                state=AgentRunSequentialCommandResultState.REVISION_CONFLICT,
                evidence=exact,
            )
    elif state == "already_terminal":
        if (
            exact is not None
            and exact.state
            in {
                SequentialHttpDurableMetadataState.COMPLETED,
                SequentialHttpDurableMetadataState.FAILED,
                SequentialHttpDurableMetadataState.CANCELLED,
            }
            and reason_code == "already_terminal"
        ):
            return _result(
                namespace=AgentRunSequentialCommandNamespace.CANCELLATION,
                state=AgentRunSequentialCommandResultState.ALREADY_TERMINAL,
                evidence=exact,
            )
    elif state == "unavailable":
        return _result(
            namespace=AgentRunSequentialCommandNamespace.CANCELLATION,
            state=AgentRunSequentialCommandResultState.UNAVAILABLE,
            evidence=(exact if exact is not None and exact.lifecycle_present else None),
        )
    elif state == "outcome_unknown":
        return project_sequential_http_outcome_unknown(
            command_input=command_input,
            evidence=exact,
        )
    return project_sequential_http_outcome_unknown(
        command_input=command_input,
        evidence=exact,
    )


def revalidate_sequential_http_fresh_result(
    value: object,
    *,
    command_input: SequentialHttpStartIdempotencyInput | SequentialHttpCancelIdempotencyInput,
) -> AgentRunSequentialCommandResult:
    """Require an exact admitted owner result correlated to the command input."""

    namespace = _namespace(command_input)
    if type(value) is not AgentRunSequentialCommandResult:
        raise SequentialHttpCommandProjectionError("fresh command result must be exact.")
    try:
        result = revalidate_agent_run_sequential_command_result(value)
    except (TypeError, ValueError) as exc:
        raise SequentialHttpCommandProjectionError("fresh command result is invalid.") from exc
    admitted = (
        {
            AgentRunSequentialCommandResultState.SUCCEEDED,
            AgentRunSequentialCommandResultState.FAILED,
            AgentRunSequentialCommandResultState.CANCELLED,
            AgentRunSequentialCommandResultState.ALREADY_RUNNING,
            AgentRunSequentialCommandResultState.ALREADY_TERMINAL,
            AgentRunSequentialCommandResultState.CHALLENGE_EXPIRED,
            AgentRunSequentialCommandResultState.UNAVAILABLE,
            AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN,
        }
        if namespace is AgentRunSequentialCommandNamespace.START
        else {
            AgentRunSequentialCommandResultState.CANCELLED,
            AgentRunSequentialCommandResultState.CANCELLATION_IN_PROGRESS,
            AgentRunSequentialCommandResultState.REVISION_CONFLICT,
            AgentRunSequentialCommandResultState.ALREADY_TERMINAL,
            AgentRunSequentialCommandResultState.UNAVAILABLE,
            AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN,
        }
    )
    if result.command_namespace is not namespace or result.state not in admitted:
        raise SequentialHttpCommandProjectionError("fresh command result state is unsupported.")
    if type(command_input) is SequentialHttpStartIdempotencyInput:
        if result.lifecycle_present and (
            result.challenge_id != command_input.challenge_id
            or result.invocation_id != command_input.invocation_id
        ):
            raise SequentialHttpCommandProjectionError(
                "fresh start lifecycle correlation is unproven."
            )
        if result.state is AgentRunSequentialCommandResultState.CHALLENGE_EXPIRED and (
            result.challenge_id != command_input.challenge_id
            or result.invocation_id != command_input.invocation_id
        ):
            raise SequentialHttpCommandProjectionError(
                "fresh start challenge correlation is unproven."
            )
    elif result.lifecycle_present and (
        result.job_id != command_input.job_id
        or result.run_id != command_input.run_id
        or result.delegation_id != command_input.delegation_id
    ):
        raise SequentialHttpCommandProjectionError(
            "fresh cancellation lifecycle correlation is unproven."
        )
    return result


def sequential_http_outcome_unknown_from_result(
    value: AgentRunSequentialCommandResult,
) -> AgentRunSequentialCommandResult:
    """Conservatively replace any exact fresh result after finalize uncertainty."""

    if type(value) is not AgentRunSequentialCommandResult:
        raise SequentialHttpCommandProjectionError("fresh command result must be exact.")
    result = revalidate_agent_run_sequential_command_result(value)
    payload = result.to_payload()
    payload.update(
        {
            "state": AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN.value,
            "reason_code": "outcome_unknown",
            "duplicate_state": None,
            "response": None,
        }
    )
    if not result.lifecycle_present:
        payload.update(
            {
                "challenge_id": None,
                "invocation_id": None,
                "job_id": None,
                "run_id": None,
                "delegation_id": None,
                "resource_quarantined": False,
                "observation_lane_state": None,
            }
        )
    return parse_agent_run_sequential_command_result(
        payload,
        command_namespace=result.command_namespace,
    )


def _result(
    *,
    namespace: AgentRunSequentialCommandNamespace,
    state: AgentRunSequentialCommandResultState,
    evidence: SequentialHttpDurableMetadataEvidence | None = None,
    retain_start_pair: bool = False,
    command_input: SequentialHttpStartIdempotencyInput
    | SequentialHttpCancelIdempotencyInput
    | None = None,
    explicit_reason_code: str | None = None,
) -> AgentRunSequentialCommandResult:
    lifecycle = evidence is not None and evidence.lifecycle_present
    if lifecycle:
        challenge_id = (
            evidence.challenge_id if namespace is AgentRunSequentialCommandNamespace.START else None
        )
        invocation_id = evidence.invocation_id
        job_id = evidence.job_id
        run_id = evidence.run_id
        delegation_id = evidence.delegation_id
        resource_quarantined = evidence.resource_quarantined
        lane = evidence.observation_lane_state.value if evidence.observation_lane_state else None
    else:
        pair = (
            retain_start_pair
            and namespace is AgentRunSequentialCommandNamespace.START
            and type(command_input) is SequentialHttpStartIdempotencyInput
        )
        challenge_id = command_input.challenge_id if pair else None
        invocation_id = command_input.invocation_id if pair else None
        job_id = run_id = delegation_id = None
        resource_quarantined = False
        lane = None
    reason = explicit_reason_code or {
        AgentRunSequentialCommandResultState.UNAVAILABLE: "unavailable",
        AgentRunSequentialCommandResultState.DUPLICATE_IN_PROGRESS: "duplicate_in_progress",
        AgentRunSequentialCommandResultState.DUPLICATE_COMPLETED: "duplicate_completed",
        AgentRunSequentialCommandResultState.DUPLICATE_FAILED: "duplicate_failed",
        AgentRunSequentialCommandResultState.IDEMPOTENCY_CONFLICT: "idempotency_conflict",
        AgentRunSequentialCommandResultState.ALREADY_RUNNING: "already_running",
        AgentRunSequentialCommandResultState.CANCELLATION_IN_PROGRESS: ("cancellation_in_progress"),
        AgentRunSequentialCommandResultState.REVISION_CONFLICT: ("delegation_revision_changed"),
        AgentRunSequentialCommandResultState.ALREADY_TERMINAL: "already_terminal",
        AgentRunSequentialCommandResultState.CHALLENGE_EXPIRED: "challenge_expired",
        AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN: "outcome_unknown",
    }.get(state)
    duplicate = {
        AgentRunSequentialCommandResultState.DUPLICATE_IN_PROGRESS: (
            AgentRunSequentialCommandDuplicateState.IN_PROGRESS.value
        ),
        AgentRunSequentialCommandResultState.DUPLICATE_COMPLETED: (
            AgentRunSequentialCommandDuplicateState.COMPLETED.value
        ),
        AgentRunSequentialCommandResultState.DUPLICATE_FAILED: (
            AgentRunSequentialCommandDuplicateState.FAILED.value
        ),
    }.get(state)
    return parse_agent_run_sequential_command_result(
        {
            "schema_id": AGENT_RUN_SEQUENTIAL_COMMAND_RESULT_SCHEMA_ID,
            "schema_version": AGENT_RUN_SEQUENTIAL_SCHEMA_VERSION,
            "state": state.value,
            "lifecycle_present": lifecycle,
            "challenge_id": challenge_id,
            "invocation_id": invocation_id,
            "job_id": job_id,
            "run_id": run_id,
            "delegation_id": delegation_id,
            "reason_code": reason,
            "duplicate_state": duplicate,
            "resource_quarantined": resource_quarantined,
            "response": None,
            "observation_lane_state": lane,
        },
        command_namespace=namespace,
    )


def _namespace(
    value: SequentialHttpStartIdempotencyInput | SequentialHttpCancelIdempotencyInput,
) -> AgentRunSequentialCommandNamespace:
    if type(value) is SequentialHttpStartIdempotencyInput:
        return AgentRunSequentialCommandNamespace.START
    if type(value) is SequentialHttpCancelIdempotencyInput:
        return AgentRunSequentialCommandNamespace.CANCELLATION
    raise SequentialHttpCommandProjectionError("HTTP command input must be exact.")


__all__ = (
    "SequentialHttpCommandProjectionError",
    "project_sequential_http_cancellation_control_result",
    "project_sequential_http_fresh_classification",
    "project_sequential_http_outcome_unknown",
    "project_sequential_http_reservation",
    "revalidate_sequential_http_fresh_result",
    "sequential_http_outcome_unknown_from_result",
    "sequential_http_unavailable_result",
)

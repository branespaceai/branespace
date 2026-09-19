"""Content-free durable metadata contract for selected-v2 HTTP starts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    SequentialHttpResponseConstructionStartCommand,
    canonical_uuid,
)
from branespace.app.services.agents.runs.sequential.http.commands.metadata import (
    SequentialHttpDurableMetadataState,
    SequentialHttpMetadataReadPurpose,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialCommandNamespace,
    AgentRunSequentialObservationLaneState,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpConstructionStartIdempotencyInput,
)


class SequentialHttpResponseConstructionMetadataValidationError(ValueError):
    """Selected-v2 metadata evidence is malformed or uncorrelated."""


_LIFECYCLE_STATES = frozenset(
    {
        SequentialHttpDurableMetadataState.RUNNING,
        SequentialHttpDurableMetadataState.COMPLETED,
        SequentialHttpDurableMetadataState.FAILED,
        SequentialHttpDurableMetadataState.CANCELLED,
        SequentialHttpDurableMetadataState.OUTCOME_UNKNOWN,
    }
)
_MODE_LANES = frozenset(
    {
        AgentRunSequentialObservationLaneState.DISABLED,
        AgentRunSequentialObservationLaneState.NOT_RECORDED,
    }
)
_TERMINAL_LANES = frozenset(AgentRunSequentialObservationLaneState)


@dataclass(frozen=True, slots=True, repr=False)
class SequentialHttpResponseConstructionMetadataEvidence:
    """One coherent selected-v2 challenge/lifecycle metadata snapshot."""

    purpose: SequentialHttpMetadataReadPurpose
    state: SequentialHttpDurableMetadataState
    challenge_id: str
    invocation_id: str
    job_id: str | None
    run_id: str | None
    delegation_id: str | None
    resource_quarantined: bool
    observation_lane_state: AgentRunSequentialObservationLaneState | None

    def __post_init__(self) -> None:
        _validate_shape(self)

    @property
    def namespace(self) -> AgentRunSequentialCommandNamespace:
        return AgentRunSequentialCommandNamespace.START

    @property
    def lifecycle_present(self) -> bool:
        return self.state in _LIFECYCLE_STATES

    def __repr__(self) -> str:
        return (
            "<SequentialHttpResponseConstructionMetadataEvidence "
            f"purpose={self.purpose.value!r} state={self.state.value!r}>"
        )


class SequentialHttpResponseConstructionMetadataReader(Protocol):
    """Selected-v2 durable preflight and metadata-only classifier."""

    def preflight_construction_start(
        self,
        command: SequentialHttpResponseConstructionStartCommand,
        *,
        verified_authority_scope: str,
        idempotency_key: str,
    ) -> SequentialHttpConstructionStartIdempotencyInput: ...

    def classify_construction_start(
        self,
        *,
        value: SequentialHttpConstructionStartIdempotencyInput,
        purpose: SequentialHttpMetadataReadPurpose,
    ) -> SequentialHttpResponseConstructionMetadataEvidence: ...


def revalidate_sequential_http_response_construction_metadata(
    value: object,
    *,
    command_input: SequentialHttpConstructionStartIdempotencyInput,
    purpose: SequentialHttpMetadataReadPurpose,
) -> SequentialHttpResponseConstructionMetadataEvidence:
    candidate = value
    input_candidate = command_input
    requested_purpose = purpose
    del value, command_input, purpose
    if (
        type(candidate) is not SequentialHttpResponseConstructionMetadataEvidence
        or type(input_candidate) is not SequentialHttpConstructionStartIdempotencyInput
        or type(requested_purpose) is not SequentialHttpMetadataReadPurpose
    ):
        del candidate, input_candidate, requested_purpose
        raise SequentialHttpResponseConstructionMetadataValidationError(
            "selected-v2 durable metadata evidence must be exact."
        ) from None
    snapshot: SequentialHttpResponseConstructionMetadataEvidence | None = None
    exact_input: SequentialHttpConstructionStartIdempotencyInput | None = None
    malformed = False
    correlated = False
    try:
        snapshot = SequentialHttpResponseConstructionMetadataEvidence(
            purpose=candidate.purpose,
            state=candidate.state,
            challenge_id=candidate.challenge_id,
            invocation_id=candidate.invocation_id,
            job_id=candidate.job_id,
            run_id=candidate.run_id,
            delegation_id=candidate.delegation_id,
            resource_quarantined=candidate.resource_quarantined,
            observation_lane_state=candidate.observation_lane_state,
        )
        exact_input = SequentialHttpConstructionStartIdempotencyInput(input_candidate.payload)
        correlated = (
            snapshot == candidate
            and exact_input == input_candidate
            and candidate.purpose is requested_purpose
            and candidate.challenge_id == input_candidate.challenge_id
            and candidate.invocation_id == input_candidate.invocation_id
        )
    except Exception:
        malformed = True
    if malformed:
        del candidate, input_candidate, requested_purpose, snapshot, exact_input, correlated
        raise SequentialHttpResponseConstructionMetadataValidationError(
            "selected-v2 durable metadata evidence is malformed."
        ) from None
    if not correlated:
        del candidate, input_candidate, requested_purpose, snapshot, exact_input, correlated
        raise SequentialHttpResponseConstructionMetadataValidationError(
            "selected-v2 durable metadata correlation is unproven."
        ) from None
    result = candidate
    del candidate, input_candidate, requested_purpose, snapshot, exact_input, correlated
    return result


def _validate_shape(value: SequentialHttpResponseConstructionMetadataEvidence) -> None:
    if (
        type(value.purpose) is not SequentialHttpMetadataReadPurpose
        or type(value.state) is not SequentialHttpDurableMetadataState
        or value.state
        in {
            SequentialHttpDurableMetadataState.CANCELLATION_IN_PROGRESS,
            SequentialHttpDurableMetadataState.REVISION_CONFLICT,
        }
        or type(value.resource_quarantined) is not bool
    ):
        raise SequentialHttpResponseConstructionMetadataValidationError(
            "selected-v2 durable metadata discriminants are invalid."
        )
    canonical_uuid("challenge_id", value.challenge_id)
    canonical_uuid("invocation_id", value.invocation_id)
    if value.lifecycle_present:
        canonical_uuid("job_id", value.job_id)
        canonical_uuid("run_id", value.run_id)
        canonical_uuid("delegation_id", value.delegation_id)
        if type(value.observation_lane_state) is not AgentRunSequentialObservationLaneState:
            raise SequentialHttpResponseConstructionMetadataValidationError(
                "selected-v2 lifecycle metadata requires an observation lane."
            )
        accepted_lanes = (
            _MODE_LANES
            if value.state is SequentialHttpDurableMetadataState.RUNNING
            else _TERMINAL_LANES
        )
        if value.observation_lane_state not in accepted_lanes:
            raise SequentialHttpResponseConstructionMetadataValidationError(
                "selected-v2 lifecycle metadata observation lane is incoherent."
            )
    elif (
        any(item is not None for item in (value.job_id, value.run_id, value.delegation_id))
        or value.resource_quarantined
        or value.observation_lane_state is not None
    ):
        raise SequentialHttpResponseConstructionMetadataValidationError(
            "selected-v2 lifecycle-absent metadata exposes lifecycle fields."
        )


__all__ = (
    "SequentialHttpResponseConstructionMetadataEvidence",
    "SequentialHttpResponseConstructionMetadataReader",
    "SequentialHttpResponseConstructionMetadataValidationError",
    "revalidate_sequential_http_response_construction_metadata",
)

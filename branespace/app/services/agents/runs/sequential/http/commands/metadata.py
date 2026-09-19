"""Closed durable metadata evidence for ADR-123 HTTP command projection.

The reader behind this contract must perform one bounded coherent read.  It
must not consult a live owner, worker, provider, request content, or transient
response.  A production adapter must resolve the challenge and lifecycle root
from one fresh SQLite snapshot rather than composing separately timed reads.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    canonical_uuid,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialCommandNamespace,
    AgentRunSequentialObservationLaneState,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpCancelIdempotencyInput,
    SequentialHttpStartIdempotencyInput,
)


class SequentialHttpMetadataReadPurpose(StrEnum):
    """The exact single-read proof requested by the command coordinator."""

    DUPLICATE_IN_PROGRESS = "duplicate_in_progress"
    DUPLICATE_COMPLETED = "duplicate_completed"
    FRESH_CLASSIFICATION = "fresh_classification"
    FRESH_OUTCOME_UNKNOWN = "fresh_outcome_unknown"


class SequentialHttpDurableMetadataState(StrEnum):
    """Closed state of one challenge-correlated lifecycle snapshot."""

    PROVEN_NO_LIFECYCLE = "proven_no_lifecycle"
    READ_UNAVAILABLE = "read_unavailable"
    CHALLENGE_EXPIRED = "challenge_expired"
    RUNNING = "running"
    CANCELLATION_IN_PROGRESS = "cancellation_in_progress"
    REVISION_CONFLICT = "revision_conflict"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    OUTCOME_UNKNOWN = "outcome_unknown"


_LIFECYCLE_STATES = frozenset(
    {
        SequentialHttpDurableMetadataState.RUNNING,
        SequentialHttpDurableMetadataState.CANCELLATION_IN_PROGRESS,
        SequentialHttpDurableMetadataState.REVISION_CONFLICT,
        SequentialHttpDurableMetadataState.COMPLETED,
        SequentialHttpDurableMetadataState.FAILED,
        SequentialHttpDurableMetadataState.CANCELLED,
        SequentialHttpDurableMetadataState.OUTCOME_UNKNOWN,
    }
)
_MODE_STATES = frozenset(
    {
        SequentialHttpDurableMetadataState.RUNNING,
        SequentialHttpDurableMetadataState.CANCELLATION_IN_PROGRESS,
        SequentialHttpDurableMetadataState.REVISION_CONFLICT,
    }
)
_MODE_LANES = frozenset(
    {
        AgentRunSequentialObservationLaneState.DISABLED,
        AgentRunSequentialObservationLaneState.NOT_RECORDED,
    }
)
_TERMINAL_LANES = frozenset(AgentRunSequentialObservationLaneState)


class SequentialHttpDurableMetadataValidationError(ValueError):
    """Raised when classifier evidence is not exact and content-free."""


@dataclass(frozen=True, slots=True, repr=False)
class SequentialHttpDurableMetadataEvidence:
    """One namespace/input-correlated, metadata-only durable snapshot."""

    namespace: AgentRunSequentialCommandNamespace
    purpose: SequentialHttpMetadataReadPurpose
    state: SequentialHttpDurableMetadataState
    challenge_id: str | None
    invocation_id: str | None
    job_id: str | None
    run_id: str | None
    delegation_id: str | None
    resource_quarantined: bool
    observation_lane_state: AgentRunSequentialObservationLaneState | None

    def __post_init__(self) -> None:
        _validate_evidence_shape(self)

    @property
    def lifecycle_present(self) -> bool:
        return self.state in _LIFECYCLE_STATES

    def __repr__(self) -> str:
        return (
            "<SequentialHttpDurableMetadataEvidence "
            f"namespace={self.namespace.value!r} purpose={self.purpose.value!r} "
            f"state={self.state.value!r}>"
        )


class SequentialHttpDurableMetadataClassifier(Protocol):
    """Read one coherent durable snapshot without any live/effectful access."""

    def classify_start(
        self,
        *,
        value: SequentialHttpStartIdempotencyInput,
        purpose: SequentialHttpMetadataReadPurpose,
    ) -> SequentialHttpDurableMetadataEvidence: ...

    def classify_cancellation(
        self,
        *,
        value: SequentialHttpCancelIdempotencyInput,
        purpose: SequentialHttpMetadataReadPurpose,
    ) -> SequentialHttpDurableMetadataEvidence: ...


def revalidate_sequential_http_durable_metadata(
    value: object,
    *,
    command_input: SequentialHttpStartIdempotencyInput | SequentialHttpCancelIdempotencyInput,
    purpose: SequentialHttpMetadataReadPurpose,
) -> SequentialHttpDurableMetadataEvidence:
    """Reconstruct and correlate one classifier result to the command input."""

    if type(value) is not SequentialHttpDurableMetadataEvidence:
        raise SequentialHttpDurableMetadataValidationError(
            "durable metadata evidence must be exact."
        )
    try:
        snapshot = SequentialHttpDurableMetadataEvidence(
            namespace=value.namespace,
            purpose=value.purpose,
            state=value.state,
            challenge_id=value.challenge_id,
            invocation_id=value.invocation_id,
            job_id=value.job_id,
            run_id=value.run_id,
            delegation_id=value.delegation_id,
            resource_quarantined=value.resource_quarantined,
            observation_lane_state=value.observation_lane_state,
        )
    except (TypeError, ValueError) as exc:
        raise SequentialHttpDurableMetadataValidationError(
            "durable metadata evidence is malformed."
        ) from exc
    if snapshot != value or value.purpose is not purpose:
        raise SequentialHttpDurableMetadataValidationError(
            "durable metadata evidence purpose drifted."
        )
    if type(command_input) is SequentialHttpStartIdempotencyInput:
        expected_namespace = AgentRunSequentialCommandNamespace.START
        if (
            value.challenge_id != command_input.challenge_id
            or value.invocation_id != command_input.invocation_id
        ):
            raise SequentialHttpDurableMetadataValidationError(
                "start challenge and lifecycle correlation is unproven."
            )
    elif type(command_input) is SequentialHttpCancelIdempotencyInput:
        expected_namespace = AgentRunSequentialCommandNamespace.CANCELLATION
        if value.lifecycle_present and (
            value.job_id != command_input.job_id
            or value.run_id != command_input.run_id
            or value.delegation_id != command_input.delegation_id
        ):
            raise SequentialHttpDurableMetadataValidationError(
                "cancellation lifecycle correlation is unproven."
            )
    else:
        raise SequentialHttpDurableMetadataValidationError(
            "durable metadata command input must be exact."
        )
    if value.namespace is not expected_namespace:
        raise SequentialHttpDurableMetadataValidationError("durable metadata namespace drifted.")
    return value


def _validate_evidence_shape(value: SequentialHttpDurableMetadataEvidence) -> None:
    if (
        type(value.namespace) is not AgentRunSequentialCommandNamespace
        or type(value.purpose) is not SequentialHttpMetadataReadPurpose
        or type(value.state) is not SequentialHttpDurableMetadataState
        or type(value.resource_quarantined) is not bool
    ):
        raise SequentialHttpDurableMetadataValidationError(
            "durable metadata discriminants are invalid."
        )
    lifecycle = value.state in _LIFECYCLE_STATES
    if value.namespace is AgentRunSequentialCommandNamespace.START:
        canonical_uuid("challenge_id", value.challenge_id)
        canonical_uuid("invocation_id", value.invocation_id)
        if value.state in {
            SequentialHttpDurableMetadataState.CANCELLATION_IN_PROGRESS,
            SequentialHttpDurableMetadataState.REVISION_CONFLICT,
        }:
            raise SequentialHttpDurableMetadataValidationError(
                "start metadata uses a cancellation-only state."
            )
    else:
        if value.challenge_id is not None:
            raise SequentialHttpDurableMetadataValidationError(
                "cancellation metadata must not expose a challenge id."
            )
        if value.state is SequentialHttpDurableMetadataState.CHALLENGE_EXPIRED:
            raise SequentialHttpDurableMetadataValidationError(
                "cancellation metadata cannot classify challenge expiry."
            )
    if lifecycle:
        canonical_uuid("invocation_id", value.invocation_id)
        canonical_uuid("job_id", value.job_id)
        canonical_uuid("run_id", value.run_id)
        canonical_uuid("delegation_id", value.delegation_id)
        if type(value.observation_lane_state) is not AgentRunSequentialObservationLaneState:
            raise SequentialHttpDurableMetadataValidationError(
                "lifecycle metadata requires an exact observation lane."
            )
        lanes = _MODE_LANES if value.state in _MODE_STATES else _TERMINAL_LANES
        if value.observation_lane_state not in lanes:
            raise SequentialHttpDurableMetadataValidationError(
                "durable metadata observation lane is incoherent."
            )
    elif (
        (
            value.namespace is AgentRunSequentialCommandNamespace.CANCELLATION
            and value.invocation_id is not None
        )
        or any(item is not None for item in (value.job_id, value.run_id, value.delegation_id))
        or value.resource_quarantined
        or value.observation_lane_state is not None
    ):
        raise SequentialHttpDurableMetadataValidationError(
            "lifecycle-absent metadata contains lifecycle fields."
        )


__all__ = (
    "SequentialHttpDurableMetadataClassifier",
    "SequentialHttpDurableMetadataEvidence",
    "SequentialHttpDurableMetadataState",
    "SequentialHttpDurableMetadataValidationError",
    "SequentialHttpMetadataReadPurpose",
    "revalidate_sequential_http_durable_metadata",
)

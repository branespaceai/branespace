from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from uuid import UUID

from branespace.app.services.agents.runs.core.context import AgentRunBoundModelAttemptResult
from branespace.app.services.agents.runs.core.lifecycle import AgentRunLifecycle
from branespace.app.services.agents.runs.core.terminal_values import (
    LIFECYCLE_INVALID_REASON,
    OUTCOME_UNKNOWN_REASON,
    TERMINALIZATION_UNAVAILABLE_REASON,
)
from branespace.app.services.agents.runs.memory_aware.context import (
    _AgentRunMemoryAwareControllerSnapshot,
    _AgentRunMemoryAwareModelAttemptEvidence,
)
from branespace.app.services.agents.runs.memory_aware.dtos import (
    _AgentRunMemoryRecallHostResult,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_outcomes import (
    select_agent_run_memory_aware_failure_reason,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunResponse
from branespace.kernel.domain.substrate.events import Event

__all__: tuple[str, ...] = ()

_COORDINATOR_UNAVAILABLE_REASON = "Memory-aware agent coordination unavailable."

_COORDINATION_STATES = frozenset(
    ("succeeded", "failed", "unavailable", "not_routed", "admission_denied", "outcome_unknown")
)

_RECALL_FAILURE_REASONS = {
    "failed": "memory_recall_failed",
    "authority_denied": "memory_recall_authority_denied",
    "unavailable": "memory_recall_unavailable",
}


@dataclass(frozen=True, slots=True, repr=False)
class _AgentRunMemoryAwareCoordinationResult:
    app_home: Path
    invocation_state: str
    invocation_reason: str
    agent_run_invocation_id: str
    job_id: str | None = None
    run_id: str | None = None
    move_id: str | None = None
    child_model_invocation_id: str | None = None
    response_envelope: AgentRunResponse | None = field(default=None, repr=False)
    trace_event_id: str | None = None
    trace_event_sequence: int | None = None

    def __post_init__(self) -> None:
        lifecycle_ids = (self.job_id, self.run_id, self.move_id)
        if (
            not isinstance(self.app_home, Path)
            or self.invocation_state not in _COORDINATION_STATES
            or type(self.invocation_reason) is not str
            or not self.invocation_reason
            or not _is_canonical_uuid(self.agent_run_invocation_id)
            or any(value is not None and not _is_canonical_uuid(value) for value in lifecycle_ids)
            or (
                any(value is None for value in lifecycle_ids)
                and any(value is not None for value in lifecycle_ids)
            )
            or (
                self.child_model_invocation_id is not None
                and not _is_canonical_uuid(self.child_model_invocation_id)
            )
            or (self.invocation_state == "succeeded")
            is not (type(self.response_envelope) is AgentRunResponse)
            or (self.trace_event_id is None) is not (self.trace_event_sequence is None)
            or (
                self.trace_event_id is not None
                and (
                    not _is_canonical_uuid(self.trace_event_id)
                    or type(self.trace_event_sequence) is not int
                    or self.trace_event_sequence < 1
                )
            )
        ):
            raise ValueError(_COORDINATOR_UNAVAILABLE_REASON)


class _HostEffectCapture:
    __slots__ = (
        "model_attempt",
        "pre_model_failure",
        "recall_protocol_invalid",
        "recall_state",
        "selection_event",
        "selection_state",
    )

    def __init__(self) -> None:
        self.model_attempt: AgentRunBoundModelAttemptResult | None = None
        self.pre_model_failure: str | None = None
        self.recall_protocol_invalid = False
        self.recall_state: str | None = None
        self.selection_event: Event | None = None
        self.selection_state: str | None = None


def _snapshot_is_coherent(
    snapshot: object,
    *,
    capture: _HostEffectCapture,
) -> bool:
    if type(snapshot) is not _AgentRunMemoryAwareControllerSnapshot:
        return False
    count_fields = (
        snapshot.base_block_registration_attempt_count,
        snapshot.recall_callback_attempt_count,
        snapshot.model_callback_attempt_count,
    )
    if any(type(value) is not int or value not in {0, 1} for value in count_fields):
        return False
    if snapshot.fatal_stored:
        return False
    if (
        snapshot.base_block_registration_completed
        and snapshot.base_block_registration_attempt_count != 1
    ):
        return False
    if snapshot.recall_callback_attempt_count == 0 and (
        snapshot.recall_callback_completed or snapshot.recall_fanout_state is not None
    ):
        return False
    if snapshot.recall_callback_completed != (snapshot.recall_fanout_state is not None):
        return False
    if snapshot.recall_callback_completed and capture.recall_state != snapshot.recall_fanout_state:
        return False
    if snapshot.model_callback_completed != (snapshot.model_attempt is not None):
        return False
    if snapshot.model_callback_completed and snapshot.model_callback_attempt_count != 1:
        return False
    if snapshot.model_callback_attempt_count == 0 and snapshot.selection_evidence is not None:
        return False
    if capture.model_attempt is None:
        if snapshot.model_attempt is not None:
            return False
    else:
        try:
            expected = _AgentRunMemoryAwareModelAttemptEvidence.from_agent_run_attempt(
                capture.model_attempt
            )
        except Exception:
            return False
        if snapshot.model_attempt != expected:
            return False
    if capture.selection_state == "confirmed":
        if type(capture.selection_event) is not Event or capture.model_attempt is None:
            return False
    elif capture.selection_event is not None:
        return False
    if snapshot.model_callback_completed and capture.selection_state != "confirmed":
        return False
    return not (
        snapshot.selection_evidence is not None
        and capture.selection_state is None
        and capture.pre_model_failure is None
    )


def _exact_recall_failure(
    snapshot: _AgentRunMemoryAwareControllerSnapshot,
    *,
    capture: _HostEffectCapture,
) -> bool:
    return (
        capture.recall_state in _RECALL_FAILURE_REASONS
        and snapshot.recall_callback_attempt_count == 1
        and snapshot.recall_callback_completed
        and snapshot.recall_fanout_state == capture.recall_state
        and snapshot.model_callback_attempt_count == 0
        and snapshot.selection_evidence is None
        and snapshot.model_attempt is None
        and snapshot.poisoned
    )


def _exact_selection_stop(
    snapshot: _AgentRunMemoryAwareControllerSnapshot,
    *,
    capture: _HostEffectCapture,
) -> bool:
    return (
        capture.selection_state in {"unavailable", "outcome_unknown"}
        and capture.selection_event is None
        and snapshot.model_callback_attempt_count == 1
        and not snapshot.model_callback_completed
        and snapshot.selection_evidence is not None
        and snapshot.model_attempt is None
        and snapshot.poisoned
    )


def _exact_pre_model_stop(
    snapshot: _AgentRunMemoryAwareControllerSnapshot,
    *,
    capture: _HostEffectCapture,
) -> bool:
    return (
        capture.pre_model_failure is not None
        and capture.selection_state is None
        and capture.selection_event is None
        and snapshot.model_callback_attempt_count == 1
        and not snapshot.model_callback_completed
        and snapshot.selection_evidence is not None
        and snapshot.model_attempt is None
        and snapshot.poisoned
    )


def _empty_recall_host_result(state: str) -> _AgentRunMemoryRecallHostResult:
    return _AgentRunMemoryRecallHostResult(
        fanout_state=(
            state
            if state in _RECALL_FAILURE_REASONS or state == "outcome_unknown"
            else "unavailable"
        ),
        slots=(),
        items=(),
    )


def _validated_failure_reason(reason: str) -> str:
    return select_agent_run_memory_aware_failure_reason((reason,))


def _result(
    *,
    app_home: Path,
    state: str,
    reason: str,
    invocation_id: str,
    lifecycle: AgentRunLifecycle | None = None,
    attempt: AgentRunBoundModelAttemptResult | None = None,
    response: AgentRunResponse | None = None,
    trace_event: Event | None = None,
) -> _AgentRunMemoryAwareCoordinationResult:
    return _AgentRunMemoryAwareCoordinationResult(
        app_home=app_home,
        invocation_state=state,
        invocation_reason=reason,
        agent_run_invocation_id=invocation_id,
        job_id=None if lifecycle is None else lifecycle.job_id,
        run_id=None if lifecycle is None else lifecycle.run_id,
        move_id=None if lifecycle is None else lifecycle.move_id,
        child_model_invocation_id=(None if attempt is None else attempt.child_model_invocation_id),
        response_envelope=response,
        trace_event_id=None if trace_event is None else trace_event.id,
        trace_event_sequence=None if trace_event is None else trace_event.sequence,
    )


def _is_canonical_uuid(value: object) -> bool:
    if type(value) is not str:
        return False
    try:
        return str(UUID(value)) == value
    except TypeError, ValueError, AttributeError:
        return False


def _nonterminal_result(
    *,
    app_home: Path,
    lifecycle: AgentRunLifecycle,
    invocation_id: str,
    attempt: AgentRunBoundModelAttemptResult | None,
    terminal_state: str,
) -> _AgentRunMemoryAwareCoordinationResult:
    return _result(
        app_home=app_home,
        state=("outcome_unknown" if terminal_state == "outcome_unknown" else "unavailable"),
        reason=(
            OUTCOME_UNKNOWN_REASON
            if terminal_state == "outcome_unknown"
            else (
                LIFECYCLE_INVALID_REASON
                if terminal_state == "structural_invalid"
                else TERMINALIZATION_UNAVAILABLE_REASON
            )
        ),
        invocation_id=invocation_id,
        lifecycle=lifecycle,
        attempt=attempt,
    )

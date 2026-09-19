from __future__ import annotations

import copy
from typing import Any

from branespace.app.services.agents.runs.core.context import AgentRunBoundModelAttemptResult
from branespace.app.services.agents.runs.memory_aware.context import (
    AgentRunMemoryAwareOperationBindingContext,
    AgentRunMemoryAwareProviderInvocationContext,
    _AgentRunMemoryAwareHostModelAttemptResult,
    _AgentRunMemoryAwareInvocationController,
)
from branespace.app.services.agents.runs.memory_aware.dtos import (
    _AgentRunMemoryRecallHostItem,
    _AgentRunMemoryRecallHostResult,
    _AgentRunMemoryRecallHostSlot,
)
from branespace.app.services.models.inference.dtos import BoundModelInferenceInvocationResult
from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
)
from branespace.kernel.domain.substrate.events import Event

BINDING_DIGEST = "sha256:" + ("7" * 64)
UNAVAILABLE_REASON = "Memory-aware agent run context unavailable."


def binding_context() -> AgentRunMemoryAwareOperationBindingContext:
    return AgentRunMemoryAwareOperationBindingContext(
        schema_version=1,
        execution_profile=AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
        binding_digest=BINDING_DIGEST,
    )


def text_blocks(*texts: str) -> tuple[dict[str, str], ...]:
    return tuple({"type": "text", "text": text} for text in texts)


def successful_model_result() -> BoundModelInferenceInvocationResult:
    return BoundModelInferenceInvocationResult(
        invocation_state="succeeded",
        invocation_reason="model response valid",
        response_envelope={"data": "transient model content"},
        provider_error_type=None,
        provider_error_reason=None,
        response_error=None,
        trace_state="recorded",
        trace_reason="trace event recorded.",
        trace_event_id="event-4",
        trace_event_sequence=4,
    )


def child_event(sequence: int, *, event_id: str | None = None) -> Event:
    return Event(
        sequence=sequence,
        id=event_id or f"event-{sequence}",
        event_type=f"test.agent.child.event_{sequence}",
        actor_id="agent.plugin",
        source="kernel.agent.runtime",
        payload={},
        created_at="2026-07-19T00:00:00Z",
    )


def successful_host_model_attempt() -> _AgentRunMemoryAwareHostModelAttemptResult:
    return _AgentRunMemoryAwareHostModelAttemptResult.from_agent_run_attempt(
        AgentRunBoundModelAttemptResult(
            attempt_state="succeeded",
            provider_result=successful_model_result(),
            child_model_invocation_id="child-model-1",
            intent_event=child_event(1),
            started_event=child_event(2),
            terminal_event=child_event(3),
            trace_event=child_event(4),
        )
    )


def closed_host_model_attempt(
    *,
    attempt_state: str,
    provider_invocation_state: str,
    event_count: int,
    child_model_invocation_id: str | None = "child-model-closed",
) -> _AgentRunMemoryAwareHostModelAttemptResult:
    events = tuple(child_event(sequence) for sequence in range(1, event_count + 1))
    trace_event = events[3] if event_count == 4 else None
    provider_result = BoundModelInferenceInvocationResult(
        invocation_state=provider_invocation_state,
        invocation_reason=f"private {attempt_state} diagnostic",
        response_envelope=(
            {"data": "transient successful model content"}
            if provider_invocation_state == "succeeded"
            else None
        ),
        provider_error_type="PrivateProviderError",
        provider_error_reason="private provider failure detail",
        response_error=None,
        trace_state="recorded" if trace_event is not None else "failed",
        trace_reason="private trace detail",
        trace_event_id=trace_event.id if trace_event is not None else None,
        trace_event_sequence=trace_event.sequence if trace_event is not None else None,
    )
    return _AgentRunMemoryAwareHostModelAttemptResult.from_agent_run_attempt(
        AgentRunBoundModelAttemptResult(
            attempt_state=attempt_state,
            provider_result=provider_result,
            child_model_invocation_id=child_model_invocation_id,
            intent_event=events[0] if event_count >= 1 else None,
            started_event=events[1] if event_count >= 2 else None,
            terminal_event=events[2] if event_count >= 3 else None,
            trace_event=trace_event,
        )
    )


def empty_recall_result() -> _AgentRunMemoryRecallHostResult:
    return _AgentRunMemoryRecallHostResult(fanout_state="succeeded", slots=(), items=())


def contributed_recall_result(
    *texts: str,
    provider_id: str = "memory.provider.alpha",
    provider_plugin_id: str = "memory.plugin.alpha",
    participant_ordinal: int = 0,
    participant_required: bool = True,
) -> _AgentRunMemoryRecallHostResult:
    return _AgentRunMemoryRecallHostResult(
        fanout_state="succeeded",
        slots=(
            _AgentRunMemoryRecallHostSlot(
                provider_id=provider_id,
                provider_plugin_id=provider_plugin_id,
                participant_ordinal=participant_ordinal,
                participant_required=participant_required,
                slot_state="contributed",
                item_count=len(texts),
            ),
        ),
        items=tuple(
            _AgentRunMemoryRecallHostItem(
                provider_id=provider_id,
                provider_plugin_id=provider_plugin_id,
                participant_ordinal=participant_ordinal,
                item_ordinal=item_ordinal,
                text=text,
            )
            for item_ordinal, text in enumerate(texts)
        ),
    )


def build_context(
    *,
    host_recall: Any | None = None,
    host_model: Any | None = None,
) -> tuple[
    AgentRunMemoryAwareProviderInvocationContext,
    _AgentRunMemoryAwareInvocationController,
    list[tuple[dict[str, Any], object]],
    list[None],
]:
    model_calls: list[tuple[dict[str, Any], object]] = []
    recall_calls: list[None] = []

    if host_recall is None:

        def host_recall() -> _AgentRunMemoryRecallHostResult:
            recall_calls.append(None)
            return empty_recall_result()

    if host_model is None:

        def host_model(
            payload: dict[str, Any],
            evidence: object,
        ) -> _AgentRunMemoryAwareHostModelAttemptResult:
            model_calls.append((copy.deepcopy(payload), evidence))
            return successful_host_model_attempt()

    controller = _AgentRunMemoryAwareInvocationController(
        host_recall_callback=host_recall,
        host_model_callback=host_model,
    )
    context = AgentRunMemoryAwareProviderInvocationContext(
        operation_binding_context=binding_context(),
        controller=controller,
    )
    return context, controller, model_calls, recall_calls

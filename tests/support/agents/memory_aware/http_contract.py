from __future__ import annotations

import threading
from dataclasses import replace

from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID,
    AGENT_RUN_MEMORY_AWARE_BINDING_SCHEMA_ID,
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
    AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE,
    AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_INVOKE_COMMAND,
    AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID,
    AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_inference_authority import (
    MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
)
from branespace.surfaces.http.features.agents.agent_runs.model_profiles.contracts import (
    MemoryAwareAgentRunCommandProjection,
    MemoryAwareAgentRunLaneProjection,
    MemoryAwareAgentRunSelection,
)

PATH = "/api/v1/agent-runs/memory-aware"
AUTHORIZATION = {"Authorization": "Bearer test"}
IDEMPOTENCY = {"Idempotency-Key": "memory-aware-http-request-1"}
PRIVATE_GOAL = "PRIVATE_MEMORY_AWARE_HTTP_GOAL"

AGENT_PROVIDER_ID = "agent.engine.default"
MODEL_PROVIDER_ID = "model.provider.default"
MODEL_ID = "model-default"
JOB_ID = "123e4567-e89b-42d3-a456-426614174000"
RUN_ID = "123e4567-e89b-42d3-a456-426614174001"
MOVE_ID = "123e4567-e89b-42d3-a456-426614174002"
INVOCATION_ID = "123e4567-e89b-42d3-a456-426614174003"
CHILD_INVOCATION_ID = "123e4567-e89b-42d3-a456-426614174004"
TRACE_EVENT_ID = "123e4567-e89b-42d3-a456-426614174005"

RECALL_SELECTIONS = (
    MemoryAwareAgentRunSelection(
        provider_id="memory.alpha",
        memory_scope_id="agent.memory.alpha.v1",
        required=True,
    ),
    MemoryAwareAgentRunSelection(
        provider_id="memory.shared",
        memory_scope_id="agent.memory.shared.v1",
        required=False,
    ),
)
OBSERVE_SELECTIONS = (
    MemoryAwareAgentRunSelection(
        provider_id="memory.shared",
        memory_scope_id="agent.memory.shared.v1",
        required=True,
    ),
    MemoryAwareAgentRunSelection(
        provider_id="memory.beta",
        memory_scope_id="agent.memory.beta.v1",
        required=False,
    ),
)


class _Verifier:
    def __init__(self) -> None:
        self.calls: list[str | None] = []

    @property
    def authority_scope(self) -> str:
        return "test-scope"

    def verify(
        self,
        *,
        authorization_header: str | None,
    ) -> LocalHttpCommandAuthorityDecision:
        self.calls.append(authorization_header)
        allowed = authorization_header == AUTHORIZATION["Authorization"]
        return LocalHttpCommandAuthorityDecision(
            allowed=allowed,
            reason="allowed" if allowed else "authorization denied.",
            authority_scope="test-scope" if allowed else None,
        )


class _MalformedVerifier(_Verifier):
    def verify(self, *, authorization_header: str | None) -> object:
        self.calls.append(authorization_header)
        return object()


class _Command:
    def __init__(
        self,
        projection: object,
        *,
        failure: Exception | None = None,
    ) -> None:
        self.projection = projection
        self.failure = failure
        self.calls: list[dict[str, object]] = []

    def invoke(self, **kwargs: object) -> object:
        self.calls.append(kwargs)
        if self.failure is not None:
            raise self.failure
        return self.projection


class _BlockingCommand(_Command):
    def __init__(self, projection: object) -> None:
        super().__init__(projection)
        self.started = threading.Event()
        self.release = threading.Event()

    def invoke(self, **kwargs: object) -> object:
        self.calls.append(kwargs)
        self.started.set()
        if not self.release.wait(timeout=3.0):
            raise RuntimeError("test command release timed out")
        return self.projection


def _request_body() -> dict[str, object]:
    return {
        "agent_provider_id": AGENT_PROVIDER_ID,
        "model_provider_id": MODEL_PROVIDER_ID,
        "model_id": MODEL_ID,
        "memory_recall": [_selection_payload(selection) for selection in RECALL_SELECTIONS],
        "memory_observe": [_selection_payload(selection) for selection in OBSERVE_SELECTIONS],
        "request": {
            "schema_version": 1,
            "goal": [
                {"type": "text", "text": PRIVATE_GOAL},
                {"type": "text", "text": "second block"},
            ],
            "metadata": {},
        },
    }


def _selection_payload(selection: MemoryAwareAgentRunSelection) -> dict[str, object]:
    return {
        "provider_id": selection.provider_id,
        "memory_scope_id": selection.memory_scope_id,
        "required": selection.required,
    }


def _projection(
    *,
    result_state: str = "completed",
    memory_recall: tuple[MemoryAwareAgentRunSelection, ...] = RECALL_SELECTIONS,
    memory_observe: tuple[MemoryAwareAgentRunSelection, ...] = OBSERVE_SELECTIONS,
) -> MemoryAwareAgentRunCommandProjection:
    invocation_state_by_result = {
        "completed": "succeeded",
        "failed": "failed",
        "outcome_unknown": "outcome_unknown",
    }
    invocation_reason_by_state = {
        "succeeded": "agent run completed.",
        "failed": "agent_provider_failed",
        "outcome_unknown": "agent run durable outcome is unknown.",
    }
    result_reason_by_state = {
        "completed": "agent run completed.",
        "failed": "agent_provider_failed",
        "duplicate_in_progress": "idempotency key already has matching request.",
        "duplicate_completed": "idempotency key already has matching request.",
        "duplicate_failed": "idempotency key already has matching request.",
        "idempotency_conflict": "idempotency key reused for different request.",
        "payload_invalid": "agent run request payload is invalid.",
        "unavailable": "Memory-aware agent run idempotency is unavailable.",
        "outcome_unknown": "agent run durable outcome is unknown.",
    }
    idempotency_state_by_result = {
        "completed": "reserved",
        "failed": "reserved",
        "duplicate_in_progress": "duplicate_in_progress",
        "duplicate_completed": "duplicate_completed",
        "duplicate_failed": "duplicate_failed",
        "idempotency_conflict": "conflict",
        "payload_invalid": None,
        "unavailable": None,
        "outcome_unknown": "reserved",
    }
    idempotency_reason_by_state = {
        "reserved": "idempotency key reserved.",
        "duplicate_in_progress": "idempotency key already has matching request.",
        "duplicate_completed": "idempotency key already has matching request.",
        "duplicate_failed": "idempotency key already has matching request.",
        "conflict": "idempotency key reused for different request.",
    }
    record_state_by_result = {
        "completed": "completed",
        "failed": "failed",
        "duplicate_in_progress": "in_progress",
        "duplicate_completed": "completed",
        "duplicate_failed": "failed",
        "idempotency_conflict": "completed",
        "payload_invalid": None,
        "unavailable": None,
        "outcome_unknown": "in_progress",
    }
    invocation_state = invocation_state_by_result.get(result_state)
    idempotency_state = idempotency_state_by_result[result_state]
    has_memory_metadata = invocation_state is not None
    failed_record = result_state in {"failed", "duplicate_failed"}
    return MemoryAwareAgentRunCommandProjection(
        command_name=AGENT_RUN_INVOKE_COMMAND,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        initiator_kind=AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND,
        initiator_id=AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID,
        capability_name=AGENT_RUN_CAPABILITY_NAME,
        requested_agent_provider_id=AGENT_PROVIDER_ID,
        requested_model_provider_id=MODEL_PROVIDER_ID,
        selected_model_id=MODEL_ID,
        result_state=result_state,
        result_reason=result_reason_by_state[result_state],
        idempotency_state=idempotency_state,
        idempotency_reason=(
            None if idempotency_state is None else idempotency_reason_by_state[idempotency_state]
        ),
        idempotency_record_state=record_state_by_result[result_state],
        idempotency_failure_category="agent_run" if failed_record else None,
        idempotency_failure_reason="failed" if failed_record else None,
        invocation_state=invocation_state,
        invocation_reason=(
            None if invocation_state is None else invocation_reason_by_state[invocation_state]
        ),
        agent_run_invocation_id=(
            None
            if result_state in {"payload_invalid", "unavailable", "idempotency_conflict"}
            else INVOCATION_ID
        ),
        job_id=JOB_ID if invocation_state is not None else None,
        run_id=RUN_ID if invocation_state is not None else None,
        move_id=MOVE_ID if invocation_state is not None else None,
        child_model_invocation_id=(CHILD_INVOCATION_ID if result_state == "completed" else None),
        response_payload=(
            {
                "schema_version": 1,
                "job_id": JOB_ID,
                "run_id": RUN_ID,
                "move_id": MOVE_ID,
                "output": [{"type": "text", "text": "done"}],
            }
            if result_state == "completed"
            else None
        ),
        trace_event_id=TRACE_EVENT_ID if invocation_state is not None else None,
        trace_event_sequence=7 if invocation_state is not None else None,
        execution_profile=(
            AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE if has_memory_metadata else None
        ),
        agent_provider_plugin_id="agent.plugin" if has_memory_metadata else None,
        model_provider_plugin_id="model.plugin" if has_memory_metadata else None,
        binding_schema_id=(
            AGENT_RUN_MEMORY_AWARE_BINDING_SCHEMA_ID if has_memory_metadata else None
        ),
        binding_digest="sha256:" + "a" * 64 if has_memory_metadata else None,
        authority_scope_schema_id=(
            AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID if has_memory_metadata else None
        ),
        authority_scope_digest="sha256:" + "b" * 64 if has_memory_metadata else None,
        model_authority_scope_schema_id=(
            MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID if has_memory_metadata else None
        ),
        model_authority_scope_digest=("sha256:" + "c" * 64 if has_memory_metadata else None),
        runtime_requirement_digest=("sha256:" + "d" * 64 if has_memory_metadata else None),
        memory_recall_lanes=(
            _lanes(
                memory_recall,
                role=AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE,
                capability_name=MEMORY_RECALL_CAPABILITY_NAME,
            )
            if has_memory_metadata
            else None
        ),
        memory_observe_lanes=(
            _lanes(
                memory_observe,
                role=AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE,
                capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
            )
            if has_memory_metadata
            else None
        ),
    )


def _pre_lifecycle_failure_projection() -> MemoryAwareAgentRunCommandProjection:
    return replace(
        _projection(result_state="failed"),
        result_reason="exact agent run authority is required.",
        idempotency_failure_reason="admission_denied",
        invocation_state="admission_denied",
        invocation_reason="exact agent run authority is required.",
        job_id=None,
        run_id=None,
        move_id=None,
        child_model_invocation_id=None,
        trace_event_id=None,
        trace_event_sequence=None,
        execution_profile=None,
        agent_provider_plugin_id=None,
        model_provider_plugin_id=None,
        binding_schema_id=None,
        binding_digest=None,
        authority_scope_schema_id=None,
        authority_scope_digest=None,
        model_authority_scope_schema_id=None,
        model_authority_scope_digest=None,
        runtime_requirement_digest=None,
        memory_recall_lanes=None,
        memory_observe_lanes=None,
    )


def _lanes(
    selections: tuple[MemoryAwareAgentRunSelection, ...],
    *,
    role: str,
    capability_name: str,
) -> tuple[MemoryAwareAgentRunLaneProjection, ...]:
    return tuple(
        MemoryAwareAgentRunLaneProjection(
            role=role,
            capability_name=capability_name,
            provider_id=selection.provider_id,
            provider_plugin_id=f"plugin.{selection.provider_id}",
            participant_ordinal=ordinal,
            participant_required=selection.required,
            memory_scope_digest="sha256:" + f"{ordinal + 1:x}" * 64,
            binding_schema_id=f"{capability_name}.binding.v1",
            binding_digest="sha256:" + f"{ordinal + 3:x}" * 64,
            authority_scope_schema_id=f"{capability_name}.authority_scope.v1",
            authority_scope_digest="sha256:" + f"{ordinal + 5:x}" * 64,
        )
        for ordinal, selection in enumerate(selections)
    )

from __future__ import annotations

from branespace.surfaces.http.features.memory.contracts import (
    MemoryRevectorizationCancelProjection,
    MemoryRevectorizationStartProjection,
    MemoryRevectorizationStatusProjection,
)

JOB_ID = "123e4567-e89b-42d3-a456-426614174000"


def _start_projection(
    *,
    result_state: str = "queued",
    result_reason: str = "Memory revectorization Job queued.",
    job_id: str | None = JOB_ID,
    job_state: str | None = "queued",
) -> MemoryRevectorizationStartProjection:
    return MemoryRevectorizationStartProjection(
        command_name="kernel.memory_revectorizations.start",
        command_origin="local.http",
        capability_name="memory.revectorize",
        requested_provider_id="memory.default",
        memory_scope_id="agent.memory.scope.default.v1",
        expected_settings_revision="settings-revision-1",
        result_state=result_state,
        result_reason=result_reason,
        job_id=job_id,
        job_state=job_state,
        idempotency_state="reserved",
        idempotency_reason="idempotency key reserved.",
        idempotency_record_state="completed",
    )


def _cancel_projection(
    *,
    result_state: str = "cancel_requested",
    result_reason: str = "Memory revectorization cancellation requested.",
    job_state: str | None = "queued",
    authorization_state: str | None = "cancel_requested",
) -> MemoryRevectorizationCancelProjection:
    return MemoryRevectorizationCancelProjection(
        command_name="kernel.memory_revectorizations.cancel",
        command_origin="local.http",
        capability_name="memory.revectorize",
        requested_job_id=JOB_ID,
        requested_provider_id="memory.default",
        memory_scope_id="agent.memory.scope.default.v1",
        result_state=result_state,
        result_reason=result_reason,
        job_id=JOB_ID,
        job_state=job_state,
        authorization_state=authorization_state,
        idempotency_state="reserved",
        idempotency_reason="idempotency key reserved.",
        idempotency_record_state="completed",
    )


def _status_projection(
    *,
    result_state: str = "found",
    result_reason: str = "Memory revectorization status found.",
    found: bool = True,
) -> MemoryRevectorizationStatusProjection:
    return MemoryRevectorizationStatusProjection(
        result_state=result_state,
        result_reason=result_reason,
        job_id=JOB_ID,
        job_type="memory.revectorize.v1" if found else None,
        job_state="running" if found else None,
        memory_provider_id="memory.default" if found else None,
        memory_provider_plugin_id="ai.branespace.memory.default" if found else None,
        memory_scope_id="agent.memory.scope.default.v1" if found else None,
        desired_settings_revision="settings-revision-1" if found else None,
        target_embedding_provider_id="ollama.embed" if found else None,
        target_embedding_model_id="embed-model" if found else None,
        target_vector_space_digest=("sha256:" + "a" * 64 if found else None),
        authorization_state="active" if found else None,
        created_at="2026-07-18T10:00:00Z" if found else None,
        updated_at="2026-07-18T10:00:01Z" if found else None,
    )

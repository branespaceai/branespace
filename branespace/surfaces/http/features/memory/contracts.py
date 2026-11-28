from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class MemoryRevectorizationStartProjection:
    command_name: str
    command_origin: str
    capability_name: str
    requested_provider_id: str
    memory_scope_id: str
    expected_settings_revision: str
    result_state: str
    result_reason: str
    job_id: str | None
    job_state: str | None
    idempotency_state: str | None
    idempotency_reason: str | None
    idempotency_record_state: str | None

    approval_digest: str | None = None
    source_model_id: str | None = None
    target_provider_id: str | None = None
    target_model_id: str | None = None
    external_egress: bool = False
    latest_job_id: str | None = None


@dataclass(frozen=True, slots=True)
class MemoryRevectorizationCancelProjection:
    command_name: str
    command_origin: str
    capability_name: str
    requested_job_id: str | None
    requested_provider_id: str | None
    memory_scope_id: str | None
    result_state: str
    result_reason: str
    job_id: str | None
    job_state: str | None
    authorization_state: str | None
    idempotency_state: str | None
    idempotency_reason: str | None
    idempotency_record_state: str | None


@dataclass(frozen=True, slots=True)
class MemoryRevectorizationPendingRecoveryProjection:
    request_id: str
    action_id: str
    expected_revision: int


@dataclass(frozen=True, slots=True)
class MemoryRevectorizationStatusProjection:
    result_state: str
    result_reason: str
    job_id: str | None
    job_type: str | None
    job_state: str | None
    memory_provider_id: str | None
    memory_provider_plugin_id: str | None
    memory_scope_id: str | None
    desired_settings_revision: str | None
    target_embedding_provider_id: str | None
    target_embedding_model_id: str | None
    target_vector_space_digest: str | None
    authorization_state: str | None
    created_at: str | None
    updated_at: str | None
    paused_reason: str | None = None
    verification_state: str | None = None
    operational_failure_id: str | None = None
    operational_failure_revision: int | None = None
    operational_recovery_action_id: str | None = None
    operational_pending_recovery: MemoryRevectorizationPendingRecoveryProjection | None = None
    operational_last_check_status: str | None = None


class MemoryRevectorizationEndpoint(Protocol):
    async def start(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        memory_provider_id: str,
        memory_scope_id: str,
        expected_settings_revision: str,
        approved_rebuild_digest: str | None = None,
    ) -> MemoryRevectorizationStartProjection: ...

    async def preview(
        self,
        *,
        authority_scope: str,
        memory_provider_id: str,
        memory_scope_id: str,
        expected_settings_revision: str,
    ) -> MemoryRevectorizationStartProjection: ...

    async def cancel(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        job_id: str,
    ) -> MemoryRevectorizationCancelProjection: ...

    async def status(self, *, job_id: str) -> MemoryRevectorizationStatusProjection: ...

from __future__ import annotations

from dataclasses import asdict
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from branespace.surfaces.http.features.memory.contracts import (
    MemoryRevectorizationCancelProjection,
    MemoryRevectorizationStartProjection,
    MemoryRevectorizationStatusProjection,
)


class MemoryRevectorizationStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    memory_provider_id: str = Field(min_length=1, max_length=255)
    memory_scope_id: str = Field(min_length=1, max_length=255)
    expected_settings_revision: str = Field(min_length=1, max_length=255)
    approved_rebuild_digest: str | None = Field(default=None, pattern=r"^sha256:[0-9a-f]{64}$")


class MemoryRevectorizationStartResponse(BaseModel):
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

    @classmethod
    def from_projection(
        cls,
        projection: MemoryRevectorizationStartProjection,
    ) -> MemoryRevectorizationStartResponse:
        return cls(**asdict(projection))


class MemoryRevectorizationCancelResponse(BaseModel):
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

    @classmethod
    def from_projection(
        cls,
        projection: MemoryRevectorizationCancelProjection,
    ) -> MemoryRevectorizationCancelResponse:
        return cls(**asdict(projection))


class MemoryRevectorizationPendingRecoveryResponse(BaseModel):
    request_id: str
    action_id: str
    expected_revision: int


class MemoryRevectorizationStatusResponse(BaseModel):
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
    paused_reason: (
        Literal[
            "outcome_unconfirmed",
            "memory_index_unconfirmed",
            "memory_layout_table_unconfirmed",
            "memory_layout_grant_unconfirmed",
        ]
        | None
    ) = None
    verification_state: Literal["waiting", "verifying"] | None = None
    operational_failure_id: str | None = None
    operational_failure_revision: int | None = None
    operational_recovery_action_id: str | None = None
    operational_pending_recovery: MemoryRevectorizationPendingRecoveryResponse | None = None
    operational_last_check_status: Literal["failed", "inconclusive", "outcome_unknown"] | None = (
        None
    )

    @classmethod
    def from_projection(
        cls,
        projection: MemoryRevectorizationStatusProjection,
    ) -> MemoryRevectorizationStatusResponse:
        return cls(**asdict(projection))

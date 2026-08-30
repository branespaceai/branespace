from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from branespace.kernel.domain.memory.memory_management import (
    MEMORY_MANAGEMENT_MAX_SAFE_INTEGER,
)

from .manager_contracts import (
    MemoryManagerForgetProjection,
    MemoryManagerItemProjection,
    MemoryManagerQueryProjection,
)


class MemoryManagerQueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    limit: int = Field(default=50, ge=1, le=50)
    search: str | None = Field(default=None, min_length=1, max_length=256)
    cursor: str | None = Field(default=None, min_length=1, max_length=512)


class MemoryManagerForgetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    action_id: str = Field(min_length=36, max_length=36)
    memory_id: str = Field(min_length=1, max_length=255)
    memory_scope_id: str = Field(min_length=1, max_length=255)
    expected_revision: int = Field(ge=1, le=MEMORY_MANAGEMENT_MAX_SAFE_INTEGER)


class MemoryManagerItemResponse(BaseModel):
    memory_id: str
    memory_scope_id: str
    revision: int = Field(ge=1, le=MEMORY_MANAGEMENT_MAX_SAFE_INTEGER)
    retained_sequence: int = Field(ge=1, le=MEMORY_MANAGEMENT_MAX_SAFE_INTEGER)
    text: str = Field(min_length=1, max_length=8_192)

    @classmethod
    def from_projection(
        cls,
        projection: MemoryManagerItemProjection,
    ) -> MemoryManagerItemResponse:
        return cls(
            memory_id=projection.memory_id,
            memory_scope_id=projection.memory_scope_id,
            revision=projection.revision,
            retained_sequence=projection.retained_sequence,
            text=projection.text,
        )


class MemoryManagerQueryResponse(BaseModel):
    schema_version: Literal[1]
    items: list[MemoryManagerItemResponse] = Field(max_length=50)
    next_cursor: str | None = Field(default=None, min_length=1, max_length=512)

    @classmethod
    def from_projection(
        cls,
        projection: MemoryManagerQueryProjection,
    ) -> MemoryManagerQueryResponse:
        return cls(
            schema_version=projection.schema_version,
            items=[MemoryManagerItemResponse.from_projection(item) for item in projection.items],
            next_cursor=projection.next_cursor,
        )


class MemoryManagerForgetResponse(BaseModel):
    schema_version: Literal[1]
    memory_id: str = Field(min_length=1, max_length=255)
    memory_scope_id: str = Field(min_length=1, max_length=255)
    expected_revision: int = Field(ge=1, le=MEMORY_MANAGEMENT_MAX_SAFE_INTEGER)
    outcome: Literal[
        "forgotten",
        "already_forgotten",
        "not_found",
        "revision_conflict",
        "revectorization_in_progress",
    ]

    @classmethod
    def from_projection(
        cls,
        projection: MemoryManagerForgetProjection,
    ) -> MemoryManagerForgetResponse:
        return cls(
            schema_version=projection.schema_version,
            memory_id=projection.memory_id,
            memory_scope_id=projection.memory_scope_id,
            expected_revision=projection.expected_revision,
            outcome=projection.outcome,
        )


__all__ = (
    "MemoryManagerForgetRequest",
    "MemoryManagerForgetResponse",
    "MemoryManagerItemResponse",
    "MemoryManagerQueryRequest",
    "MemoryManagerQueryResponse",
)

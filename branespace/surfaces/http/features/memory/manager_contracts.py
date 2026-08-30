from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class MemoryManagerEndpointError(RuntimeError):
    pass


class MemoryManagerEndpointInvalid(MemoryManagerEndpointError):
    pass


class MemoryManagerEndpointUnavailable(MemoryManagerEndpointError):
    pass


class MemoryManagerEndpointOutcomeUnknown(MemoryManagerEndpointError):
    pass


@dataclass(frozen=True, slots=True)
class MemoryManagerItemProjection:
    memory_id: str
    memory_scope_id: str
    revision: int
    retained_sequence: int
    text: str


@dataclass(frozen=True, slots=True)
class MemoryManagerQueryProjection:
    schema_version: int
    items: tuple[MemoryManagerItemProjection, ...]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class MemoryManagerForgetProjection:
    schema_version: int
    memory_id: str
    memory_scope_id: str
    expected_revision: int
    outcome: str


class MemoryManagerEndpoint(Protocol):
    def query(
        self,
        *,
        limit: int,
        search: str | None,
        cursor: str | None,
    ) -> MemoryManagerQueryProjection: ...

    def forget(
        self,
        *,
        action_id: str,
        memory_id: str,
        memory_scope_id: str,
        expected_revision: int,
    ) -> MemoryManagerForgetProjection: ...


__all__ = (
    "MemoryManagerEndpoint",
    "MemoryManagerEndpointError",
    "MemoryManagerEndpointInvalid",
    "MemoryManagerEndpointOutcomeUnknown",
    "MemoryManagerEndpointUnavailable",
    "MemoryManagerForgetProjection",
    "MemoryManagerItemProjection",
    "MemoryManagerQueryProjection",
)

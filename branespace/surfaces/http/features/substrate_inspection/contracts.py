from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from branespace.kernel.domain.substrate.status import KernelStatus


@dataclass(frozen=True)
class BraneProjection:
    id: str
    brane_type: str
    source_event_id: str
    created_at: str


@dataclass(frozen=True)
class BraneListProjection:
    app_home: str
    database_error: str | None
    limit: int
    returned_count: int
    branes: tuple[BraneProjection, ...]


class BraneRegistryReader(Protocol):
    def list_branes(self, *, limit: int) -> BraneListProjection: ...


@dataclass(frozen=True)
class EventProjection:
    sequence: int
    id: str
    event_type: str
    actor_id: str | None
    source: str
    payload: Mapping[str, Any]
    created_at: str


@dataclass(frozen=True)
class InvalidEventProjection:
    sequence: int
    event_id: str
    event_type: str
    created_at: str
    error: str


@dataclass(frozen=True)
class EventListProjection:
    app_home: str
    database_error: str | None
    after_sequence: int
    limit: int
    returned_count: int
    invalid_event_count: int
    events: tuple[EventProjection, ...]
    invalid_events: tuple[InvalidEventProjection, ...]


class EventLedgerReader(Protocol):
    def list_events(self, *, after_sequence: int, limit: int) -> EventListProjection: ...


@dataclass(frozen=True)
class ObjectInspectionProjection:
    object_id: str
    exists: bool
    size_bytes: int | None
    object_error: str | None


class ObjectStoreReader(Protocol):
    def inspect_object(self, *, object_id: str) -> ObjectInspectionProjection: ...


@dataclass(frozen=True)
class RelationParticipantProjection:
    role: str
    target_type: str
    target_id: str
    position: int


@dataclass(frozen=True)
class RelationProjection:
    id: str
    relation_type: str
    source_event_id: str
    created_at: str
    weight: float
    schema_version: int
    participants: tuple[RelationParticipantProjection, ...]


@dataclass(frozen=True)
class InvalidRelationProjection:
    relation_id: str
    relation_type: str
    source_event_id: str
    created_at: str
    error: str


@dataclass(frozen=True)
class RelationListProjection:
    app_home: str
    database_error: str | None
    target_type: str
    target_id: str
    limit: int
    returned_count: int
    invalid_relation_count: int
    relations: tuple[RelationProjection, ...]
    invalid_relations: tuple[InvalidRelationProjection, ...]


class RelationRegistryReader(Protocol):
    def list_relations(
        self,
        *,
        target_type: str,
        target_id: str,
        limit: int,
    ) -> RelationListProjection: ...


@dataclass(frozen=True)
class JobProjection:
    id: str
    job_type: str
    state: str
    payload_keys: tuple[str, ...]
    payload_redacted: bool
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class JobListProjection:
    app_home: str
    database_error: str | None
    limit: int
    returned_count: int
    jobs: tuple[JobProjection, ...]


@dataclass(frozen=True)
class RunProjection:
    id: str
    job_id: str
    state: str
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class RunListProjection:
    app_home: str
    database_error: str | None
    job_id: str
    limit: int
    returned_count: int
    runs: tuple[RunProjection, ...]


@dataclass(frozen=True)
class MoveProjection:
    id: str
    run_id: str
    sequence: int
    move_type: str
    state: str
    payload_keys: tuple[str, ...]
    payload_redacted: bool
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class MoveListProjection:
    app_home: str
    database_error: str | None
    run_id: str
    limit: int
    returned_count: int
    moves: tuple[MoveProjection, ...]


class RuntimeJobReader(Protocol):
    def list_jobs(self, *, limit: int) -> JobListProjection: ...


class RuntimeRunReader(Protocol):
    def list_runs(self, *, job_id: str, limit: int) -> RunListProjection: ...


class RuntimeMoveReader(Protocol):
    def list_moves(self, *, run_id: str, limit: int) -> MoveListProjection: ...


@dataclass(frozen=True)
class SettingProjection:
    scope_type: str
    scope_id: str
    key: str
    value: Any
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class SettingListProjection:
    app_home: str
    database_error: str | None
    scope_type: str
    scope_id: str
    limit: int
    returned_count: int
    settings: tuple[SettingProjection, ...]


class SettingRegistryReader(Protocol):
    def list_settings(
        self,
        *,
        scope_type: str,
        scope_id: str,
        limit: int,
    ) -> SettingListProjection: ...


class StatusReader(Protocol):
    def status(self) -> KernelStatus: ...


@dataclass(frozen=True)
class CoreStorageDetail:
    label: str
    value: str
    help: str = ""


@dataclass(frozen=True)
class CoreStorageProjection:
    engine: str
    provider_id: str
    profile: str
    available: bool
    home: str
    store_id: str
    history_id: str
    selection_revision: int
    details: tuple[CoreStorageDetail, ...]


class CoreStorageReader(Protocol):
    def inspect(self) -> CoreStorageProjection: ...

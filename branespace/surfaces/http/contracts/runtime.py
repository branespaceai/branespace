from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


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

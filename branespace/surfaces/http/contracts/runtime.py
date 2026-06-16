from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class JobProjection:
    id: str
    job_type: str
    state: str
    payload: Mapping[str, Any]
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class JobListProjection:
    app_home: str
    database_error: str | None
    limit: int
    returned_count: int
    jobs: tuple[JobProjection, ...]


class RuntimeJobReader(Protocol):
    def list_jobs(self, *, limit: int) -> JobListProjection: ...

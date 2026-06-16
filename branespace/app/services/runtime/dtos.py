from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class JobResult:
    id: str
    job_type: str
    state: str
    payload: Mapping[str, Any]
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class JobListResult:
    app_home: Path
    database_error: str | None
    limit: int
    returned_count: int
    jobs: tuple[JobResult, ...]

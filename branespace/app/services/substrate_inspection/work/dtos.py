from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


class BackgroundWorkInvalidRequest(ValueError):
    """The bounded work-page request is invalid."""


class BackgroundWorkUnavailable(RuntimeError):
    """A complete, coherent owner projection could not be read."""


@dataclass(frozen=True, slots=True)
class BackgroundWorkProgress:
    unit: Literal["source_revisions"]
    completed: int
    total: int


@dataclass(frozen=True, slots=True)
class BackgroundWorkItem:
    key: str
    kind: Literal["agent_turn", "relevance_index", "memory_revectorization", "job"]
    title: str
    owner_state: str
    job_state: str | None
    session_id: str | None
    turn_id: str | None
    job_id: str | None
    run_id: str | None
    move_id: str | None
    source_plugin_id: str | None
    owner_plugin_id: str | None
    created_at: str
    updated_at: str
    progress: BackgroundWorkProgress | None


@dataclass(frozen=True, slots=True)
class BackgroundWorkPage:
    items: tuple[BackgroundWorkItem, ...]
    total_count: int
    has_more: bool
    next_cursor: str | None
    observed_at: str

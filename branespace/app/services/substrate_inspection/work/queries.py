from __future__ import annotations

import base64
import json
from dataclasses import replace
from pathlib import Path

from branespace.app.services.memory.revectorizations.operator.queries import (
    project_memory_revectorization_status,
)
from branespace.app.services.relevance.maintenance.operator import project_index_work_progress
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.runs.agent_run_primitives import AGENT_RUN_JOB_TYPE
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionJobAuthorization,
    RelevanceHostProjectionJobMetadata,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.substrate.notifications import BackgroundWorkSource

from .dtos import (
    BackgroundWorkInvalidRequest,
    BackgroundWorkItem,
    BackgroundWorkPage,
    BackgroundWorkProgress,
    BackgroundWorkUnavailable,
)


def read_background_work(
    home: Path,
    *,
    limit: int = 50,
    cursor: str | None = None,
    storage_provider: ConversationStorageProvider,
    expected_history=None,
) -> BackgroundWorkPage:
    """Read ongoing owner records, not a scheduler or a claim about process liveness."""
    if not isinstance(home, Path) or type(limit) is not int or not 1 <= limit <= 100:
        raise BackgroundWorkInvalidRequest("Background work page input is invalid.")
    after = _decode_cursor(cursor)
    try:
        with storage_provider.session(readonly=True) as storage, storage.read_snapshot():
            history = storage.history.require_current(
                storage.admitted_history if expected_history is None else expected_history
            )
            snapshot = storage.background_work.read_snapshot(
                limit=limit,
                after=after,
                authority_scope=f"app_home:{resolve_home(home)}",
            )
            items = tuple(_project(source) for source in snapshot.sources)
            storage.history.require_current(history)
        next_cursor = None
        if snapshot.has_more:
            last = snapshot.sources[-1]
            next_cursor = (
                base64.urlsafe_b64encode(
                    json.dumps([1, last.created_at, last.key], separators=(",", ":")).encode()
                )
                .decode()
                .rstrip("=")
            )
        return BackgroundWorkPage(
            items, snapshot.total_count, snapshot.has_more, next_cursor, snapshot.observed_at
        )
    except Exception:
        # No owner payloads, raw database exceptions, or partial "all done" pages.
        raise BackgroundWorkUnavailable("Background work is unavailable.") from None


def _decode_cursor(cursor: str | None) -> tuple[str, str] | None:
    if cursor is None:
        return None
    try:
        if type(cursor) is not str or not 1 <= len(cursor) <= 4096:
            raise ValueError
        raw = base64.b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True)
        value = json.loads(raw)
        if (
            type(value) is not list
            or len(value) != 3
            or type(value[0]) is not int
            or value[0] != 1
            or any(type(part) is not str or not part or len(part) > 1024 for part in value[1:])
            or not value[2].startswith(("turn:", "job:"))
        ):
            raise ValueError
        return value[1], value[2]
    except ValueError, TypeError, UnicodeError:
        raise BackgroundWorkInvalidRequest("Background work cursor is invalid.") from None


def _project(source: BackgroundWorkSource) -> BackgroundWorkItem:
    turn, job = source.turn, source.job
    item = BackgroundWorkItem(
        key=source.key,
        kind="job",
        title="Background operation",
        owner_state="owner_unavailable"
        if job and job.job_type == AGENT_RUN_JOB_TYPE
        else (job.state.value if job else "queued"),
        job_state=None if job is None else job.state.value,
        session_id=None,
        turn_id=None,
        job_id=None if job is None else job.id,
        run_id=None,
        move_id=None,
        source_plugin_id=None,
        owner_plugin_id=None,
        created_at=source.created_at,
        updated_at=job.updated_at if job else turn.updated_at,
        progress=None,
    )
    if turn is not None:
        return replace(
            item,
            kind="agent_turn",
            title="Agent work",
            owner_state=turn.state.value,
            session_id=turn.conversation_id,
            turn_id=turn.turn_id,
            run_id=source.run_id,
            move_id=turn.move_id,
            owner_plugin_id=turn.selection.agent_provider_plugin_id,
            updated_at=max(turn.updated_at, item.updated_at),
        )
    if source.relevance is not None:
        record = source.relevance
        expected = RelevanceHostProjectionJobAuthorization.from_metadata(
            job_id=job.id, metadata=RelevanceHostProjectionJobMetadata.from_payload(job.payload)
        )
        if expected != record.authorization:
            raise ValueError("Index work owner evidence does not match.")
        state, completed, total = project_index_work_progress(record)
        return replace(
            item,
            kind="relevance_index",
            title="Related-item indexing",
            owner_state=state,
            source_plugin_id=expected.payload["source_plugin_id"],
            owner_plugin_id=expected.payload["provider_plugin_id"],
            updated_at=max(item.updated_at, record.updated_at),
            progress=BackgroundWorkProgress("source_revisions", completed, total),
        )
    if source.memory is not None:
        status = project_memory_revectorization_status(job, source.memory)
        return replace(
            item,
            kind="memory_revectorization",
            title="Memory rebuilding",
            owner_state=status.authorization_state,
            owner_plugin_id=status.memory_provider_plugin_id,
            updated_at=max(item.updated_at, source.memory.updated_at),
        )
    return item

"""Request-owned conversation observations with bounded, advisory change hints."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request

from branespace.surfaces.http.application.services import HttpRequestDrainSignal

from .contracts import (
    AgentSessionActivityProjection,
    AgentSessionCorpusRevisionProjection,
    AgentSessionEndpoint,
    AgentSessionEndpointRejected,
    AgentSessionEndpointUnavailable,
    AgentSessionProjection,
)
from .schemas import AgentSessionActivityResponse, AgentSessionResponse

SESSION_STREAM_POLL_SECONDS = 0.1
SESSION_STREAM_PROJECTION_POLL_SECONDS = 0.5
SESSION_STREAM_KEEPALIVE_SECONDS = 15.0


def _request_drain_started(signal: HttpRequestDrainSignal | None) -> bool:
    return signal is not None and signal.is_set()


async def _session_stream(
    *,
    request: Request,
    endpoint: AgentSessionEndpoint,
    session_id: str,
    limit: int,
    initial: AgentSessionProjection,
    initial_activity_cursor: dict[str, int] | None = None,
    output_text_snapshot: bool = False,
    request_drain_signal: HttpRequestDrainSignal | None = None,
) -> AsyncIterator[bytes]:
    projection = initial
    fingerprint: tuple[object, ...] | None = None
    activity_cursor = dict(initial_activity_cursor or {})
    elapsed_since_keepalive = 0.0
    elapsed_since_projection = 0.0
    waiter = None
    try:
        while not await request.is_disconnected():
            if _request_drain_started(request_drain_signal):
                return
            next_fingerprint = _session_projection_fingerprint(projection)
            if next_fingerprint != fingerprint:
                response = AgentSessionResponse.from_projection(projection)
                yield _encode_session_snapshot(response)
                fingerprint = next_fingerprint
                elapsed_since_keepalive = 0.0
            if _request_drain_started(request_drain_signal):
                return
            try:
                activity = await run_in_threadpool(
                    endpoint.activity_snapshot,
                    session_id=session_id,
                    after_by_turn=activity_cursor,
                )
            except AgentSessionEndpointRejected, AgentSessionEndpointUnavailable:
                if not _request_drain_started(request_drain_signal):
                    yield b"event: unavailable\ndata: {}\n\n"
                return
            if _request_drain_started(request_drain_signal):
                return
            for item in activity:
                if _request_drain_started(request_drain_signal):
                    return
                previous_sequence = activity_cursor.setdefault(item.turn_id, 0)
                activity_cursor[item.turn_id] = max(
                    previous_sequence,
                    item.sequence,
                )
                if item.kind == "output_text_snapshot" and not output_text_snapshot:
                    continue
                yield _encode_agent_activity(item)
                elapsed_since_keepalive = 0.0
            if (
                next_fingerprint == fingerprint
                and not activity
                and elapsed_since_keepalive >= SESSION_STREAM_KEEPALIVE_SECONDS
            ):
                yield b": keepalive\n\n"
                elapsed_since_keepalive = 0.0

            # A terminal durable snapshot is the authoritative completion fact.
            # Flush any activity retained for that snapshot, then close the
            # operation-scoped transport instead of leaving an idle browser (or a
            # development proxy after reload/HMR) polling Core indefinitely.
            if projection.summary.active_turn_state is None:
                return

            if await _wait_for_drain(request_drain_signal, SESSION_STREAM_POLL_SECONDS):
                return
            elapsed_since_keepalive += SESSION_STREAM_POLL_SECONDS
            elapsed_since_projection += SESSION_STREAM_POLL_SECONDS
            if await request.is_disconnected() or _request_drain_started(request_drain_signal):
                return
            if elapsed_since_projection < SESSION_STREAM_PROJECTION_POLL_SECONDS:
                continue
            elapsed_since_projection = 0.0
            try:
                if waiter is None:
                    # Capture before the first refresh, including changes between
                    # the route's initial read and generator startup. Always read
                    # once after capture so that interval cannot lose a terminal.
                    waiter = await _open_wait(endpoint)
                elif not await run_in_threadpool(waiter.changed):
                    # A hint only suppresses a duplicate read; it discloses no
                    # retained snapshot. Any change still requires full authority.
                    continue
                projection = await run_in_threadpool(
                    endpoint.get,
                    session_id=session_id,
                    limit=limit,
                    after_sequence=None,
                )
                if _request_drain_started(request_drain_signal):
                    return
                projection = await _projection_with_latest_turn(
                    endpoint=endpoint,
                    projection=projection,
                )
            except AgentSessionEndpointRejected, AgentSessionEndpointUnavailable:
                if not _request_drain_started(request_drain_signal):
                    yield b"event: unavailable\ndata: {}\n\n"
                return
    finally:
        if waiter is not None:
            await run_in_threadpool(waiter.close)


async def _projection_with_latest_turn(
    *,
    endpoint: AgentSessionEndpoint,
    projection: AgentSessionProjection,
) -> AgentSessionProjection:
    """Keep lifecycle streams current even when the first bounded page is full."""
    latest_turn_id = projection.summary.latest_turn_id
    if latest_turn_id is None or any(turn.turn_id == latest_turn_id for turn in projection.turns):
        return projection
    latest_turn = await run_in_threadpool(
        endpoint.get_turn,
        session_id=projection.summary.session_id,
        turn_id=latest_turn_id,
    )
    turns = tuple(
        sorted(
            (*projection.turns, latest_turn),
            key=lambda turn: (turn.accepted_event_sequence, turn.turn_id),
        )
    )
    return AgentSessionProjection(
        summary=projection.summary,
        turns=turns,
        has_more=projection.has_more,
        next_cursor=projection.next_cursor,
    )


def _session_projection_fingerprint(
    projection: AgentSessionProjection,
) -> tuple[object, ...]:
    return (
        projection.summary.revision,
        projection.summary.archived,
        projection.summary.updated_at,
        # Optional usage can advance between lifecycle events during a Run.
        tuple(
            (turn.turn_id, turn.revision, turn.state, turn.token_usage, turn.context_compaction)
            for turn in projection.turns
        ),
        projection.has_more,
        projection.next_cursor,
    )


def _encode_session_snapshot(response: AgentSessionResponse) -> bytes:
    payload = json.dumps(
        response.model_dump(mode="json"),
        ensure_ascii=False,
        separators=(",", ":"),
    )
    latest_sequence = max(
        (turn.latest_event_sequence for turn in response.turns),
        default=0,
    )
    event_id = f"{response.session.revision}.{latest_sequence}"
    return f"id: {event_id}\nevent: session\ndata: {payload}\n\n".encode()


def _encode_agent_activity(activity: AgentSessionActivityProjection) -> bytes:
    response = AgentSessionActivityResponse.from_projection(activity)
    payload = json.dumps(
        response.model_dump(mode="json"),
        ensure_ascii=False,
        separators=(",", ":"),
    )
    event_id = f"activity.{activity.turn_id}.{activity.sequence}"
    return f"id: {event_id}\nevent: activity\ndata: {payload}\n\n".encode()



async def wait_for_corpus_revision(
    *,
    request: Request,
    endpoint: AgentSessionEndpoint,
    after_revision: int,
    wait_milliseconds: int,
    request_drain_signal: HttpRequestDrainSignal | None,
    poll_seconds: float,
    require_authority: Callable[[], object],
) -> AgentSessionCorpusRevisionProjection:
    """Observe a process-local pulse between authorized watermark reads.

    The initial pulse precedes the initial read, so a change during acquisition
    remains observable on the next tick. An unchanged response carries only the
    already-read watermark; bearer admission remains fresh before returning it.
    """
    deadline = asyncio.get_running_loop().time() + wait_milliseconds / 1_000
    waiter = None
    try:
        require_authority()
        if wait_milliseconds:
            waiter = await _open_wait(endpoint)
        projection = await run_in_threadpool(endpoint.corpus_revision)
        while waiter is not None and projection.revision <= after_revision:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0 or await request.is_disconnected():
                break
            drained = await _wait_for_drain(
                request_drain_signal, min(poll_seconds, remaining)
            )
            if drained or asyncio.get_running_loop().time() >= deadline:
                break
            if await run_in_threadpool(waiter.changed):
                require_authority()
                projection = await run_in_threadpool(endpoint.corpus_revision)
                if projection.revision > after_revision:
                    return projection
        if waiter is not None and projection.revision <= after_revision:
            require_authority()
            if await run_in_threadpool(waiter.changed):
                projection = await run_in_threadpool(endpoint.corpus_revision)
        return projection
    finally:
        if waiter is not None:
            await run_in_threadpool(waiter.close)


async def _open_wait(endpoint):
    # Cancellation cannot lose a logical owner returned by an already dispatched
    # native acquisition. Wait for that bounded acquisition, close, then propagate.
    acquisition = asyncio.create_task(run_in_threadpool(endpoint.open_corpus_revision_wait))
    try:
        return await asyncio.shield(acquisition)
    except asyncio.CancelledError:
        waiter = await acquisition
        await run_in_threadpool(waiter.close)
        raise


async def _wait_for_drain(signal, delay):
    if signal is None:
        await asyncio.sleep(delay)
        return False
    if signal.is_set():
        return True
    try:
        await asyncio.wait_for(signal.wait(), timeout=delay)
    except TimeoutError:
        return signal.is_set()
    return True

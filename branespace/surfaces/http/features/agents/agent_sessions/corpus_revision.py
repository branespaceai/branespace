"""Request-owned corpus waiting; every disclosed watermark is freshly authorized."""

import asyncio
from collections.abc import Callable

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request

from branespace.surfaces.http.application.services import HttpRequestDrainSignal

from .contracts import AgentSessionCorpusRevisionProjection, AgentSessionEndpoint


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
    """Observe only an advisory event-prefix pulse between full authorized reads.

    The initial pulse precedes the initial read, so a change during acquisition
    remains observable on the next tick. Neither pulse nor prior projection can
    authorize the final response after waiting.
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

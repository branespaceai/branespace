"""Settle forbidden asynchronous Memory handler results before releasing custody."""

from __future__ import annotations

import asyncio
import inspect
from contextlib import suppress
from threading import Event


def _require_synchronous_handler_thread() -> None:
    """Keep async-result cleanup on the exact thread that owns the context."""

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return
    raise ValueError


def _is_escaped_handler_result(value: object) -> bool:
    return inspect.isawaitable(value) or inspect.isgenerator(value) or inspect.isasyncgen(value)


def _close_escaped_handler_result(value: object) -> None:
    """Finish or poison a forbidden continuation before its runtime scope ends."""

    if inspect.isasyncgen(value):
        _run_async_cleanup(value.aclose())
        return
    if inspect.isgenerator(value) or inspect.iscoroutine(value):
        value.close()
        return
    if asyncio.isfuture(value):
        _cancel_future_to_completion(value)
        return
    if inspect.isawaitable(value):
        _cancel_or_close_custom_awaitable(value)


def _run_async_cleanup(awaitable: object) -> None:
    async def finish() -> None:
        await awaitable  # type: ignore[misc]

    asyncio.run(finish())


def _cancel_future_to_completion(value: object) -> None:
    if not asyncio.isfuture(value):
        raise ValueError
    future = value
    loop = future.get_loop()
    if future.done():
        _consume_future_outcome(future)
        return
    if loop.is_closed():
        with suppress(Exception):
            future.cancel()
        _force_close_task_coroutine(future)
        if future.done():
            _consume_future_outcome(future)
        return
    if loop.is_running():
        completed = Event()

        def cancel() -> None:
            future.cancel()
            future.add_done_callback(lambda _future: completed.set())

        loop.call_soon_threadsafe(cancel)
        completed.wait()
        _consume_future_outcome(future)
        return
    future.cancel()

    async def settle() -> None:
        with suppress(BaseException):
            await future

    loop.run_until_complete(settle())
    _consume_future_outcome(future)


def _complete_future_cleanup(value: object) -> None:
    if not asyncio.isfuture(value):
        raise ValueError
    future = value
    loop = future.get_loop()
    if future.done():
        _consume_future_outcome(future)
        return
    if loop.is_closed():
        _force_close_task_coroutine(future)
        raise ValueError
    if loop.is_running():
        completed = Event()
        loop.call_soon_threadsafe(
            future.add_done_callback,
            lambda _future: completed.set(),
        )
        completed.wait()
        _consume_future_outcome(future)
        return

    async def settle() -> None:
        with suppress(BaseException):
            await future

    loop.run_until_complete(settle())
    _consume_future_outcome(future)


def _consume_future_outcome(future: object) -> None:
    if not asyncio.isfuture(future) or not future.done():
        raise ValueError
    try:
        result = future.result()
    except BaseException:
        return
    if _is_escaped_handler_result(result):
        _close_escaped_handler_result(result)


def _force_close_task_coroutine(future: object) -> None:
    if not isinstance(future, asyncio.Task):
        return
    coroutine = future.get_coro()
    close = getattr(coroutine, "close", None)
    if callable(close):
        with suppress(Exception):
            close()
    with suppress(Exception):
        future._log_destroy_pending = False  # type: ignore[attr-defined]


def _cancel_or_close_custom_awaitable(value: object) -> None:
    first_failure: BaseException | None = None
    close_was_callable = False
    for method_name in ("cancel", "close"):
        try:
            cleanup = getattr(value, method_name, None)
            if not callable(cleanup):
                continue
            if method_name == "close":
                close_was_callable = True
            _complete_custom_cleanup_result(owner=value, result=cleanup())
        except BaseException as exc:
            if first_failure is None:
                first_failure = exc
    if not close_was_callable:
        try:
            iterator = value.__await__()  # type: ignore[attr-defined]
            iterator_close = getattr(iterator, "close", None)
            if not callable(iterator_close):
                raise ValueError
            _complete_custom_cleanup_result(owner=value, result=iterator_close())
        except BaseException as exc:
            if first_failure is None:
                first_failure = exc
    if first_failure is not None:
        raise first_failure


def _complete_custom_cleanup_result(*, owner: object, result: object) -> None:
    if result is None or isinstance(result, bool | int | str | bytes):
        return
    if result is owner:
        raise ValueError
    if inspect.isasyncgen(result):
        _run_async_cleanup(result.aclose())
        return
    if inspect.isgenerator(result):
        result.close()
        return
    if asyncio.isfuture(result):
        _complete_future_cleanup(result)
        return
    if inspect.isawaitable(result):
        _run_async_cleanup(result)

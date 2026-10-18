"""Retain managed-client cleanup and native-work custody across observer cancellation."""

import asyncio
from contextlib import contextmanager


async def await_owned(task):
    """Settle the retained owner task before propagating observer cancellation.

    Shielding once leaves cleanup running after the observer exits. Repeated
    cancellation must instead leave the same cleanup task owned and awaited.
    """
    cancellation = None
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError as error:
            if cancellation is None:
                cancellation = error
    result = task.result()
    if cancellation is not None:
        raise cancellation
    return result


class ManagedUpdateCustody:
    """Local managed-client work retained independently of an HTTP observer.

    The concrete owner supplies its ceremony/task activity and closing state.
    This does not authorize work or replace HTTP and whole-instance admission.
    """

    def __init__(self, *, busy, closing):
        self._busy, self._closing = busy, closing
        self._loop = None
        self._hold = None
        self._native = set()
        self._continuations = 0
        self._closed = False
        self._native_cancelled = False

    def _bind_loop(self):
        loop = asyncio.get_running_loop()
        if self._loop is None:
            self._loop = loop
        if self._loop is not loop:
            raise RuntimeError("Managed update custody is unavailable.")

    def _require_live(self):
        self._bind_loop()
        if self._closed or self._closing() or self._native_cancelled:
            raise RuntimeError("Managed update custody is unavailable.")

    def require_new_work(self):
        self._require_live()
        if self._hold is not None:
            raise RuntimeError("Managed work is paused for an update.")

    def pause_for_update(self):
        self.require_new_work()
        self._hold = hold = object()
        return hold

    def _require_hold(self, hold):
        self._require_live()
        if hold is None or hold is not self._hold:
            raise RuntimeError("Managed update custody is unavailable.")

    def update_pause_settled(self, hold):
        self._require_hold(hold)
        return not (self._native or self._continuations or self._busy())

    def resume_after_update(self, hold):
        self._require_hold(hold)
        self._hold = None

    @contextmanager
    def continuation(self):
        self._bind_loop()
        if self._closed:
            raise RuntimeError("Managed native work is closed.")
        self._continuations += 1
        try:
            yield
        finally:
            self._continuations -= 1

    async def run_native(self, operation, *args, **kwargs):
        self._bind_loop()
        if self._closed:
            raise RuntimeError("Managed native work is closed.")
        task = asyncio.create_task(asyncio.to_thread(operation, *args, **kwargs))
        self._native.add(task)

        def settled(done):
            self._native.discard(done)
            if done.cancelled():
                self._native_cancelled = True
            else:
                done.exception()  # Observe failure without logging arguments or results.

        task.add_done_callback(settled)
        # Cancellation of the observer cannot retire the native call's custody.
        return await asyncio.shield(task)

    async def close(self):
        self._bind_loop()
        self._closed = True
        if self._native:
            await await_owned(asyncio.gather(*tuple(self._native), return_exceptions=True))

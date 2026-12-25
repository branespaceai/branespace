"""Accept a retained Windows listener without attaching it to a process IOCP."""

from __future__ import annotations

import asyncio
import select
import socket
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress


class RetainedListenerServer:
    """Uvicorn's small server interface over an externally accepted socket.

    Only readiness waiting runs in the dedicated worker. Acceptance, ownership
    transfer and protocol callbacks all stay on the ASGI loop. There is at most
    one pending wait and one connection awaiting transport creation; established
    transports remain owned and drained by Uvicorn. The caller owns the listener.
    """

    def __init__(self, listener: socket.socket, protocol: Callable[[], asyncio.Protocol]):
        self._listener = listener
        self._protocol = protocol
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="core-listener")
        self._task: asyncio.Task[None] | None = None
        self._closed = False
        self.failure: Exception | None = None

    async def start(self, *, backlog: int) -> None:
        loop = asyncio.get_running_loop()
        try:
            self._listener.setblocking(False)
            self._listener.listen(backlog)
            # Prove the native wait works before the caller publishes readiness.
            await loop.run_in_executor(self._pool, self._wait_readable, 0.0)
            self._task = loop.create_task(self._accept(), name="core-listener-accept")
        except BaseException:
            self.close()
            await self.wait_closed()
            raise

    def _wait_readable(self, timeout: float) -> bool:
        return bool(select.select([self._listener], [], [], timeout)[0])

    async def _accept(self) -> None:
        loop = asyncio.get_running_loop()
        try:
            while not self._closed:
                # A dedicated single worker avoids application executor starvation.
                # It never owns accepted sockets, so cancellation cannot lose one.
                readable = await loop.run_in_executor(self._pool, self._wait_readable, 0.1)
                if self._closed or not readable:
                    continue
                try:
                    peer, _ = self._listener.accept()
                except BlockingIOError, ConnectionAbortedError, ConnectionResetError:
                    continue
                try:
                    peer.setblocking(False)
                    peer.set_inheritable(False)
                    await loop.connect_accepted_socket(self._protocol, peer)
                except BaseException:
                    peer.close()
                    raise
        except asyncio.CancelledError:
            if not self._closed:
                self.failure = RuntimeError("Core listener acceptance was interrupted.")
        except Exception as exc:
            self.failure = exc

    def close(self) -> None:
        self._closed = True
        if self._task is not None:
            self._task.cancel()

    async def wait_closed(self) -> None:
        if self._task is not None:
            with suppress(asyncio.CancelledError):
                await self._task
        # Any outstanding worker only runs select with a 100 ms ceiling. Join
        # it before the child may report settlement; never leave an accept thread.
        self._pool.shutdown(wait=True, cancel_futures=True)

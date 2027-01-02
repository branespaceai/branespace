"""Uvicorn process adapter for one supervised production Web Shell Core child."""

from __future__ import annotations

import asyncio
import socket
import sys
import threading
from collections.abc import Callable
from types import FrameType
from typing import Any

from branespace.app.server.application.retained_listener import RetainedListenerServer

# A planned runtime change lets finite requests finish before lifespan teardown.
# Registry reads and relevance queries have normal budgets longer than the short
# transport drain used for an externally requested stop. This is a ceiling, not
# a delay or a guarantee that every dependency will settle within it.
MANAGED_RUNTIME_REQUEST_DRAIN_TIMEOUT_SECONDS = 30
_WINDOWS_RETAINED_LISTENER = sys.platform == "win32"


class WebShellCoreChildError(RuntimeError):
    """The private supervised Core child could not start safely."""


class SupervisedRuntimeRolloverLatch:
    """Coalesce concurrent rollover requests for one supervised Core generation."""

    __slots__ = ("_armed", "_operator_restart", "_update_stop", "_record_preparation", "_lock")

    def __init__(self) -> None:
        self._armed = False
        self._operator_restart = False
        self._update_stop = False
        self._record_preparation = None
        self._lock = threading.Lock()

    @property
    def armed(self) -> bool:
        with self._lock:
            return self._armed

    def request(self) -> bool:
        """Arm once and report whether this call won the single-flight request."""

        with self._lock:
            if self._armed or self._record_preparation is not None:
                return False
            self._armed = True
            return True

    @property
    def operator_restart(self) -> bool:
        with self._lock:
            return self._operator_restart

    def request_operator_restart(self) -> bool:
        """Coalesce confirmations; upgrade an already planned plugin rollover."""
        with self._lock:
            if self._update_stop or self._record_preparation is not None:
                return False
            first = not self._operator_restart
            self._operator_restart = True
            self._armed = True
            return first

    @property
    def update_stop(self) -> bool:
        with self._lock:
            return self._update_stop

    def request_update_stop(self) -> bool:
        with self._lock:
            if self._armed or self._record_preparation is not None:
                return False
            self._armed = self._update_stop = True
            return True

    def stage_record_preparation(self, intent) -> bool:
        from branespace.app.services.extensions.management.lifecycle.record_handoff import (
            RecordPreparationIntent,
        )

        with self._lock:
            if type(intent) is not RecordPreparationIntent:
                return False
            if self._armed or self._record_preparation is not None:
                return False
            self._record_preparation = intent
            return True

    def request_record_preparation(self) -> bool:
        """Only the accepted response finalizer may arm an exact staged request."""
        with self._lock:
            if self._armed or self._record_preparation is None:
                return False
            self._armed = True
            return True

    @property
    def record_preparation(self):
        with self._lock:
            return self._record_preparation if self._armed else None


def serve_web_shell_core_child(
    *,
    app: Any,
    listener: socket.socket,
    request_drain_signal: asyncio.Event,
    publish_ready: Callable[[], None],
    runtime_rollover_requested: Callable[[], bool] | None = None,
    parent_shutdown_requested: Callable[[], bool] | None = None,
    begin_request_drain: Callable[[], None] | None = None,
) -> bool:
    """Serve one already-bound loopback listener and publish readiness once started."""

    from branespace.app.server.application.main import (
        SERVER_GRACEFUL_REQUEST_DRAIN_TIMEOUT_SECONDS,
    )

    try:
        import uvicorn
    except ImportError as exc:
        raise WebShellCoreChildError("Branespace server dependencies are unavailable.") from exc

    runtime_rollover_started = False
    external_shutdown_requested = False
    graceful_shutdown_completed = False
    retained_server: RetainedListenerServer | None = None

    class ReadyServer(uvicorn.Server):
        async def serve(self, sockets: list[socket.socket] | None = None) -> None:
            try:
                await super().serve(sockets=sockets)
            finally:
                if retained_server is not None:
                    retained_server.close()
                    await retained_server.wait_closed()

        async def startup(self, sockets: list[socket.socket] | None = None) -> None:
            nonlocal retained_server
            if _WINDOWS_RETAINED_LISTENER:
                # Uvicorn still owns lifespan and protocol/drain state. Do not
                # associate the supervisor-retained listener with this child's
                # IOCP: Winsock keeps that association across duplicated handles,
                # preventing the next Core process from accepting connections.
                await super().startup(sockets=[])
                if not self.started:
                    return
                self.started = False
                retained_server = RetainedListenerServer(
                    listener,
                    lambda: self.config.http_protocol_class(
                        config=self.config,
                        server_state=self.server_state,
                        app_state=self.lifespan.state,
                        _loop=asyncio.get_running_loop(),
                    ),
                )
                try:
                    await retained_server.start(backlog=self.config.backlog)
                except BaseException:
                    await self.lifespan.shutdown()
                    raise
                self.servers = [retained_server]
                self.started = True
            else:
                await super().startup(sockets=sockets)
            if self.started:
                try:
                    publish_ready()
                except BaseException:
                    # Uvicorn skips its shutdown path if startup raises after binding.
                    request_drain_signal.set()
                    await self.shutdown(sockets=sockets)
                    raise

        def handle_exit(self, sig: int, frame: FrameType | None) -> None:
            nonlocal external_shutdown_requested
            external_shutdown_requested = True
            request_drain_signal.set()
            super().handle_exit(sig, frame)

        async def on_tick(self, counter: int) -> bool:
            nonlocal runtime_rollover_started, external_shutdown_requested
            if retained_server is not None and retained_server.failure is not None:
                external_shutdown_requested = True
                request_drain_signal.set()
                self.should_exit = True
            if parent_shutdown_requested is not None and parent_shutdown_requested():
                external_shutdown_requested = True
                request_drain_signal.set()
                self.should_exit = True
            if (
                runtime_rollover_requested is not None
                and runtime_rollover_requested()
                and not self.should_exit
                and not self.force_exit
            ):
                runtime_rollover_started = True
                request_drain_signal.set()
                self.should_exit = True
            return await super().on_tick(counter)

        async def shutdown(self, sockets: list[socket.socket] | None = None) -> None:
            nonlocal graceful_shutdown_completed, external_shutdown_requested
            if runtime_rollover_started and not external_shutdown_requested:
                # Fence new host work without cancelling or tearing down the
                # owners of requests that are still completing. Settlement stays
                # in the existing lifespan, after Uvicorn's bounded drain.
                if begin_request_drain is not None:
                    begin_request_drain()
                self.config.timeout_graceful_shutdown = (
                    MANAGED_RUNTIME_REQUEST_DRAIN_TIMEOUT_SECONDS
                )
            await super().shutdown(sockets=sockets)
            if parent_shutdown_requested is not None and parent_shutdown_requested():
                # Parent loss during lifespan settlement cannot become a
                # successful planned rollover when on_tick has already stopped.
                external_shutdown_requested = True
            lifespan = getattr(self, "lifespan", None)
            graceful_shutdown_completed = (
                not self.force_exit
                and lifespan is not None
                and getattr(lifespan, "startup_failed", True) is False
                and getattr(lifespan, "shutdown_failed", True) is False
                and getattr(lifespan, "error_occurred", True) is False
            )

    config = uvicorn.Config(
        app,
        access_log=False,
        host="127.0.0.1",
        port=listener.getsockname()[1],
        timeout_graceful_shutdown=SERVER_GRACEFUL_REQUEST_DRAIN_TIMEOUT_SECONDS,
    )
    server = ReadyServer(config=config)
    server.run(sockets=[listener])
    if retained_server is not None and retained_server.failure is not None:
        raise WebShellCoreChildError(
            "Branespace Core listener stopped accepting connections."
        ) from retained_server.failure
    if not server.started:
        raise WebShellCoreChildError("Branespace Core listener did not start.")
    return (
        runtime_rollover_started
        and not external_shutdown_requested
        and not bool(getattr(server, "force_exit", False))
        and graceful_shutdown_completed
    )

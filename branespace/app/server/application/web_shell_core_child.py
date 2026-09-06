"""Uvicorn process adapter for one supervised production Web Shell Core child."""

from __future__ import annotations

import asyncio
import socket
import threading
from collections.abc import Callable
from types import FrameType
from typing import Any

from branespace.app.server.application.main import (
    SERVER_GRACEFUL_REQUEST_DRAIN_TIMEOUT_SECONDS,
)


class WebShellCoreChildError(RuntimeError):
    """The private supervised Core child could not start safely."""


class SupervisedRuntimeRolloverLatch:
    """Coalesce concurrent rollover requests for one supervised Core generation."""

    __slots__ = ("_armed", "_lock")

    def __init__(self) -> None:
        self._armed = False
        self._lock = threading.Lock()

    @property
    def armed(self) -> bool:
        with self._lock:
            return self._armed

    def request(self) -> bool:
        """Arm once and report whether this call won the single-flight request."""

        with self._lock:
            if self._armed:
                return False
            self._armed = True
            return True


def serve_web_shell_core_child(
    *,
    app: Any,
    listener: socket.socket,
    request_drain_signal: asyncio.Event,
    publish_ready: Callable[[], None],
    runtime_rollover_requested: Callable[[], bool] | None = None,
) -> bool:
    """Serve one already-bound loopback listener and publish readiness once started."""

    try:
        import uvicorn
    except ImportError as exc:
        raise WebShellCoreChildError("Branespace server dependencies are unavailable.") from exc

    runtime_rollover_started = False
    external_shutdown_requested = False
    graceful_shutdown_completed = False

    class ReadyServer(uvicorn.Server):
        async def startup(self, sockets: list[socket.socket] | None = None) -> None:
            await super().startup(sockets=sockets)
            if self.started:
                publish_ready()

        def handle_exit(self, sig: int, frame: FrameType | None) -> None:
            nonlocal external_shutdown_requested
            external_shutdown_requested = True
            request_drain_signal.set()
            super().handle_exit(sig, frame)

        async def on_tick(self, counter: int) -> bool:
            nonlocal runtime_rollover_started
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
            nonlocal graceful_shutdown_completed
            await super().shutdown(sockets=sockets)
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
    if not server.started:
        raise WebShellCoreChildError("Branespace Core listener did not start.")
    return (
        runtime_rollover_started
        and not external_shutdown_requested
        and not bool(getattr(server, "force_exit", False))
        and graceful_shutdown_completed
    )

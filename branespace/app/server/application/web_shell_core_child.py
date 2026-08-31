"""Uvicorn process adapter for one supervised production Web Shell Core child."""

from __future__ import annotations

import asyncio
import socket
from collections.abc import Callable
from types import FrameType
from typing import Any

from branespace.app.server.application.main import (
    SERVER_GRACEFUL_REQUEST_DRAIN_TIMEOUT_SECONDS,
)


class WebShellCoreChildError(RuntimeError):
    """The private supervised Core child could not start safely."""


def serve_web_shell_core_child(
    *,
    app: Any,
    listener: socket.socket,
    request_drain_signal: asyncio.Event,
    publish_ready: Callable[[], None],
) -> None:
    """Serve one already-bound loopback listener and publish readiness once started."""

    try:
        import uvicorn
    except ImportError as exc:
        raise WebShellCoreChildError("Branespace server dependencies are unavailable.") from exc

    class ReadyServer(uvicorn.Server):
        async def startup(self, sockets: list[socket.socket] | None = None) -> None:
            await super().startup(sockets=sockets)
            if self.started:
                publish_ready()

        def handle_exit(self, sig: int, frame: FrameType | None) -> None:
            request_drain_signal.set()
            super().handle_exit(sig, frame)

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

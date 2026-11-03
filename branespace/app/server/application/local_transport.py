from __future__ import annotations

import asyncio
from contextlib import suppress
from importlib.util import find_spec
from types import FrameType
from typing import Any


def run_local_uvicorn(
    app: Any,
    *,
    uvicorn: Any,
    host: str,
    port: int,
    request_drain_signal: asyncio.Event,
    timeout_graceful_shutdown: int,
) -> None:
    graceful_shutdown_completed = False

    class RequestDrainServer(uvicorn.Server):
        def handle_exit(self, sig: int, frame: FrameType | None) -> None:
            request_drain_signal.set()
            super().handle_exit(sig, frame)

        async def shutdown(self, sockets=None):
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
        host=host,
        port=port,
        timeout_graceful_shutdown=timeout_graceful_shutdown,
    )
    server = RequestDrainServer(config=config)
    with suppress(KeyboardInterrupt):  # pragma: full coverage
        server.run()
    if not server.started:
        raise SystemExit(1)
    if not graceful_shutdown_completed:
        raise RuntimeError("Core shutdown did not settle its owned resources.")


SERVER_EXTRA_INSTALL_HINT = 'Install with: python -m pip install -e ".[server]"'


class ServerDependencyError(RuntimeError):
    pass


def require_server_dependency(module_name: str) -> None:
    if find_spec(module_name) is None:
        raise ServerDependencyError(
            f"HTTP server dependencies are not installed. {SERVER_EXTRA_INSTALL_HINT}"
        )

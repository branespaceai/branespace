from __future__ import annotations

import asyncio
from contextlib import suppress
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
    class RequestDrainServer(uvicorn.Server):
        def handle_exit(self, sig: int, frame: FrameType | None) -> None:
            request_drain_signal.set()
            super().handle_exit(sig, frame)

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


from __future__ import annotations

import asyncio
from contextlib import suppress
from importlib.util import find_spec
from types import FrameType
from typing import Any

from branespace.bootstrap.storage.runtime import personal_storage_runtime

DEFAULT_SERVER_HOST = "127.0.0.1"
DEFAULT_SERVER_PORT = 8765
# Give ordinary request tasks a brief drain window, then let Uvicorn cancel the
# transport task and enter ASGI lifespan shutdown. Long sequential work is
# shielded from transport cancellation and is settled there by host custody.
SERVER_GRACEFUL_REQUEST_DRAIN_TIMEOUT_SECONDS = 1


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


def run_standalone_server(
    *, app_home, host, port, plugin_source_roots, create_app, serve, graceful_shutdown_seconds
):
    with personal_storage_runtime(app_home):
        import uvicorn

        request_drain_signal = asyncio.Event()
        app = create_app(
            app_home=app_home,
            core_port=port,
            plugin_source_roots=plugin_source_roots,
            local_shell_authority_handoff_shell_url=None,
            request_drain_signal=request_drain_signal,
            reconcile_standard_agentic_foundation_on_start=True,
        )
        launch_url = getattr(app.state, "shell_authority_handoff_launch_url", None)
        if launch_url is not None:
            print(f"Trusted Web Shell launch URL: {launch_url}", flush=True)
            delattr(app.state, "shell_authority_handoff_launch_url")
            del launch_url
        serve(
            uvicorn=uvicorn,
            app=app,
            host=host,
            port=port,
            request_drain_signal=request_drain_signal,
            timeout_graceful_shutdown=graceful_shutdown_seconds,
        )
        return 0

"""Temporary setup-only HTTP composition, without ordinary Core services."""

from __future__ import annotations

import asyncio
import socket
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path
from types import FrameType
from urllib.parse import urlsplit

from fastapi import FastAPI
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from branespace.app.runtime.storage_setup.authority import StorageSetupAuthority
from branespace.app.runtime.storage_setup.operations import StorageSetupOwner
from branespace.bootstrap.home.paths import resolve_home
from branespace.surfaces.http.features.governance.storage_setup.contracts import (
    StorageSetupServices,
)
from branespace.surfaces.http.features.governance.storage_setup.routes import (
    get_storage_setup_services,
    router,
)


class _NoStore:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def send_uncached(message: Message) -> None:
            if message["type"] == "http.response.start":
                message = dict(message)
                message["headers"] = [
                    (key, value)
                    for key, value in message.get("headers", [])
                    if key.lower() != b"cache-control"
                ] + [(b"cache-control", b"no-store")]
            await send(message)

        await self.app(scope, receive, send_uncached)


class _ShellProxyTransport:
    """Admit the fixed loopback proxy tuple before setup reads a request body.

    The Shell replaces Host with the private listener's authority and supplies
    its own validated public Host in Branespace-Shell-Host. Normalize that exact
    tuple for the existing Origin/Host-bound setup authority; never trust an
    arbitrary forwarded Host or relax the one-use grant exchange.
    """

    def __init__(self, app: ASGIApp, *, listener_host: str, shell_host: str) -> None:
        self.app = app
        self.listener_host = listener_host.encode("ascii")
        self.shell_host = shell_host.encode("ascii")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            headers = scope.get("headers", [])
            hosts = [value for name, value in headers if name.lower() == b"host"]
            shell_hosts = [
                value for name, value in headers if name.lower() == b"branespace-shell-host"
            ]
            if hosts != [self.listener_host] or shell_hosts != [self.shell_host]:
                await JSONResponse(
                    {"error_code": "setup_authority_required"},
                    status_code=401,
                    headers={"Cache-Control": "no-store"},
                )(scope, receive, send)
                return
            scope = dict(scope)
            scope["headers"] = [
                (name, self.shell_host if name.lower() == b"host" else value)
                for name, value in headers
            ]
        await self.app(scope, receive, send)


def create_storage_setup_app(
    *,
    owner: StorageSetupOwner,
    authority: StorageSetupAuthority,
    on_continue: Callable[[], None] | None = None,
) -> FastAPI:
    if resolve_home(owner.home) != authority.home or owner.generation_id != authority.generation_id:
        raise ValueError("Storage setup composition does not match its native authority.")

    @asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            authority.close()
            # Retain app ownership through native settlement. HTTP shutdown does
            # not turn a request cancellation into evidence of a native abort.
            await asyncio.to_thread(owner.close)

    app = FastAPI(
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        redirect_slashes=False,
    )
    app.add_middleware(_NoStore)
    services = StorageSetupServices(owner, authority, on_continue)

    async def fixed_services() -> StorageSetupServices:
        return services

    app.dependency_overrides[get_storage_setup_services] = fixed_services
    app.include_router(router)
    return app


def run_storage_setup_server(
    *,
    home: Path,
    listener: socket.socket,
    shell_origin: str,
    launch_sink: Callable[[str], None],
    is_alive: Callable[[], bool] = lambda: True,
) -> bool:
    """Retain native setup until shutdown; never close the supervisor's listener.

    A successful return means the explicit Continue reply completed, setup
    authority is retired, and every entered native operation has settled. The
    caller must independently admit ordinary Core against the selected storage.
    """
    import uvicorn

    authority = StorageSetupAuthority(home, shell_origin, urlsplit(shell_origin).netloc)

    class SetupServer(uvicorn.Server):
        def handle_exit(self, sig: int, frame: FrameType | None) -> None:
            # Fence requests before Uvicorn drains existing connections. An
            # upload completing during that drain must not dispatch new work.
            authority.close()
            super().handle_exit(sig, frame)

    owner = None
    serving_socket = None
    continued = False
    try:
        owner = StorageSetupOwner(home, generation_id=authority.generation_id)

        def request_continue() -> None:
            nonlocal continued
            continued = True
            server.should_exit = True

        app = create_storage_setup_app(
            owner=owner, authority=authority, on_continue=request_continue
        )
        address, port = listener.getsockname()[:2]
        app.add_middleware(
            _ShellProxyTransport,
            listener_host=f"{address}:{port}",
            shell_host=urlsplit(shell_origin).netloc,
        )
        server = SetupServer(
            uvicorn.Config(
                app,
                access_log=False,
                log_config=None,
                log_level="warning",
                proxy_headers=False,
                server_header=False,
                timeout_graceful_shutdown=5,
            )
        )
        # Activate the retained endpoint before duplication. On Windows, listening
        # only through the copy can leave the original unusable when that copy
        # closes, even though the original descriptor remains open.
        listener.listen(socket.SOMAXCONN)
        serving_socket = listener.dup()

        async def serve() -> None:
            task = asyncio.create_task(server.serve(sockets=[serving_socket]))
            try:
                deadline = asyncio.get_running_loop().time() + 15
                while not server.started:
                    if task.done():
                        await task
                        raise RuntimeError("Storage setup did not become ready.")
                    if not is_alive() or asyncio.get_running_loop().time() >= deadline:
                        raise RuntimeError("Storage setup launch is unavailable.")
                    await asyncio.sleep(0.02)
                if not is_alive():
                    raise RuntimeError("Storage setup launch is unavailable.")
                disclosure_failed = False
                try:
                    launch_sink(authority.launch_url())
                except Exception:
                    disclosure_failed = True
                if disclosure_failed:
                    # A sink exception may contain the grant URL. Raise after
                    # its handler so even the exception graph cannot retain it.
                    raise RuntimeError("Storage setup launch disclosure failed.")
                while not task.done():
                    if not is_alive():
                        authority.close()
                        server.should_exit = True
                    await asyncio.sleep(0.1)
                await task
            finally:
                authority.close()
                server.should_exit = True
                # Shutdown retains the lifespan's native owner; cancellation of
                # an HTTP task cannot release an entered vault/database writer.
                await task

        asyncio.run(serve())
        return continued
    finally:
        authority.close()
        if owner is not None:
            owner.close()
        if serving_socket is not None:
            serving_socket.close()

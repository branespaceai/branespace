"""A closed managed surface: existing personal routes are never mounted here."""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.responses import JSONResponse

from branespace.kernel.ports.governance.managed_access import (
    ManagedArtifactEndpoint,
    ManagedExecutionEndpoint,
    ManagedInputEndpoint,
)
from branespace.surfaces.http.features.governance.managed_access.artifact_routes import (
    router as artifact_router,
)
from branespace.surfaces.http.features.governance.managed_access.contracts import (
    ManagedConversationEndpoint,
)
from branespace.surfaces.http.features.governance.managed_access.execution_routes import (
    router as execution_router,
)
from branespace.surfaces.http.features.governance.managed_access.queue_routes import (
    router as queue_router,
)
from branespace.surfaces.http.features.governance.managed_access.routes import (
    NO_STORE,
    router,
)


def create_managed_asgi_app(
    *,
    endpoint: ManagedConversationEndpoint,
    public_origin: str,
    allow_insecure_loopback: bool = False,
    execution_endpoint: ManagedExecutionEndpoint | None = None,
    queue_endpoint: ManagedInputEndpoint | None = None,
    artifact_endpoint: ManagedArtifactEndpoint | None = None,
) -> FastAPI:
    parsed = urlsplit(public_origin)
    try:
        loopback = ipaddress.ip_address(parsed.hostname or "").is_loopback
    except ValueError:
        loopback = False
    if (
        not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
        or (
            parsed.scheme != "https"
            and not (parsed.scheme == "http" and allow_insecure_loopback and loopback)
        )
    ):
        raise ValueError("Managed HTTP requires an HTTPS origin or explicit loopback rehearsal.")
    authority = parsed.netloc
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)

    @app.middleware("http")
    async def transport_boundary(request: Request, call_next):
        # Proxy headers do not establish TLS. A TLS-terminating deployment must
        # configure its trusted ASGI transport separately, never trust callers.
        if request.url.scheme != parsed.scheme or request.headers.getlist("Host") != [authority]:
            return JSONResponse({"detail": "unavailable"}, status_code=400, headers=NO_STORE)
        try:
            response = await call_next(request)
        except Exception:
            # Upstream exceptions can contain credentials or private rows.
            # The transport boundary never returns or logs their messages.
            return JSONResponse({"detail": "unavailable"}, status_code=503, headers=NO_STORE)
        response.headers.update(NO_STORE)
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request: Request, _error: RequestValidationError):
        return JSONResponse({"detail": "invalid_request"}, status_code=422, headers=NO_STORE)

    app.state.managed_endpoint = endpoint
    app.include_router(router)
    if execution_endpoint is not None:
        app.state.managed_execution_endpoint = execution_endpoint
        app.include_router(execution_router)
    if queue_endpoint is not None:
        app.state.managed_input_endpoint = queue_endpoint
        app.include_router(queue_router)
    if artifact_endpoint is not None:
        app.state.managed_artifact_endpoint = artifact_endpoint
        app.include_router(artifact_router)
    return app

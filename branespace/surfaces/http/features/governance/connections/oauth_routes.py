"""Fixed, query-private OAuth callback authenticated by its saved state and issuer."""

import base64
import hashlib
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from starlette.responses import HTMLResponse, JSONResponse

from branespace.kernel.domain.substrate.connections import validate_connection_id
from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.application.update_admission import update_new_work
from branespace.surfaces.http.transport.request_validation import parse_bounded_json_body

from .oauth_contracts import OAuthEndpointPresenterUnavailable
from .oauth_schemas import (
    OAuthAuthorizationResponse,
    OAuthDecideSetupRequest,
    OAuthDisconnectRequest,
    OAuthInspectSetupRequest,
    OAuthOperationActionRequest,
    OAuthPrepareSetupRequest,
    OAuthSelectSetupRequest,
    OAuthSetupResponse,
)
from .routes import require_authority

router = APIRouter(prefix="/api/v1", include_in_schema=False)
_SCRIPT = 'history.replaceState(null,"","/api/v1/oauth/complete");'
_SCRIPT_HASH = base64.b64encode(hashlib.sha256(_SCRIPT.encode()).digest()).decode("ascii")
_PAGE = (
    '<!doctype html><html lang="en"><meta charset="utf-8">'
    '<meta name="referrer" content="no-referrer"><title>Return to Branespace</title>'
    f"<script>{_SCRIPT}</script><body><h1>Return to Branespace</h1>"
    "<p>You can close this tab and check the connection status in Branespace.</p></body></html>"
)
_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": (
        f"default-src 'none'; script-src 'sha256-{_SCRIPT_HASH}'; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
}


def _completion():
    return HTMLResponse(_PAGE, headers=_HEADERS)


@router.get("/oauth/callback")
@update_new_work
async def callback(
    request: Request, services: Annotated[HttpServices, Depends(get_http_services)]
) -> HTMLResponse:
    # Remove the private query from the shared request before calling application code.
    # Core's server composition also disables protocol access logging.
    query = request.scope.get("query_string", b"")
    request.scope["query_string"] = b""
    try:
        hosts = [value for name, value in request.scope["headers"] if name == b"host"]
        if (
            services.oauth_callback_endpoint is not None
            and request.scope.get("raw_path") == b"/api/v1/oauth/callback"
            and len(hosts) == 1
            and type(query) is bytes
            and 1 <= len(query) <= 65536
        ):
            await run_in_threadpool(
                services.oauth_callback_endpoint.consume_callback,
                query=query,
                scheme=request.scope["scheme"],
                authority=hosts[0],
            )
    except Exception:
        # Never expose provider errors, rejected queries, exception text or local state.
        pass
    finally:
        query = b""
    return _completion()


@router.get("/oauth/complete")
async def complete(request: Request) -> HTMLResponse:
    request.scope["query_string"] = b""
    return _completion()


@router.get("/connections/{connection_id}/oauth", response_model=OAuthAuthorizationResponse)
async def authorization_status(
    connection_id: str,
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    headers = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
    try:
        require_authority(services, authorization)
        try:
            validate_connection_id(connection_id)
        except ValueError:
            raise HTTPException(
                status_code=422, detail="OAuth connection identity is invalid."
            ) from None
        if request.query_params or request.headers.getlist("idempotency-key"):
            raise HTTPException(
                status_code=422, detail="OAuth status accepts no query or idempotency key."
            )
        if services.oauth_callback_endpoint is None:
            raise HTTPException(
                status_code=503, detail="OAuth authorization status is unavailable."
            )
        result = await run_in_threadpool(
            services.oauth_callback_endpoint.inspect_authorization,
            connection_id=connection_id,
        )
        response = OAuthAuthorizationResponse.model_validate(result)
        if response.connection_id != connection_id:
            raise ValueError("oauth_status_identity_changed")
        return JSONResponse(response.model_dump(mode="json"), headers=headers)
    except HTTPException as exc:
        exc.headers = {**(exc.headers or {}), **headers}
        raise
    except Exception:
        raise HTTPException(
            status_code=503, detail="OAuth authorization status is unavailable.", headers=headers
        ) from None


@router.post("/connections/{connection_id}/oauth/prepare", response_model=OAuthSetupResponse)
@router.post("/connections/{connection_id}/oauth/select", response_model=OAuthSetupResponse)
@router.post("/connections/{connection_id}/oauth/inspect", response_model=OAuthSetupResponse)
@router.post("/connections/{connection_id}/oauth/decide", response_model=OAuthSetupResponse)
async def authorization_setup(
    connection_id: str,
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    action = request.url.path.rsplit("/", 1)[-1]
    headers = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
    try:
        require_authority(services, authorization)
        schemas = {
            "prepare": OAuthPrepareSetupRequest,
            "inspect": OAuthInspectSetupRequest,
            "select": OAuthSelectSetupRequest,
            "decide": OAuthDecideSetupRequest,
        }
        try:
            validate_connection_id(connection_id)
            if (
                action not in schemas
                or request.query_params
                or request.headers.getlist("idempotency-key")
                or len(request.headers.getlist("origin")) != 1
            ):
                raise ValueError
            raw = await parse_bounded_json_body(
                request, maximum_bytes=32_768, reject_duplicate_keys=True, headers=headers
            )
            values = schemas[action].model_validate(raw).model_dump(mode="python")
        except ValueError:
            raise HTTPException(status_code=422, detail="OAuth setup request is invalid.") from None
        if services.oauth_callback_endpoint is None:
            raise HTTPException(status_code=503, detail="OAuth setup is unavailable.")
        result = await run_in_threadpool(
            services.oauth_callback_endpoint.authorization_setup,
            action=action,
            connection_id=connection_id,
            values=values,
            shell_origin=request.headers["origin"],
        )
        value = OAuthSetupResponse.model_validate(result)
        if value.connection_id != connection_id:
            raise ValueError
        return JSONResponse(value.model_dump(mode="json"), headers=headers)
    except OAuthEndpointPresenterUnavailable:
        # The Shell's existing 401 path renews page authority. Never turn
        # an expired presenter into an opaque, permanently retried 503.
        raise HTTPException(
            status_code=401, detail="OAuth review presenter is unavailable.", headers=headers
        ) from None
    except HTTPException as exc:
        exc.headers = {**(exc.headers or {}), **headers}
        raise
    except Exception:
        raise HTTPException(
            status_code=503,
            detail="OAuth setup is unavailable. Inspect sign-in status.",
            headers=headers,
        ) from None


@router.post(
    "/connections/{connection_id}/oauth/actions/disconnect",
    response_model=OAuthAuthorizationResponse,
)
@router.post(
    "/connections/{connection_id}/oauth/actions/cancel", response_model=OAuthAuthorizationResponse
)
@router.post(
    "/connections/{connection_id}/oauth/actions/reconcile",
    response_model=OAuthAuthorizationResponse,
)
async def authorization_action(
    connection_id: str,
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    action = request.url.path.rsplit("/", 1)[-1]
    headers = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
    try:
        require_authority(services, authorization)
        try:
            validate_connection_id(connection_id)
            if (
                action not in ("disconnect", "reconcile", "cancel")
                or request.query_params
                or request.headers.getlist("idempotency-key")
            ):
                raise ValueError
            raw = await parse_bounded_json_body(
                request, maximum_bytes=4096, reject_duplicate_keys=True, headers=headers
            )
            schema = (
                OAuthDisconnectRequest if action == "disconnect" else OAuthOperationActionRequest
            )
            values = schema.model_validate(raw).model_dump(mode="python")
        except ValueError:
            raise HTTPException(
                status_code=422, detail="OAuth action request is invalid."
            ) from None
        if services.oauth_callback_endpoint is None:
            raise HTTPException(status_code=503, detail="OAuth action is unavailable.")
        result = await run_in_threadpool(
            services.oauth_callback_endpoint.authorization_action,
            action=action,
            connection_id=connection_id,
            values=values,
        )
        value = OAuthAuthorizationResponse.model_validate(result)
        if value.connection_id != connection_id:
            raise ValueError
        return JSONResponse(value.model_dump(mode="json"), headers=headers)
    except HTTPException as exc:
        exc.headers = {**(exc.headers or {}), **headers}
        raise
    except Exception:
        raise HTTPException(
            status_code=503,
            detail="OAuth action could not be confirmed. Inspect sign-in status.",
            headers=headers,
        ) from None

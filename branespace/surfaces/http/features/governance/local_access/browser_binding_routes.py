"""Strict same-origin HTTP boundary for durable browser-profile authority."""

from __future__ import annotations

import json
from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, Header, Request
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request as StarletteRequest
from starlette.responses import JSONResponse

from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.substrate.json_values import JsonValueValidationError
from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.application.update_admission import update_continuation
from branespace.surfaces.http.features.governance.local_access.contracts import (
    BrowserBindingEndpoint,
    BrowserBindingHttpProjection,
)

NO_STORE_HEADERS = {"Cache-Control": "no-store"}
BROWSER_BINDING_MAX_BODY_BYTES = 16_384
_TRANSPORT_ERRORS = {
    "invalid_request": (400, "The browser-binding request is invalid."),
    "authority_required": (401, "Current command authority is required."),
    "origin_mismatch": (403, "The trusted Shell origin is required."),
    "route_not_found": (404, "The browser-binding route was not found."),
    "method_unsupported": (405, "The browser-binding method is unsupported."),
    "media_type_unsupported": (415, "Content-Type application/json is required."),
    "host_misdirected": (421, "The Shell proxy host is misdirected."),
    "coordinator_unavailable": (503, "Browser-binding authority is unavailable."),
}

router = APIRouter()


class BrowserBindingHttpError(Exception):
    """Exact v2 transport error, rendered without FastAPI's ``detail`` wrapper."""

    __slots__ = ("projection",)

    def __init__(self, code: str) -> None:
        status, message = _TRANSPORT_ERRORS[code]
        super().__init__(message)
        self.projection = BrowserBindingHttpProjection(
            status_code=status,
            payload={
                "schema": "shell.browser_binding.error.v2",
                "version": 2,
                "code": code,
                "message": message,
                "retryable": False,
            },
        )


async def browser_binding_http_error_response(
    _request: StarletteRequest,
    error: BrowserBindingHttpError,
) -> JSONResponse:
    return JSONResponse(
        status_code=error.projection.status_code,
        content=dict(error.projection.payload),
        headers=NO_STORE_HEADERS,
    )


@router.post("/api/v2/shell/browser-bindings/registration-challenges")
async def create_registration_challenge(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    origin: Annotated[list[str] | None, Header(alias="Origin")] = None,
    shell_host: Annotated[list[str] | None, Header(alias="Branespace-Shell-Host")] = None,
) -> JSONResponse:
    endpoint = _require_endpoint(services)
    _require_context(endpoint, origin=origin, shell_host=shell_host)
    _require_authority(services, authorization)
    return await _invoke(endpoint.create_registration_challenge, await _parse_body(request))


@router.post("/api/v2/shell/browser-bindings/registrations")
async def complete_registration(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    origin: Annotated[list[str] | None, Header(alias="Origin")] = None,
    shell_host: Annotated[list[str] | None, Header(alias="Branespace-Shell-Host")] = None,
) -> JSONResponse:
    endpoint = _require_endpoint(services)
    _require_context(endpoint, origin=origin, shell_host=shell_host)
    _require_authority(services, authorization)
    return await _invoke(endpoint.complete_registration, await _parse_body(request))


@router.post("/api/v2/shell/browser-bindings/{binding_id}/renewal-challenges")
@update_continuation
async def create_renewal_challenge(
    binding_id: str,
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    origin: Annotated[list[str] | None, Header(alias="Origin")] = None,
    shell_host: Annotated[list[str] | None, Header(alias="Branespace-Shell-Host")] = None,
) -> JSONResponse:
    endpoint = _require_endpoint(services)
    _require_context(endpoint, origin=origin, shell_host=shell_host)
    _forbid_authority(authorization)
    return await _invoke(
        endpoint.create_renewal_challenge,
        binding_id=binding_id,
        payload=await _parse_body(request),
    )


@router.post("/api/v2/shell/browser-bindings/{binding_id}/renewals")
@update_continuation
async def complete_renewal(
    binding_id: str,
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    origin: Annotated[list[str] | None, Header(alias="Origin")] = None,
    shell_host: Annotated[list[str] | None, Header(alias="Branespace-Shell-Host")] = None,
) -> JSONResponse:
    endpoint = _require_endpoint(services)
    _require_context(endpoint, origin=origin, shell_host=shell_host)
    _forbid_authority(authorization)
    return await _invoke(
        endpoint.complete_renewal,
        binding_id=binding_id,
        payload=await _parse_body(request),
    )


@router.post("/api/v2/shell/browser-bindings/{binding_id}/pairing-challenges")
async def create_pairing_challenge(
    binding_id: str,
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    origin: Annotated[list[str] | None, Header(alias="Origin")] = None,
    shell_host: Annotated[list[str] | None, Header(alias="Branespace-Shell-Host")] = None,
) -> JSONResponse:
    endpoint = _require_endpoint(services)
    _require_context(endpoint, origin=origin, shell_host=shell_host)
    _require_authority(services, authorization)
    return await _invoke(
        endpoint.create_pairing_challenge,
        binding_id=binding_id,
        payload=await _parse_body(request),
    )


@router.post("/api/v2/shell/browser-bindings/{binding_id}/pairings")
async def complete_pairing(
    binding_id: str,
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    origin: Annotated[list[str] | None, Header(alias="Origin")] = None,
    shell_host: Annotated[list[str] | None, Header(alias="Branespace-Shell-Host")] = None,
) -> JSONResponse:
    endpoint = _require_endpoint(services)
    _require_context(endpoint, origin=origin, shell_host=shell_host)
    _require_authority(services, authorization)
    return await _invoke(
        endpoint.complete_pairing,
        binding_id=binding_id,
        payload=await _parse_body(request),
    )


@router.post("/api/v2/shell/browser-bindings/{binding_id}/management-challenges")
async def create_management_challenge(
    binding_id: str,
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    origin: Annotated[list[str] | None, Header(alias="Origin")] = None,
    shell_host: Annotated[list[str] | None, Header(alias="Branespace-Shell-Host")] = None,
) -> JSONResponse:
    endpoint = _require_endpoint(services)
    _require_context(endpoint, origin=origin, shell_host=shell_host)
    _require_authority(services, authorization)
    return await _invoke(
        endpoint.create_management_challenge,
        binding_id=binding_id,
        payload=await _parse_body(request),
    )


@router.post("/api/v2/shell/browser-bindings/{binding_id}/inventory")
async def complete_inventory(
    binding_id: str,
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    origin: Annotated[list[str] | None, Header(alias="Origin")] = None,
    shell_host: Annotated[list[str] | None, Header(alias="Branespace-Shell-Host")] = None,
) -> JSONResponse:
    endpoint = _require_endpoint(services)
    _require_context(endpoint, origin=origin, shell_host=shell_host)
    _require_authority(services, authorization)
    return await _invoke(
        endpoint.complete_inventory,
        binding_id=binding_id,
        payload=await _parse_body(request),
    )


@router.post("/api/v2/shell/browser-bindings/{binding_id}/revocations")
async def complete_revocation(
    binding_id: str,
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    origin: Annotated[list[str] | None, Header(alias="Origin")] = None,
    shell_host: Annotated[list[str] | None, Header(alias="Branespace-Shell-Host")] = None,
) -> JSONResponse:
    endpoint = _require_endpoint(services)
    _require_context(endpoint, origin=origin, shell_host=shell_host)
    _require_authority(services, authorization)
    return await _invoke(
        endpoint.complete_revocation,
        binding_id=binding_id,
        payload=await _parse_body(request),
    )


@router.api_route(
    "/api/v2/shell/browser-bindings",
    methods=("CONNECT", "DELETE", "GET", "HEAD", "OPTIONS", "PATCH", "PUT", "TRACE"),
)
@router.api_route(
    "/api/v2/shell/browser-bindings/{unmatched_path:path}",
    methods=("CONNECT", "DELETE", "GET", "HEAD", "OPTIONS", "PATCH", "PUT", "TRACE"),
)
async def reject_browser_binding_method(unmatched_path: str = "") -> JSONResponse:
    del unmatched_path
    _raise_error("method_unsupported")


@router.post("/api/v2/shell/browser-bindings/{unmatched_path:path}")
async def reject_unknown_browser_binding_route(unmatched_path: str) -> JSONResponse:
    del unmatched_path
    _raise_error("route_not_found")


def _require_endpoint(services: HttpServices) -> BrowserBindingEndpoint:
    endpoint = services.browser_binding_endpoint
    if endpoint is None:
        _raise_error("coordinator_unavailable")
    return endpoint


def _require_context(
    endpoint: BrowserBindingEndpoint,
    *,
    origin: list[str] | None,
    shell_host: list[str] | None,
) -> None:
    if type(origin) is not list or len(origin) != 1 or type(origin[0]) is not str:
        _raise_error("origin_mismatch")
    if type(shell_host) is not list or len(shell_host) != 1 or type(shell_host[0]) is not str:
        _raise_error("host_misdirected")
    try:
        origin_accepted = endpoint.accepts_origin(origin=origin[0])
        host_accepted = endpoint.accepts_shell_host(shell_host=shell_host[0])
    except Exception:
        _raise_error("coordinator_unavailable")
    if type(origin_accepted) is not bool or type(host_accepted) is not bool:
        _raise_error("coordinator_unavailable")
    if not origin_accepted:
        _raise_error("origin_mismatch")
    if not host_accepted:
        _raise_error("host_misdirected")


def _require_authority(
    services: HttpServices,
    authorization: list[str] | None,
) -> None:
    verifier = services.local_http_command_authority_verifier
    if verifier is None or type(authorization) is not list or len(authorization) != 1:
        _raise_error("authority_required")
    try:
        decision = verifier.verify(authorization_header=authorization[0])
    except Exception:
        _raise_error("coordinator_unavailable")
    if type(decision) is not LocalHttpCommandAuthorityDecision:
        _raise_error("coordinator_unavailable")
    if not decision.allowed:
        _raise_error("authority_required")


def _forbid_authority(authorization: list[str] | None) -> None:
    if authorization is not None:
        _raise_error("invalid_request")


async def _parse_body(request: Request) -> dict[str, object]:
    content_types = request.headers.getlist("content-type")
    if content_types != ["application/json"]:
        _raise_error("media_type_unsupported")
    body = bytearray()
    try:
        async for chunk in request.stream():
            if type(chunk) is not bytes or len(body) + len(chunk) > BROWSER_BINDING_MAX_BODY_BYTES:
                _raise_error("invalid_request")
            body.extend(chunk)
        if not body:
            _raise_error("invalid_request")
        try:
            decoded = bytes(body).decode("utf-8", errors="strict")
            value = json.loads(
                decoded,
                object_pairs_hook=_object_without_duplicate_keys,
                parse_float=_reject_number,
                parse_constant=_reject_number,
            )
        except UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError:
            _raise_error("invalid_request")
        if type(value) is not dict or any(type(key) is not str for key in value):
            _raise_error("invalid_request")
        return value
    finally:
        for index in range(len(body)):
            body[index] = 0
        body.clear()


async def _invoke(operation, *args, **kwargs) -> JSONResponse:
    try:
        # Coordinators perform SQLite I/O and take authority locks. Neither may
        # hold the HTTP event loop while other sessions need service.
        projection = await run_in_threadpool(operation, *args, **kwargs)
    except Exception:
        _raise_error("coordinator_unavailable")
    if type(projection) is not BrowserBindingHttpProjection:
        _raise_error("coordinator_unavailable")
    return JSONResponse(
        status_code=projection.status_code,
        content=dict(projection.payload),
        headers=NO_STORE_HEADERS,
    )


def _object_without_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise JsonValueValidationError("duplicate JSON key")
        result[key] = value
    return result


def _reject_number(_value: str) -> NoReturn:
    raise ValueError("non-integer JSON number")


def _raise_error(code: str) -> NoReturn:
    raise BrowserBindingHttpError(code)


__all__ = (
    "BrowserBindingHttpError",
    "browser_binding_http_error_response",
    "router",
)

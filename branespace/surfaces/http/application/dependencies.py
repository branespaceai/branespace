from __future__ import annotations

from fastapi import Request

from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.transport.no_store import raise_http_error


def get_http_services(request: Request) -> HttpServices:
    services = getattr(request.app.state, "services", None)
    if not isinstance(services, HttpServices):
        raise RuntimeError("HTTP services were not configured.")
    return services


def require_authority(services: HttpServices, authorization: list[str] | None) -> str:
    verifier = services.local_http_command_authority_verifier
    if verifier is None:
        raise_http_error(503, "Local HTTP command authority verifier was not configured.")
    if type(authorization) is not list or len(authorization) != 1:
        raise_http_error(401, "Exactly one Authorization header is required.")
    authorization_header = authorization[0]
    if type(authorization_header) is not str:
        raise_http_error(401, "Exactly one Authorization header is required.")
    try:
        authority = verifier.verify(authorization_header=authorization_header)
        if type(authority) is not LocalHttpCommandAuthorityDecision:
            raise TypeError
    except Exception:
        raise_http_error(503, "Local HTTP command authority verifier is unavailable.")
    if not authority.allowed:
        raise_http_error(401, authority.reason)
    if authority.authority_scope is None:
        raise_http_error(503, "Local HTTP command authority scope was not configured.")
    return authority.authority_scope

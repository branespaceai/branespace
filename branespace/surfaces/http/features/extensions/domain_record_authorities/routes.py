from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header
from fastapi.responses import JSONResponse

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.extensions.plugin_management.routes import (
    no_store_json,
    raise_http_error,
    require_authority,
    require_plugin_id,
)

from .contracts import (
    DomainRecordAuthorityEndpointConflict,
    DomainRecordAuthorityEndpointNotFound,
    DomainRecordAuthorityEndpointOutcomeUnknown,
    DomainRecordAuthorityEndpointRejected,
    DomainRecordAuthorityEndpointUnavailable,
)
from .schemas import (
    DomainRecordAuthorityExternalSelectionRequest,
    DomainRecordAuthorityListResponse,
    DomainRecordAuthorityLocalSelectionRequest,
    DomainRecordAuthorityResponse,
)

domain_record_authority_router = APIRouter(
    prefix="/api/v1/domain-record-authorities",
    tags=["domain-record-authorities"],
)


@domain_record_authority_router.get("", response_model=DomainRecordAuthorityListResponse)
def list_domain_record_authorities(
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    projection = _call(services, lambda endpoint: endpoint.list_authorities())
    return no_store_json(DomainRecordAuthorityListResponse.from_projection(projection))


@domain_record_authority_router.get(
    "/{plugin_id}",
    response_model=DomainRecordAuthorityResponse,
)
def inspect_domain_record_authority(
    plugin_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    normalized = require_plugin_id(plugin_id)
    projection = _call(services, lambda endpoint: endpoint.inspect(plugin_id=normalized))
    return no_store_json(DomainRecordAuthorityResponse.from_projection(projection))


@domain_record_authority_router.post(
    "/{plugin_id}/select-external",
    response_model=DomainRecordAuthorityResponse,
)
def select_external_domain_record_authority(
    plugin_id: str,
    command: DomainRecordAuthorityExternalSelectionRequest,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    normalized = require_plugin_id(plugin_id)
    projection = _call(
        services,
        lambda endpoint: endpoint.select_external(
            plugin_id=normalized,
            expected_settings_revision=command.expected_settings_revision,
            mode_id=command.mode_id,
            authorize_exact_scope=command.authorize_exact_scope,
        ),
    )
    return no_store_json(DomainRecordAuthorityResponse.from_projection(projection))


@domain_record_authority_router.post(
    "/{plugin_id}/select-local",
    response_model=DomainRecordAuthorityResponse,
)
def select_local_domain_record_authority(
    plugin_id: str,
    command: DomainRecordAuthorityLocalSelectionRequest,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    normalized = require_plugin_id(plugin_id)
    projection = _call(
        services,
        lambda endpoint: endpoint.select_local(
            plugin_id=normalized,
            expected_settings_revision=command.expected_settings_revision,
        ),
    )
    return no_store_json(DomainRecordAuthorityResponse.from_projection(projection))


def _call(services: HttpServices, operation):
    endpoint = services.domain_record_authority_endpoint
    if endpoint is None:
        raise_http_error(503, "Domain-record authority is temporarily unavailable.")
    try:
        return operation(endpoint)
    except DomainRecordAuthorityEndpointNotFound:
        raise_http_error(404, "Domain-record authority was not found.")
    except DomainRecordAuthorityEndpointRejected:
        raise_http_error(422, "Domain-record authority selection was rejected.")
    except DomainRecordAuthorityEndpointConflict:
        raise_http_error(409, "Domain-record authority selection revision conflicted.")
    except DomainRecordAuthorityEndpointOutcomeUnknown:
        raise_http_error(
            503,
            "Domain-record authority selection outcome is unconfirmed. Inspect before retrying.",
        )
    except DomainRecordAuthorityEndpointUnavailable:
        raise_http_error(503, "Domain-record authority is temporarily unavailable.")


__all__ = ("domain_record_authority_router",)

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.governance.permissions.schemas import (
    PermissionDecisionResponse,
    PermissionGrantAuditListResponse,
    PermissionGrantListResponse,
    PermissionPromptabilityResponse,
    PermissionRecoveryResponse,
)

router = APIRouter(prefix="/api/v1", tags=["permissions"])


@router.get("/permission-grants", response_model=PermissionGrantListResponse)
def get_permission_grants(
    services: Annotated[HttpServices, Depends(get_http_services)],
    caller_plugin_id: Annotated[str | None, Query(min_length=1)] = None,
    capability_name: Annotated[str | None, Query(min_length=1)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> PermissionGrantListResponse:
    reader = services.permission_grant_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Permission grant service was not configured.",
        )
    return PermissionGrantListResponse.from_projection(
        reader.list_permission_grants(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            limit=limit,
        )
    )


@router.get("/permission-grants/audit", response_model=PermissionGrantAuditListResponse)
def get_permission_grant_audit(
    services: Annotated[HttpServices, Depends(get_http_services)],
    after_sequence: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    caller_plugin_id: Annotated[str | None, Query(min_length=1)] = None,
    capability_name: Annotated[str | None, Query(min_length=1)] = None,
) -> PermissionGrantAuditListResponse:
    reader = services.permission_grant_audit_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Permission grant audit service was not configured.",
        )
    try:
        projection = reader.list_audit_entries(
            after_sequence=after_sequence,
            limit=limit,
            caller_plugin_id=require_optional_unpadded_query_string(
                "caller_plugin_id",
                caller_plugin_id,
            ),
            capability_name=require_optional_unpadded_query_string(
                "capability_name",
                capability_name,
            ),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return PermissionGrantAuditListResponse.from_projection(projection)


@router.get(
    "/permission-decisions/inspect",
    response_model=PermissionDecisionResponse,
)
def get_permission_decision(
    services: Annotated[HttpServices, Depends(get_http_services)],
    caller_plugin_id: Annotated[str, Query(min_length=1)],
    capability_name: Annotated[str, Query(min_length=1)],
) -> PermissionDecisionResponse:
    reader = services.permission_decision_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Permission decision service was not configured.",
        )
    return PermissionDecisionResponse.from_projection(
        reader.inspect_decision(
            caller_plugin_id=require_unpadded_query_string(
                "caller_plugin_id",
                caller_plugin_id,
            ),
            capability_name=require_unpadded_query_string(
                "capability_name",
                capability_name,
            ),
        )
    )


@router.get(
    "/permission-promptability/system-gate",
    response_model=PermissionPromptabilityResponse,
)
def get_permission_promptability_system_gate(
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> PermissionPromptabilityResponse:
    verifier = services.local_http_command_authority_verifier
    reader = services.permission_promptability_reader
    if verifier is None:
        raise HTTPException(
            status_code=503,
            detail="Permission promptability service was not configured.",
        )

    authority = verifier.verify(authorization_header=authorization)
    if not authority.allowed:
        raise HTTPException(status_code=401, detail=authority.reason)
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Permission promptability service was not configured.",
        )

    return PermissionPromptabilityResponse.from_projection(reader.inspect_system_gate())


@router.post(
    "/permission-recovery/system-gate",
    response_model=PermissionRecoveryResponse,
)
def post_permission_recovery_system_gate(
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> PermissionRecoveryResponse:
    verifier = services.local_http_command_authority_verifier
    command = services.permission_recovery_command
    if verifier is None:
        raise HTTPException(
            status_code=503,
            detail="Permission recovery service was not configured.",
        )

    authority = verifier.verify(authorization_header=authorization)
    if not authority.allowed:
        raise HTTPException(status_code=401, detail=authority.reason)
    if command is None:
        raise HTTPException(
            status_code=503,
            detail="Permission recovery service was not configured.",
        )

    return PermissionRecoveryResponse.from_projection(command.recover_system_gate())


def require_unpadded_query_string(field_name: str, value: str) -> str:
    if not value or value != value.strip():
        raise HTTPException(
            status_code=422,
            detail=f"{field_name} must not be empty or padded.",
        )
    return value


def require_optional_unpadded_query_string(
    field_name: str,
    value: str | None,
) -> str | None:
    if value is None:
        return None
    return require_unpadded_query_string(field_name, value)

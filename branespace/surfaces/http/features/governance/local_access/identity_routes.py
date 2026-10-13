"""Inspect the composed personal identity; caller IDs never select a principal."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from starlette.responses import JSONResponse

from branespace.kernel.domain.governance.identity import LocalIdentityUnavailable
from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.governance.local_access.presenter_routes import (
    require_authority,
)

router = APIRouter(tags=["local-identity"])
_NO_STORE = {"Cache-Control": "no-store"}


@router.get("/api/v1/identity/local")
def get_local_identity(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    if request.query_params:
        raise HTTPException(422, "Local identity accepts no selectors.", headers=_NO_STORE)
    reader = services.local_identity_reader
    try:
        identity = None if reader is None else reader.read()
    except LocalIdentityUnavailable:
        raise HTTPException(503, "Local identity is unavailable.", headers=_NO_STORE) from None
    if identity is None:
        raise HTTPException(503, "Local identity is not initialized.", headers=_NO_STORE)
    return JSONResponse(
        {"principal_id": identity.principal_id, "private_space_id": identity.private_space_id},
        headers=_NO_STORE,
    )

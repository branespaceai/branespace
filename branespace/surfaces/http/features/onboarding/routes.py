from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.onboarding.contracts import (
    OnboardingReader,
    OnboardingReaderUnavailable,
)
from branespace.surfaces.http.features.onboarding.schemas import OnboardingResponse

router = APIRouter(prefix="/api/v1/onboarding", tags=["onboarding"])


@router.get("", response_model=OnboardingResponse)
async def get_onboarding(
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    _require_authority(services, authorization)
    reader = _require_reader(services)
    try:
        result = await run_in_threadpool(reader.inspect)
    except OnboardingReaderUnavailable:
        raise HTTPException(
            status_code=503,
            detail="Onboarding status is temporarily unavailable.",
        ) from None
    response = OnboardingResponse.from_result(result)
    return JSONResponse(
        content=response.model_dump(mode="json"),
        headers={"Cache-Control": "no-store"},
    )


def _require_reader(services: HttpServices) -> OnboardingReader:
    reader = services.onboarding_reader
    if reader is None:
        raise HTTPException(status_code=503, detail="Onboarding service was not configured.")
    return reader


def _require_authority(services: HttpServices, headers: list[str] | None) -> None:
    verifier = services.local_http_command_authority_verifier
    if verifier is None:
        raise HTTPException(status_code=503, detail="Command authority was not configured.")
    if headers is None or len(headers) != 1:
        raise HTTPException(status_code=401, detail="Exactly one Authorization header is required.")
    decision = verifier.verify(authorization_header=headers[0])
    if not decision.allowed:
        raise HTTPException(status_code=401, detail=decision.reason)

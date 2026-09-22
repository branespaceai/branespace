from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.models.contracts import TokenUsageProjection

from .routes import NO_STORE_HEADERS, raise_http_error, require_authority

router = APIRouter(prefix="/api/v1/model-token-usage", tags=["model-token-usage"])


@router.get("")
async def get_model_token_usage(
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    days: Annotated[list[str] | None, Query()] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    if days is not None and (len(days) != 1 or days[0] not in {"7", "30", "90"}):
        raise_http_error(422, "days must be exactly one of 7, 30 or 90.")
    period = 30 if days is None else int(days[0])
    reader = services.model_token_usage_reader
    if reader is None:
        raise_http_error(503, "Token usage is unavailable.")
    try:
        projection = await run_in_threadpool(reader.read_usage, days=period)
        if type(projection) is not TokenUsageProjection or projection.days != period:
            raise ValueError
        return JSONResponse(content=asdict(projection), headers=NO_STORE_HEADERS)
    except Exception:
        raise_http_error(503, "Token usage is unavailable.")

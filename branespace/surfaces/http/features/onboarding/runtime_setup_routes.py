"""Trusted local HTTP projection of explicit runtime setup operations."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.transport.request_validation import parse_bounded_json_body

router = APIRouter(prefix="/runtime-setup")
_OPERATION = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"


class PlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    inference_model: str = Field(min_length=3, max_length=129)
    embedding_model: str = Field(min_length=3, max_length=129)


class OperationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    operation_id: str = Field(pattern=_OPERATION)


class ApprovalRequest(OperationRequest):
    plan_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    approve: bool
    acknowledge_interrupted: bool = False


def reader(services, authorization):
    from .routes import _require_authority, _require_reader

    _require_authority(services, authorization)
    return _require_reader(services)


async def body(request, schema):
    if request.query_params:
        raise HTTPException(status_code=422, detail="Runtime setup request is invalid.")
    try:
        value = await parse_bounded_json_body(
            request, maximum_bytes=2048, reject_duplicate_keys=True
        )
        return schema.model_validate(value).model_dump()
    except ValidationError:
        raise HTTPException(status_code=422, detail="Runtime setup request is invalid.") from None


async def project(operation, **values):
    try:
        value = await run_in_threadpool(operation, **values)
    except Exception:
        raise HTTPException(
            status_code=409,
            detail="Runtime setup could not continue. Refresh its status before trying again.",
            headers={"Cache-Control": "no-store"},
        ) from None
    return JSONResponse(content=value, headers={"Cache-Control": "no-store"})


@router.get("")
async def status(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
):
    service = reader(services, authorization)
    if request.query_params:
        raise HTTPException(status_code=422, detail="Runtime setup query is invalid.")
    return await project(service.runtime_setup_status)


@router.post("/review")
async def review(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
):
    service = reader(services, authorization)
    return await project(service.runtime_setup_plan, **await body(request, PlanRequest))


@router.post("/approve")
async def approve(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
):
    service = reader(services, authorization)
    return await project(service.runtime_setup_approve, **await body(request, ApprovalRequest))


@router.post("/cancel")
async def cancel(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
):
    service = reader(services, authorization)
    return await project(service.runtime_setup_cancel, **await body(request, OperationRequest))

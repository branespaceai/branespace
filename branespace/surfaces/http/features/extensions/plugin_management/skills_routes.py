from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.extensions.plugin_management.routes import (
    NO_STORE_HEADERS,
    _run_lifecycle_command_to_settlement,
    require_authority,
)
from branespace.surfaces.http.features.extensions.plugin_management.skills_contracts import (
    SkillManagementRejected,
)
from branespace.surfaces.http.transport.request_validation import parse_bounded_json_body

skills_router = APIRouter(prefix="/api/v1/skills", tags=["skills"])


class SkillPackageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    files: dict[str, str] = Field(min_length=1, max_length=256)
    plugin_id: str | None = Field(default=None, max_length=256)
    expected_manifest_digest: str | None = Field(default=None, max_length=71)


def _endpoint(services, authorization):
    require_authority(services, authorization)
    if services.skill_management_endpoint is None:
        raise HTTPException(503, "Skill management is unavailable.", headers=NO_STORE_HEADERS)
    return services.skill_management_endpoint


@skills_router.get("")
async def list_skills(
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
):
    endpoint = _endpoint(services, authorization)
    try:
        return JSONResponse(await run_in_threadpool(endpoint.list_skills), headers=NO_STORE_HEADERS)
    except SkillManagementRejected as exc:
        raise HTTPException(422, str(exc), headers=NO_STORE_HEADERS) from None


@skills_router.get("/{skill_id}/package")
async def read_skill_package(
    skill_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
):
    endpoint = _endpoint(services, authorization)
    try:
        return JSONResponse(
            await run_in_threadpool(endpoint.read_package, skill_id), headers=NO_STORE_HEADERS
        )
    except SkillManagementRejected as exc:
        raise HTTPException(422, str(exc), headers=NO_STORE_HEADERS) from None


@skills_router.post("")
async def save_skill_package(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
):
    endpoint = _endpoint(services, authorization)
    body = await parse_bounded_json_body(
        request, maximum_bytes=12 * 1024 * 1024, headers=NO_STORE_HEADERS
    )
    try:
        value = SkillPackageRequest.model_validate(body)
    except ValidationError:
        raise HTTPException(
            422, "Invalid skill package request.", headers=NO_STORE_HEADERS
        ) from None
    try:
        result, cancellation = await _run_lifecycle_command_to_settlement(
            endpoint.save_package, value.model_dump()
        )
        if cancellation is not None:
            raise cancellation
        return JSONResponse(result, headers=NO_STORE_HEADERS)
    except SkillManagementRejected as exc:
        raise HTTPException(422, str(exc), headers=NO_STORE_HEADERS) from None

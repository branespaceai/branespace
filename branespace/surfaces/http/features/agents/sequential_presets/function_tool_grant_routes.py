"""Authenticated opaque selectors for current Profile grant review and commands."""

from __future__ import annotations

import re
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse
from pydantic import TypeAdapter, ValidationError

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.agents.agent_run_composition_presets.routes import (
    no_store_model,
    raise_http_error,
    require_authority,
    require_preset_id,
)
from branespace.surfaces.http.transport.trusted_shell_headers import (
    require_exact_presenter_session_id,
    require_shell_origin,
)

from .function_tool_grant_schemas import (
    FunctionToolAccessStatusResponse,
    FunctionToolAuthorizeAllRequest,
    FunctionToolGrantMutationResponse,
    FunctionToolGrantReviewQuery,
    FunctionToolGrantReviewResponse,
    FunctionToolGrantRevokeRequest,
)
from .function_tool_routes import _call, _endpoint, _no_body, _parse
from .function_tool_schemas import OpaqueId

router = APIRouter(
    prefix="/api/v1/agent-run-sequential-function-tool-composition-presets", tags=["agent-runs"]
)


@router.get("/{preset_id}/access-status", response_model=FunctionToolAccessStatusResponse)
async def get_access_status(
    request: Request,
    preset_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    origin: Annotated[list[str] | None, Header(alias="Origin")] = None,
    presenter: Annotated[list[str] | None, Header(alias="Branespace-Presenter-Session-Id")] = None,
) -> JSONResponse:
    surface = _surface(services, authorization, origin, presenter, mutation=False)
    query = await _grant_query(request)
    projection = await _call(
        _endpoint(services).inspect_access_status,
        **surface,
        preset_id=require_preset_id(preset_id),
        **query.model_dump(),
    )
    try:
        result = FunctionToolAccessStatusResponse.model_validate(projection)
    except ValidationError:
        raise_http_error(503, "Profile access could not be checked.")
    return no_store_model(result)


@router.get("/{preset_id}/grant-requirements", response_model=FunctionToolGrantReviewResponse)
async def get_grant_requirements(
    request: Request,
    preset_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    origin: Annotated[list[str] | None, Header(alias="Origin")] = None,
    presenter: Annotated[list[str] | None, Header(alias="Branespace-Presenter-Session-Id")] = None,
) -> JSONResponse:
    surface = _surface(services, authorization, origin, presenter, mutation=False)
    query = await _grant_query(request)
    projection = await _call(
        _endpoint(services).inspect_grant_requirements,
        **surface,
        preset_id=require_preset_id(preset_id),
        **query.model_dump(),
    )
    return _review_response(projection)


async def _grant_query(request: Request) -> FunctionToolGrantReviewQuery:
    await _no_body(request)
    pairs = list(request.query_params.multi_items())
    if len(pairs) != len(dict(pairs)):
        raise_http_error(422, "Duplicate grant review query parameter.")
    values = dict(pairs)
    for key in ("computer_allowance", "delegation_lifetime_seconds"):
        value = values.get(key, "")
        if re.fullmatch(r"[1-9][0-9]{0,15}", value) is None:
            raise_http_error(422, "Grant review computer limits are invalid.")
        values[key] = int(value)
    try:
        return FunctionToolGrantReviewQuery.model_validate(values)
    except ValidationError:
        raise_http_error(422, "Grant review query is invalid.")


@router.post(
    "/{preset_id}/grant-requirements/authorize-all",
    response_model=FunctionToolGrantMutationResponse,
)
async def post_authorize_grant_requirements(
    request: Request,
    preset_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    origin: Annotated[list[str] | None, Header(alias="Origin")] = None,
    presenter: Annotated[list[str] | None, Header(alias="Branespace-Presenter-Session-Id")] = None,
) -> JSONResponse:
    surface = _surface(services, authorization, origin, presenter, mutation=True)
    body = await _parse(request, FunctionToolAuthorizeAllRequest)
    projection = await _call(
        _endpoint(services).authorize_grant_requirements,
        **surface,
        preset_id=require_preset_id(preset_id),
        **body.model_dump(),
    )
    return _mutation_response(projection)


@router.post(
    "/{preset_id}/grant-requirements/{requirement_id}/revoke",
    response_model=FunctionToolGrantMutationResponse,
)
async def post_revoke_grant_requirement(
    request: Request,
    preset_id: str,
    requirement_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    origin: Annotated[list[str] | None, Header(alias="Origin")] = None,
    presenter: Annotated[list[str] | None, Header(alias="Branespace-Presenter-Session-Id")] = None,
) -> JSONResponse:
    surface = _surface(services, authorization, origin, presenter, mutation=True)
    body = await _parse(request, FunctionToolGrantRevokeRequest)
    try:
        exact_requirement = TypeAdapter(OpaqueId).validate_python(requirement_id, strict=True)
    except ValidationError:
        raise_http_error(422, "Grant requirement identity is invalid.")
    projection = await _call(
        _endpoint(services).revoke_grant_requirement,
        **surface,
        preset_id=require_preset_id(preset_id),
        requirement_id=exact_requirement,
        **body.model_dump(),
    )
    return _mutation_response(projection)


def _surface(services, authorization, origin, presenter, *, mutation):
    authority = require_authority(services, authorization)
    shell_origin = require_shell_origin(origin, required=mutation)
    session = require_exact_presenter_session_id(presenter)
    if session is None:
        raise_http_error(422, "A current Shell presenter is required for grant review.")
    return dict(authority_scope=authority, shell_origin=shell_origin, presenter_session_id=session)


def _review_response(projection):
    try:
        result = FunctionToolGrantReviewResponse.from_projection(projection)
    except ValidationError, TypeError, ValueError:
        raise_http_error(503, "Function tool grant review is unavailable.")
    return no_store_model(result)


def _mutation_response(projection):
    try:
        result = FunctionToolGrantMutationResponse.from_projection(projection)
    except ValidationError, TypeError, ValueError:
        raise_http_error(
            503, "Function tool grant outcome is unknown; inspect before another command."
        )
    return no_store_model(result)

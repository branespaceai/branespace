"""Trusted local commands for exact routing configuration and disclosure consent."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect
from starlette.responses import JSONResponse

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.agents.agent_runs.sequential.routes import (
    NO_STORE_HEADERS,
    raise_http_error,
    require_authority,
)
from branespace.surfaces.http.transport.request_validation import parse_bounded_json_body
from branespace.surfaces.http.transport.trusted_shell_headers import (
    require_exact_presenter_session_id,
    require_shell_origin,
)

from .contracts import (
    RoutingProfileNotFound,
    RoutingProfileOutcomeUnknown,
    RoutingProfileRejected,
    RoutingProfileUnavailable,
)
from .schemas import (
    Authorization,
    AuthorizeProfile,
    Choices,
    CreateProfile,
    DeleteProfile,
    DestinationToolAvailability,
    Profile,
    ProfileAvailability,
    ProfileMutation,
    ProfilePage,
    ProfileReview,
    ReplaceProfile,
)

router = APIRouter(prefix="/api/v1/routing-profiles", tags=["routing-profiles"])


async def _call(callback, **values):
    try:
        return await run_in_threadpool(callback, **values)
    except RoutingProfileNotFound:
        raise_http_error(404, "Routing Profile was not found.")
    except RoutingProfileRejected as exc:
        if exc.code is not None:
            raise HTTPException(
                status_code=409, detail={"code": exc.code}, headers=NO_STORE_HEADERS
            ) from None
        raise_http_error(409, "Routing Profile or review changed; inspect current configuration.")
    except RoutingProfileOutcomeUnknown:
        raise_http_error(
            503, "Routing Profile command outcome is unconfirmed; inspect before retrying."
        )
    except RoutingProfileUnavailable:
        raise_http_error(503, "Routing Profile is unavailable.")


async def _surface(request, services):
    endpoint = services.routing_profiles_endpoint
    if endpoint is None:
        raise_http_error(503, "Routing Profiles are unavailable.")
    surface = dict(
        authority_scope=require_authority(
            services, request.headers.getlist("Authorization") or None
        ),
        shell_origin=require_shell_origin(
            request.headers.getlist("Origin") or None, required=request.method != "GET"
        ),
        presenter_session_id=require_exact_presenter_session_id(
            request.headers.getlist("Branespace-Presenter-Session-Id") or None
        ),
    )
    await _call(endpoint.require_surface, mutation=request.method != "GET", **surface)
    return endpoint, surface


def _response(value, schema, status=200):
    try:
        body = schema.model_validate(value).model_dump(mode="json")
    except Exception:
        raise_http_error(503, "Routing Profile response could not be validated.")
    return JSONResponse(body, status_code=status, headers=NO_STORE_HEADERS)


async def _body(request, schema):
    if request.query_params:
        raise_http_error(422, "Routing command does not accept query parameters.")
    try:
        return schema.model_validate(
            await parse_bounded_json_body(request, maximum_bytes=262144, reject_duplicate_keys=True)
        ).model_dump()
    except Exception:
        raise_http_error(422, "Routing Profile request is invalid.")


async def _query(request, allowed):
    try:
        async for chunk in request.stream():
            if chunk:
                raise_http_error(422, "Routing Profile query is invalid.")
    except ClientDisconnect:
        raise_http_error(400, "Request disconnected before validation completed.")
    pairs = list(request.query_params.multi_items())
    if len(pairs) != len(dict(pairs)) or set(dict(pairs)) - allowed:
        raise_http_error(422, "Routing Profile query is invalid.")
    return dict(pairs)


@router.get("")
async def list_profiles(
    request: Request, services: Annotated[HttpServices, Depends(get_http_services)]
):
    endpoint, surface = await _surface(request, services)
    query = await _query(request, {"limit", "after_profile_id"})
    try:
        limit = int(query.get("limit", "50"))
        if not 1 <= limit <= 100:
            raise ValueError
    except ValueError:
        raise_http_error(422, "Routing Profile page size is invalid.")
    return _response(
        await _call(
            endpoint.list_profiles,
            **surface,
            limit=limit,
            after_profile_id=query.get("after_profile_id"),
        ),
        ProfilePage,
    )


@router.get("/choices")
async def choices(request: Request, services: Annotated[HttpServices, Depends(get_http_services)]):
    endpoint, surface = await _surface(request, services)
    await _query(request, set())
    return _response(await _call(endpoint.choices, **surface), Choices)


@router.post("")
async def create(request: Request, services: Annotated[HttpServices, Depends(get_http_services)]):
    endpoint, surface = await _surface(request, services)
    values = await _body(request, CreateProfile)
    return _response(
        await _call(endpoint.mutate, **surface, operation="create", **values), ProfileMutation, 201
    )


@router.get("/{profile_id}")
async def get(
    profile_id: str, request: Request, services: Annotated[HttpServices, Depends(get_http_services)]
):
    endpoint, surface = await _surface(request, services)
    await _query(request, set())
    return _response(await _call(endpoint.get, **surface, profile_id=profile_id), Profile)


@router.put("/{profile_id}")
async def replace(
    profile_id: str, request: Request, services: Annotated[HttpServices, Depends(get_http_services)]
):
    endpoint, surface = await _surface(request, services)
    values = await _body(request, ReplaceProfile)
    return _response(
        await _call(
            endpoint.mutate, **surface, operation="replace", profile_id=profile_id, **values
        ),
        ProfileMutation,
    )


@router.delete("/{profile_id}")
async def delete(
    profile_id: str, request: Request, services: Annotated[HttpServices, Depends(get_http_services)]
):
    endpoint, surface = await _surface(request, services)
    values = await _body(request, DeleteProfile)
    return _response(
        await _call(
            endpoint.mutate, **surface, operation="delete", profile_id=profile_id, **values
        ),
        ProfileMutation,
    )


async def _exact_revision(request):
    query = await _query(request, {"expected_revision"})
    if set(query) != {"expected_revision"}:
        raise_http_error(422, "Exact routing Profile revision is required.")
    return query["expected_revision"]


@router.get("/{profile_id}/availability")
async def availability(
    profile_id: str, request: Request, services: Annotated[HttpServices, Depends(get_http_services)]
):
    endpoint, surface = await _surface(request, services)
    revision = await _exact_revision(request)
    result = await _call(
        endpoint.availability, **surface, profile_id=profile_id, expected_revision=revision
    )
    schema = (
        DestinationToolAvailability
        if result.get("state") == "destination_tools_changed"
        else ProfileAvailability
    )
    return _response(result, schema)


@router.get("/{profile_id}/review")
async def review(
    profile_id: str, request: Request, services: Annotated[HttpServices, Depends(get_http_services)]
):
    endpoint, surface = await _surface(request, services)
    revision = await _exact_revision(request)
    return _response(
        await _call(endpoint.review, **surface, profile_id=profile_id, expected_revision=revision),
        ProfileReview,
    )


@router.post("/{profile_id}/authorize")
async def authorize(
    profile_id: str, request: Request, services: Annotated[HttpServices, Depends(get_http_services)]
):
    endpoint, surface = await _surface(request, services)
    values = await _body(request, AuthorizeProfile)
    return _response(
        await _call(endpoint.authorize, **surface, profile_id=profile_id, **values), Authorization
    )

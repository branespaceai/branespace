"""No-store setup inspection and bounded, explicit existing-owner consent."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from starlette.concurrency import run_in_threadpool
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
    UpdateSetupPermissionConflict,
    UpdateSetupPermissionUnavailable,
    UpdateSetupUnavailable,
)
from .schemas import (
    PermissionAuthorization,
    PermissionAuthorizeRequest,
    PermissionReview,
    PermissionReviewRequest,
    Snapshot,
)

router = APIRouter(prefix="/api/v1/update-setup", tags=["update-setup"])


@router.get("")
async def inspect_setup(
    request: Request, services: Annotated[HttpServices, Depends(get_http_services)]
):
    endpoint = services.update_setup_endpoint
    if endpoint is None:
        raise_http_error(503, "Update setup inspection is unavailable.")
    surface = dict(
        authority_scope=require_authority(
            services, request.headers.getlist("Authorization") or None
        ),
        shell_origin=require_shell_origin(
            request.headers.getlist("Origin") or None, required=False
        ),
        presenter_session_id=require_exact_presenter_session_id(
            request.headers.getlist("Branespace-Presenter-Session-Id") or None
        ),
    )
    pairs = list(request.query_params.multi_items())
    allowed = {
        "updated_plugin_id",
        "affected_profile_id",
        "computer_allowance",
        "delegation_lifetime_seconds",
        "focus_session_id",
        "focus_turn_id",
    }
    if await request.body() or set(request.query_params) - allowed:
        raise_http_error(422, "Update setup query is invalid.")
    for key in allowed - {"updated_plugin_id", "affected_profile_id"}:
        if len(request.query_params.getlist(key)) > 1:
            raise_http_error(422, "Update setup query is invalid.")
    ids = request.query_params.getlist("updated_plugin_id")
    if len(ids) != len(set(ids)) or any(
        not value or len(value) > 255 or value.strip() != value for value in ids
    ):
        raise_http_error(422, "Update setup plugin selection is invalid.")
    values = dict(pairs)
    try:
        profiles = PermissionReviewRequest(
            updated_plugin_ids=ids,
            affected_profile_ids=request.query_params.getlist("affected_profile_id"),
        ).affected_profile_ids
        allowance = (
            None if "computer_allowance" not in values else int(values["computer_allowance"])
        )
        lifetime = (
            None
            if "delegation_lifetime_seconds" not in values
            else int(values["delegation_lifetime_seconds"])
        )
        if (allowance is None) != (lifetime is None) or (
            allowance is not None and (allowance < 0 or lifetime < 1)
        ):
            raise ValueError
        if "focus_turn_id" in values and "focus_session_id" not in values:
            raise ValueError
        result = await run_in_threadpool(
            endpoint.inspect,
            **surface,
            updated_plugin_ids=tuple(ids),
            **({"affected_profile_ids": tuple(profiles)} if profiles else {}),
            computer_allowance=allowance,
            delegation_lifetime_seconds=lifetime,
            focus_session_id=values.get("focus_session_id"),
            focus_turn_id=values.get("focus_turn_id"),
        )
    except ValueError:
        raise_http_error(422, "Update setup query is invalid.")
    except UpdateSetupUnavailable:
        raise_http_error(
            503, "Update setup inspection is unavailable; existing configuration was not changed."
        )
    try:
        result = Snapshot.model_validate(result).model_dump(mode="json")
    except ValueError:
        raise_http_error(503, "Update setup response could not be validated.")
    return JSONResponse(result, headers=NO_STORE_HEADERS)


async def _permission_request(request, services, schema, response_schema, method):
    endpoint = services.update_setup_endpoint
    if endpoint is None:
        raise_http_error(503, "Permission review is unavailable.")
    surface = dict(
        authority_scope=require_authority(
            services, request.headers.getlist("Authorization") or None
        ),
        shell_origin=require_shell_origin(request.headers.getlist("Origin") or None, required=True),
        presenter_session_id=require_exact_presenter_session_id(
            request.headers.getlist("Branespace-Presenter-Session-Id") or None
        ),
    )
    if request.query_params:
        raise_http_error(422, "Permission review request is invalid.")
    try:
        payload = schema.model_validate(
            await parse_bounded_json_body(
                request,
                maximum_bytes=262144,
                reject_duplicate_keys=True,
                headers=NO_STORE_HEADERS,
            )
        )
    except ValueError:
        raise_http_error(422, "Permission review request is invalid.")
    routing_updates = (
        response_schema is PermissionReview
        and request.headers.get("accept") == "application/json; profile=routing-updates"
    )
    try:
        result = await run_in_threadpool(
            getattr(endpoint, method),
            **surface,
            **payload.model_dump(),
            **({"include_routing_updates": True} if routing_updates else {}),
        )
    except UpdateSetupPermissionConflict:
        raise_http_error(
            409,
            "Permissions changed or this review expired. Start a new review; no command was retried.",
        )
    except UpdateSetupPermissionUnavailable:
        raise_http_error(
            503,
            "Permission result could not be confirmed. Inspect current permissions before continuing; "
            "no command was retried.",
        )
    exclude = {}
    if response_schema is PermissionReview:
        if not routing_updates:
            exclude["entries"] = {"__all__": {"routing_destinations"}}
        if request.headers.get("prefer") != "include-setup-readiness":
            exclude["setup_complete"] = True
    try:
        result = response_schema.model_validate(result).model_dump(mode="json", exclude=exclude)
    except ValueError:
        raise_http_error(
            503,
            "Permission response could not be validated. Inspect current permissions before continuing.",
        )
    return JSONResponse(result, headers=NO_STORE_HEADERS)


@router.post("/permissions/review")
async def review_permissions(
    request: Request, services: Annotated[HttpServices, Depends(get_http_services)]
):
    return await _permission_request(
        request, services, PermissionReviewRequest, PermissionReview, "review_permissions"
    )


@router.post("/permissions/authorize")
async def authorize_permissions(
    request: Request, services: Annotated[HttpServices, Depends(get_http_services)]
):
    return await _permission_request(
        request,
        services,
        PermissionAuthorizeRequest,
        PermissionAuthorization,
        "authorize_permissions",
    )

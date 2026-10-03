"""No-store query of existing setup owners; never accepts commands."""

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
from branespace.surfaces.http.transport.trusted_shell_headers import (
    require_exact_presenter_session_id,
    require_shell_origin,
)

from .contracts import UpdateSetupUnavailable
from .schemas import Snapshot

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
        "computer_allowance",
        "delegation_lifetime_seconds",
        "focus_session_id",
        "focus_turn_id",
    }
    if await request.body() or set(request.query_params) - allowed:
        raise_http_error(422, "Update setup query is invalid.")
    for key in allowed - {"updated_plugin_id"}:
        if len(request.query_params.getlist(key)) > 1:
            raise_http_error(422, "Update setup query is invalid.")
    ids = request.query_params.getlist("updated_plugin_id")
    if len(ids) != len(set(ids)) or any(
        not value or len(value) > 255 or value.strip() != value for value in ids
    ):
        raise_http_error(422, "Update setup plugin selection is invalid.")
    values = dict(pairs)
    try:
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

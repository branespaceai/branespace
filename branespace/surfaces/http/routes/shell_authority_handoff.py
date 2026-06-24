from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.contracts.services import HttpServices
from branespace.surfaces.http.contracts.shell_authority_handoff import (
    ShellAuthorityHandoffProjection,
)
from branespace.surfaces.http.schemas.shell_authority_handoff import (
    ShellAuthorityHandoffRequest,
    ShellAuthorityHandoffResponse,
)

router = APIRouter(prefix="/api/v1", tags=["shell-authority"])


@router.post(
    "/shell/authority-handoff",
    response_model=ShellAuthorityHandoffResponse,
)
async def post_shell_authority_handoff(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
) -> JSONResponse:
    command = services.shell_authority_handoff_command
    if command is None:
        raise HTTPException(
            status_code=503,
            detail="Shell authority handoff service was not configured.",
        )

    body = await parse_json_body(request)
    handoff_request = validate_handoff_request(body)
    projection = command.redeem(handoff_code=handoff_request.handoff_code)
    if projection.result_state != "redeemed":
        raise HTTPException(
            status_code=status_code_for_projection(projection),
            detail=detail_for_projection(projection),
        )

    response = ShellAuthorityHandoffResponse.from_projection(projection)
    return JSONResponse(status_code=200, content=response.model_dump(mode="json"))


async def parse_json_body(request: Request) -> object:
    try:
        return await request.json()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Malformed JSON request body.") from exc


def validate_handoff_request(body: object) -> ShellAuthorityHandoffRequest:
    try:
        request = ShellAuthorityHandoffRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=400,
            detail=sanitized_validation_errors(exc),
        ) from exc
    if (
        not request.handoff_code
        or request.handoff_code != request.handoff_code.strip()
        or any(character.isspace() for character in request.handoff_code)
    ):
        raise HTTPException(
            status_code=400,
            detail="handoff_code must not be empty, padded, or contain whitespace.",
        )
    return request


def sanitized_validation_errors(exc: ValidationError) -> list[dict[str, object]]:
    return [
        {
            "type": str(error.get("type", "value_error")),
            "loc": sanitized_error_location(error),
            "msg": str(error.get("msg", "Invalid request body.")),
        }
        for error in exc.errors()
    ]


def sanitized_error_location(error: dict[str, object]) -> tuple[object, ...]:
    if error.get("type") == "extra_forbidden":
        return ("body", "extra")
    return tuple(error.get("loc", ()))


def status_code_for_projection(projection: ShellAuthorityHandoffProjection) -> int:
    if projection.result_state in {"expired", "consumed"}:
        return 410
    return 401


def detail_for_projection(projection: ShellAuthorityHandoffProjection) -> str:
    if projection.result_state == "expired":
        return "Shell authority handoff expired."
    if projection.result_state == "consumed":
        return "Shell authority handoff was already consumed."
    return "Shell authority handoff was rejected."

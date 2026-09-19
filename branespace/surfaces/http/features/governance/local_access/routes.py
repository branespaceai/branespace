from __future__ import annotations

import json
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.governance.local_access.contracts import (
    ShellAuthorityHandoffProjection,
)
from branespace.surfaces.http.features.governance.local_access.schemas import (
    ShellAuthorityHandoffRequest,
    ShellAuthorityHandoffResponse,
)

router = APIRouter(prefix="/api/v1", tags=["shell-authority"])

NO_STORE_HEADERS = {"Cache-Control": "no-store"}
SHELL_AUTHORITY_HANDOFF_MAX_BODY_BYTES = 4_096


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
            headers=dict(NO_STORE_HEADERS),
        )

    body = await parse_json_body(request)
    handoff_request = validate_handoff_request(body)
    projection = command.redeem(handoff_code=handoff_request.handoff_code)
    if projection.result_state != "redeemed":
        raise HTTPException(
            status_code=status_code_for_projection(projection),
            detail=detail_for_projection(projection),
            headers=dict(NO_STORE_HEADERS),
        )

    response = ShellAuthorityHandoffResponse.from_projection(projection)
    return JSONResponse(
        status_code=200,
        content=response.model_dump(mode="json"),
        headers=dict(NO_STORE_HEADERS),
    )


async def parse_json_body(request: Request) -> object:
    body = bytearray()
    try:
        try:
            async for chunk in request.stream():
                if type(chunk) is not bytes:
                    raise ValueError("request body chunk is invalid")
                if len(body) + len(chunk) > SHELL_AUTHORITY_HANDOFF_MAX_BODY_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail="Shell authority handoff body is too large.",
                        headers=dict(NO_STORE_HEADERS),
                    )
                body.extend(chunk)
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(
                status_code=400,
                detail="Malformed JSON request body.",
                headers=dict(NO_STORE_HEADERS),
            ) from None
        if not body:
            raise HTTPException(
                status_code=400,
                detail="Malformed JSON request body.",
                headers=dict(NO_STORE_HEADERS),
            )
        return json.loads(bytes(body))
    except HTTPException:
        raise
    except UnicodeDecodeError, json.JSONDecodeError, RecursionError:
        raise HTTPException(
            status_code=400,
            detail="Malformed JSON request body.",
            headers=dict(NO_STORE_HEADERS),
        ) from None
    except Exception:
        raise HTTPException(
            status_code=400,
            detail="Malformed JSON request body.",
            headers=dict(NO_STORE_HEADERS),
        ) from None


def validate_handoff_request(body: object) -> ShellAuthorityHandoffRequest:
    try:
        request = ShellAuthorityHandoffRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=400,
            detail=sanitized_validation_errors(exc),
            headers=dict(NO_STORE_HEADERS),
        ) from exc
    if (
        not request.handoff_code
        or request.handoff_code != request.handoff_code.strip()
        or any(character.isspace() for character in request.handoff_code)
    ):
        raise HTTPException(
            status_code=400,
            detail="handoff_code must not be empty, padded, or contain whitespace.",
            headers=dict(NO_STORE_HEADERS),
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

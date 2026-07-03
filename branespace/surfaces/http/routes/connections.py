from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from branespace.kernel.domain.command_idempotency import MAX_IDEMPOTENCY_KEY_LENGTH
from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.contracts.connections import (
    ConnectionCommand,
    ConnectionCommandProjection,
    ConnectionCommandRejected,
    ConnectionDefaultCommandProjection,
)
from branespace.surfaces.http.contracts.services import HttpServices
from branespace.surfaces.http.schemas.connections import (
    ConnectionCommandResponse,
    ConnectionCreateRequest,
    ConnectionDefaultCommandResponse,
    ConnectionDefaultSetRequest,
    ConnectionUpdateRequest,
)

router = APIRouter(prefix="/api/v1", tags=["connections"])


@router.post(
    "/connections",
    response_model=ConnectionCommandResponse,
)
async def post_connection(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    validated_idempotency_key = require_idempotency_key(
        "Idempotency-Key",
        idempotency_key,
    )
    body = await parse_json_body(request)
    connection_request = validate_create_request(body)
    command = require_connection_command(services)

    try:
        projection = command.create(
            authority_scope=authority_scope,
            idempotency_key=validated_idempotency_key,
            connection_type_id=require_unpadded_request_string(
                "connection_type_id",
                connection_request.connection_type_id,
            ),
            display_name=require_unpadded_request_string(
                "display_name",
                connection_request.display_name,
            ),
            settings=connection_request.settings,
            secret_refs=connection_request.secret_refs,
        )
    except ConnectionCommandRejected as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return connection_command_response(projection, create=True)


@router.put(
    "/connections/{connection_id}",
    response_model=ConnectionCommandResponse,
)
async def put_connection(
    request: Request,
    connection_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    validated_idempotency_key = require_idempotency_key(
        "Idempotency-Key",
        idempotency_key,
    )
    validated_connection_id = require_unpadded_path_string("connection_id", connection_id)
    body = await parse_json_body(request)
    connection_request = validate_update_request(body)
    command = require_connection_command(services)

    try:
        projection = command.update(
            authority_scope=authority_scope,
            idempotency_key=validated_idempotency_key,
            connection_id=validated_connection_id,
            display_name=require_unpadded_request_string(
                "display_name",
                connection_request.display_name,
            ),
            settings=connection_request.settings,
            secret_refs=connection_request.secret_refs,
        )
    except ConnectionCommandRejected as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return connection_command_response(projection, create=False)


@router.post(
    "/connections/{connection_id}/disable",
    response_model=ConnectionCommandResponse,
)
def post_connection_disable(
    connection_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    validated_idempotency_key = require_idempotency_key(
        "Idempotency-Key",
        idempotency_key,
    )
    validated_connection_id = require_unpadded_path_string("connection_id", connection_id)
    command = require_connection_command(services)

    try:
        projection = command.disable(
            authority_scope=authority_scope,
            idempotency_key=validated_idempotency_key,
            connection_id=validated_connection_id,
        )
    except ConnectionCommandRejected as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return connection_command_response(projection, create=False)


@router.delete(
    "/connections/{connection_id}",
    response_model=ConnectionCommandResponse,
)
def delete_connection(
    connection_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    validated_idempotency_key = require_idempotency_key(
        "Idempotency-Key",
        idempotency_key,
    )
    validated_connection_id = require_unpadded_path_string("connection_id", connection_id)
    command = require_connection_command(services)

    try:
        projection = command.delete(
            authority_scope=authority_scope,
            idempotency_key=validated_idempotency_key,
            connection_id=validated_connection_id,
        )
    except ConnectionCommandRejected as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return connection_command_response(projection, create=False)


@router.put(
    "/connection-defaults/global",
    response_model=ConnectionDefaultCommandResponse,
)
async def put_global_connection_default(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    validated_idempotency_key = require_idempotency_key(
        "Idempotency-Key",
        idempotency_key,
    )
    body = await parse_json_body(request)
    default_request = validate_default_set_request(body)
    command = require_connection_command(services)

    try:
        projection = command.set_global_default(
            authority_scope=authority_scope,
            idempotency_key=validated_idempotency_key,
            connection_type_id=require_unpadded_request_string(
                "connection_type_id",
                default_request.connection_type_id,
            ),
            connection_id=require_unpadded_request_string(
                "connection_id",
                default_request.connection_id,
            ),
        )
    except ConnectionCommandRejected as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return connection_default_command_response(projection)


def require_connection_command(services: HttpServices) -> ConnectionCommand:
    command = services.connection_command
    if command is None:
        raise HTTPException(
            status_code=503,
            detail="Connection command service was not configured.",
        )
    return command


def require_authority(
    services: HttpServices,
    authorization: str | None,
) -> str:
    verifier = services.local_http_command_authority_verifier
    if verifier is None:
        raise HTTPException(
            status_code=503,
            detail="Local HTTP command authority verifier was not configured.",
        )
    authority = verifier.verify(authorization_header=authorization)
    if not authority.allowed:
        raise HTTPException(status_code=401, detail=authority.reason)
    if authority.authority_scope is None:
        raise HTTPException(
            status_code=503,
            detail="Local HTTP command authority scope was not configured.",
        )
    return authority.authority_scope


def require_unpadded_header(field_name: str, value: str | None) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise HTTPException(
            status_code=422,
            detail=f"{field_name} must not be missing, empty, or padded.",
        )
    return value


def require_idempotency_key(field_name: str, value: str | None) -> str:
    normalized = require_unpadded_header(field_name, value)
    if len(normalized) > MAX_IDEMPOTENCY_KEY_LENGTH:
        raise HTTPException(
            status_code=422,
            detail=f"{field_name} is too long.",
        )
    return normalized


def require_unpadded_path_string(field_name: str, value: str) -> str:
    if not value or value != value.strip():
        raise HTTPException(
            status_code=422,
            detail=f"{field_name} must not be empty or padded.",
        )
    return value


def require_unpadded_request_string(field_name: str, value: str) -> str:
    if not value or value != value.strip():
        raise HTTPException(
            status_code=422,
            detail=f"{field_name} must not be empty or padded.",
        )
    return value


async def parse_json_body(request: Request) -> object:
    try:
        return await request.json()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Malformed JSON request body.") from exc


def validate_create_request(body: object) -> ConnectionCreateRequest:
    try:
        return ConnectionCreateRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(exc),
        ) from exc


def validate_update_request(body: object) -> ConnectionUpdateRequest:
    try:
        return ConnectionUpdateRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(exc),
        ) from exc


def validate_default_set_request(body: object) -> ConnectionDefaultSetRequest:
    try:
        return ConnectionDefaultSetRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(exc),
        ) from exc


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


def connection_command_response(
    projection: ConnectionCommandProjection,
    *,
    create: bool,
) -> JSONResponse:
    response = ConnectionCommandResponse.from_projection(projection)
    return JSONResponse(
        status_code=status_code_for_projection(projection, create=create),
        content=response.model_dump(mode="json"),
    )


def connection_default_command_response(
    projection: ConnectionDefaultCommandProjection,
) -> JSONResponse:
    response = ConnectionDefaultCommandResponse.from_projection(projection)
    return JSONResponse(
        status_code=status_code_for_projection(projection, create=False),
        content=response.model_dump(mode="json"),
    )


def status_code_for_projection(
    projection: ConnectionCommandProjection | ConnectionDefaultCommandProjection,
    *,
    create: bool,
) -> int:
    if projection.result_state == "idempotency_conflict":
        return 409
    if projection.result_state == "duplicate_in_progress":
        return 202
    if projection.result_state == "duplicate_completed":
        return 200
    if create and projection.result_state == "completed":
        return 201
    return 200

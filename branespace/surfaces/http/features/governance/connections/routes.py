from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.governance.connections.contracts import (
    ConnectionCommand,
    ConnectionCommandProjection,
    ConnectionCommandRejected,
    ConnectionDefaultCommandProjection,
    ConnectionReader,
    ConnectionReaderUnavailable,
)
from branespace.surfaces.http.features.governance.connections.schemas import (
    ConnectionCommandResponse,
    ConnectionCreateRequest,
    ConnectionDefaultCommandResponse,
    ConnectionDefaultSetRequest,
    ConnectionListResponse,
    ConnectionUpdateRequest,
)
from branespace.surfaces.http.transport.idempotency import require_idempotency_key
from branespace.surfaces.http.transport.request_validation import parse_bounded_json_body

router = APIRouter(prefix="/api/v1", tags=["connections"])
MAX_CONNECTION_REQUEST_BYTES = 65_536
NO_STORE_HEADERS = {"Cache-Control": "no-store"}


@router.get(
    "/connections",
    response_model=ConnectionListResponse,
)
async def get_connections(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    if request.query_params:
        raise HTTPException(
            status_code=422,
            detail="Connection listing does not accept query parameters.",
        )
    if request.headers.getlist("idempotency-key"):
        raise HTTPException(
            status_code=422,
            detail="Idempotency-Key is not accepted for connection listing.",
        )
    reader = require_connection_reader(services)
    try:
        projection = await run_in_threadpool(reader.list_connections)
    except ConnectionReaderUnavailable:
        raise HTTPException(
            status_code=503,
            detail="Connection records are temporarily unavailable.",
        ) from None
    response = ConnectionListResponse.from_projection(projection)
    return JSONResponse(
        content=response.model_dump(mode="json"),
        headers=NO_STORE_HEADERS,
    )


@router.post(
    "/connections",
    response_model=ConnectionCommandResponse,
)
async def post_connection(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    idempotency_key: Annotated[list[str] | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    validated_idempotency_key = require_exact_idempotency_key(services, idempotency_key)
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
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    idempotency_key: Annotated[list[str] | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    validated_idempotency_key = require_exact_idempotency_key(services, idempotency_key)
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
            **(
                {"definition_review": connection_request.definition_review.model_dump()}
                if connection_request.definition_review is not None
                else {}
            ),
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
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    idempotency_key: Annotated[list[str] | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    validated_idempotency_key = require_exact_idempotency_key(services, idempotency_key)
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
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    idempotency_key: Annotated[list[str] | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    validated_idempotency_key = require_exact_idempotency_key(services, idempotency_key)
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
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    idempotency_key: Annotated[list[str] | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    validated_idempotency_key = require_exact_idempotency_key(services, idempotency_key)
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


def require_connection_reader(services: HttpServices) -> ConnectionReader:
    reader = services.connection_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Connection reader was not configured.",
        )
    return reader


def require_authority(
    services: HttpServices,
    authorization: list[str] | None,
) -> str:
    verifier = services.local_http_command_authority_verifier
    if verifier is None:
        raise HTTPException(
            status_code=503,
            detail="Local HTTP command authority verifier was not configured.",
        )
    if authorization is None or len(authorization) != 1:
        raise HTTPException(status_code=401, detail="Exactly one Authorization header is required.")
    authority = verifier.verify(authorization_header=authorization[0])
    if not authority.allowed:
        raise HTTPException(status_code=401, detail=authority.reason)
    if authority.authority_scope is None:
        raise HTTPException(
            status_code=503,
            detail="Local HTTP command authority scope was not configured.",
        )
    return authority.authority_scope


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
    return await parse_bounded_json_body(
        request,
        maximum_bytes=MAX_CONNECTION_REQUEST_BYTES,
    )


def require_exact_idempotency_key(
    services: HttpServices,
    values: list[str] | None,
) -> str:
    if values is None or len(values) != 1:
        raise HTTPException(
            status_code=422, detail="Exactly one Idempotency-Key header is required."
        )
    key = require_idempotency_key("Idempotency-Key", values[0])
    verifier = services.local_http_command_authority_verifier
    if verifier is not None and verifier.idempotency_key_collides_with_authority(
        idempotency_key=key
    ):
        raise HTTPException(
            status_code=422, detail="Idempotency-Key must be unrelated to command authority."
        )
    return key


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

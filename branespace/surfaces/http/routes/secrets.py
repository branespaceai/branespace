from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from branespace.kernel.domain.command_idempotency import MAX_IDEMPOTENCY_KEY_LENGTH
from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.contracts.secrets import (
    ConnectionOnboardingCommandProjection,
    SecretCommand,
    SecretCommandProjection,
    SecretCommandRejected,
)
from branespace.surfaces.http.contracts.services import HttpServices
from branespace.surfaces.http.schemas.secrets import (
    ConnectionOnboardingCommandResponse,
    ConnectionOnboardRequest,
    SecretCommandResponse,
    SecretDeleteRequest,
    SecretStoreRequest,
    SecretUpdateRequest,
)

router = APIRouter(prefix="/api/v1", tags=["secrets"])


@router.post(
    "/secrets/store",
    response_model=SecretCommandResponse,
)
async def post_secret_store(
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
    command = require_secret_command(services)
    body = await parse_json_body(request)
    secret_request = validate_store_request(body)

    try:
        projection = command.store(
            authority_scope=authority_scope,
            idempotency_key=validated_idempotency_key,
            secret_ref=require_unpadded_request_string(
                "secret reference",
                secret_request.secret_ref,
            ),
            secret_value=secret_request.secret_value,
        )
    except SecretCommandRejected as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return secret_command_response(projection)


@router.post(
    "/secrets/update",
    response_model=SecretCommandResponse,
)
async def post_secret_update(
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
    command = require_secret_command(services)
    body = await parse_json_body(request)
    secret_request = validate_update_request(body)

    try:
        projection = command.update(
            authority_scope=authority_scope,
            idempotency_key=validated_idempotency_key,
            secret_ref=require_unpadded_request_string(
                "secret reference",
                secret_request.secret_ref,
            ),
            secret_value=secret_request.secret_value,
        )
    except SecretCommandRejected as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return secret_command_response(projection)


@router.post(
    "/secrets/delete",
    response_model=SecretCommandResponse,
)
async def post_secret_delete(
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
    command = require_secret_command(services)
    body = await parse_json_body(request)
    secret_request = validate_delete_request(body)

    try:
        projection = command.delete(
            authority_scope=authority_scope,
            idempotency_key=validated_idempotency_key,
            secret_ref=require_unpadded_request_string(
                "secret reference",
                secret_request.secret_ref,
            ),
        )
    except SecretCommandRejected as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return secret_command_response(projection)


@router.post(
    "/connections/onboard",
    response_model=ConnectionOnboardingCommandResponse,
)
async def post_connection_onboard(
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
    command = require_secret_command(services)
    body = await parse_json_body(request)
    onboard_request = validate_onboard_request(body)

    try:
        projection = command.onboard_connection(
            authority_scope=authority_scope,
            idempotency_key=validated_idempotency_key,
            connection_type_id=require_unpadded_request_string(
                "connection_type_id",
                onboard_request.connection_type_id,
            ),
            display_name=require_unpadded_request_string(
                "display_name",
                onboard_request.display_name,
            ),
            settings=onboard_request.settings,
            secret_values=onboard_request.secret_values,
            explicit_secret_refs=onboard_request.explicit_secret_refs,
            set_default=onboard_request.set_default,
        )
    except SecretCommandRejected as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return connection_onboarding_command_response(projection)


def require_secret_command(services: HttpServices) -> SecretCommand:
    command = services.secret_command
    if command is None:
        raise HTTPException(
            status_code=503,
            detail="Secret command service was not configured.",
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


def validate_store_request(body: object) -> SecretStoreRequest:
    try:
        return SecretStoreRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(exc),
        ) from exc


def validate_update_request(body: object) -> SecretUpdateRequest:
    try:
        return SecretUpdateRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(exc),
        ) from exc


def validate_delete_request(body: object) -> SecretDeleteRequest:
    try:
        return SecretDeleteRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(exc),
        ) from exc


def validate_onboard_request(body: object) -> ConnectionOnboardRequest:
    try:
        return ConnectionOnboardRequest.model_validate(body)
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
            "msg": sanitized_error_message(error),
        }
        for error in exc.errors()
    ]


def sanitized_error_location(error: dict[str, object]) -> tuple[object, ...]:
    if error.get("type") == "extra_forbidden":
        return ("body", "extra")
    location = tuple(error.get("loc", ()))
    if any("secret" in str(part).lower() for part in location):
        return ("body", "secret_input")
    return location


def sanitized_error_message(error: dict[str, object]) -> str:
    location = tuple(error.get("loc", ()))
    if any("secret" in str(part).lower() for part in location):
        return "Invalid request body."
    return str(error.get("msg", "Invalid request body."))


def secret_command_response(
    projection: SecretCommandProjection,
) -> JSONResponse:
    response = SecretCommandResponse.from_projection(projection)
    return JSONResponse(
        status_code=status_code_for_projection(projection),
        content=response.model_dump(mode="json"),
    )


def connection_onboarding_command_response(
    projection: ConnectionOnboardingCommandProjection,
) -> JSONResponse:
    response = ConnectionOnboardingCommandResponse.from_projection(projection)
    return JSONResponse(
        status_code=status_code_for_projection(projection, create=True),
        content=response.model_dump(mode="json"),
    )


def status_code_for_projection(
    projection: SecretCommandProjection | ConnectionOnboardingCommandProjection,
    *,
    create: bool = False,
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

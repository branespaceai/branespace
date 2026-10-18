from __future__ import annotations

from typing import Annotated, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.application.update_admission import update_continuation
from branespace.surfaces.http.features.memory.contracts import (
    MemoryRevectorizationCancelProjection,
    MemoryRevectorizationEndpoint,
    MemoryRevectorizationStartProjection,
    MemoryRevectorizationStatusProjection,
)
from branespace.surfaces.http.features.memory.schemas import (
    MemoryRevectorizationCancelResponse,
    MemoryRevectorizationStartRequest,
    MemoryRevectorizationStartResponse,
    MemoryRevectorizationStatusResponse,
)
from branespace.surfaces.http.transport.idempotency import require_idempotency_key
from branespace.surfaces.http.transport.request_validation import (
    parse_json_body,
    require_unpadded_request_string,
    sanitized_validation_errors,
)

router = APIRouter(prefix="/api/v1/memory-revectorizations", tags=["memory-revectorizations"])

NO_STORE_HEADERS = {"Cache-Control": "no-store"}

_START_RESULT_REASONS = {
    "ready": "Memory collection rebuild is ready for approval.",
    "compatible": "This Memory collection already uses compatible embeddings.",
    "consent_required": "Approve this collection and exact embedding target before rebuilding.",
    "queued": "Memory revectorization Job queued.",
    "completed": "Memory revectorization target is already active.",
    "no_generation": "Memory revectorization has no active generation.",
    "input_invalid": "Memory revectorization start input is invalid.",
    "unavailable": "Memory revectorization start is unavailable.",
    "revision_conflict": "Memory revectorization settings revision conflict.",
    "authority_denied": "Exact active model embedding authority is required.",
    "conflict": "A Memory revectorization build is already active.",
    "outcome_unknown": "Memory revectorization start outcome is unknown.",
    "idempotency_conflict": "Memory revectorization idempotency key conflicts.",
    "duplicate_in_progress": "idempotency key already has matching request.",
    "duplicate_completed": "idempotency key already has matching request.",
    "duplicate_failed": "idempotency key already has matching request.",
}
_CANCEL_RESULT_REASONS = {
    "cancel_requested": "Memory revectorization cancellation requested.",
    "already_requested": "Memory revectorization cancellation was already requested.",
    "cutover_won": "Memory revectorization cutover won; completion reconciliation is required.",
    "already_terminal": "Memory revectorization Job is already terminal.",
    "input_invalid": "Memory revectorization cancellation input is invalid.",
    "unavailable": "Memory revectorization cancellation is unavailable.",
    "outcome_unknown": "Memory revectorization cancellation outcome is unknown.",
    "idempotency_conflict": ("Memory revectorization cancellation idempotency key conflicts."),
    "duplicate_in_progress": "idempotency key already has matching request.",
    "duplicate_completed": "idempotency key already has matching request.",
    "duplicate_failed": "idempotency key already has matching request.",
}
_STATUS_RESULT_REASONS = {
    "found": "Memory revectorization status found.",
    "not_found": "Memory revectorization Job not found.",
    "input_invalid": "Memory revectorization status input is invalid.",
    "unavailable": "Memory revectorization status is unavailable.",
}
_IDEMPOTENCY_REASONS = {
    "reserved": "idempotency key reserved.",
    "duplicate_in_progress": "idempotency key already has matching request.",
    "duplicate_completed": "idempotency key already has matching request.",
    "duplicate_failed": "idempotency key already has matching request.",
    "conflict": "idempotency key reused for different request.",
}


@router.post("/preview", response_model=MemoryRevectorizationStartResponse)
async def preview_memory_revectorization(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    endpoint = require_endpoint(services)
    command = validate_start_request(await parse_json_body(request, headers=NO_STORE_HEADERS))
    if command.approved_rebuild_digest is not None:
        raise_http_error(422, "A preview cannot approve a rebuild.")
    try:
        projection = await endpoint.preview(
            authority_scope=authority_scope,
            memory_provider_id=command.memory_provider_id,
            memory_scope_id=command.memory_scope_id,
            expected_settings_revision=command.expected_settings_revision,
        )
        require_fixed_result_reason(
            result_state=projection.result_state,
            result_reason=projection.result_reason,
            expected_reasons=_START_RESULT_REASONS,
        )
        response = MemoryRevectorizationStartResponse.from_projection(projection)
        return JSONResponse(
            content=response.model_dump(),
            headers=NO_STORE_HEADERS,
            status_code=start_status_code(projection),
        )
    except Exception:
        raise_http_error(503, "Memory collection preview is unavailable.")


@router.post("", response_model=MemoryRevectorizationStartResponse)
async def post_memory_revectorization(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    idempotency_key: Annotated[list[str] | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    endpoint = require_endpoint(services)
    exact_idempotency_key = require_memory_idempotency_key(idempotency_key)
    body = await parse_json_body(request, headers=NO_STORE_HEADERS)
    command = validate_start_request(body)

    try:
        projection = await endpoint.start(
            authority_scope=authority_scope,
            idempotency_key=exact_idempotency_key,
            memory_provider_id=require_unpadded_request_string(
                "memory_provider_id",
                command.memory_provider_id,
                headers=NO_STORE_HEADERS,
            ),
            memory_scope_id=require_unpadded_request_string(
                "memory_scope_id",
                command.memory_scope_id,
                headers=NO_STORE_HEADERS,
            ),
            expected_settings_revision=require_unpadded_request_string(
                "expected_settings_revision",
                command.expected_settings_revision,
                headers=NO_STORE_HEADERS,
            ),
            **(
                {"approved_rebuild_digest": command.approved_rebuild_digest}
                if command.approved_rebuild_digest is not None
                else {}
            ),
        )
        if type(projection) is not MemoryRevectorizationStartProjection:
            raise TypeError
        require_fixed_result_reason(
            result_state=projection.result_state,
            result_reason=projection.result_reason,
            expected_reasons=_START_RESULT_REASONS,
        )
        require_fixed_idempotency_reason(
            state=projection.idempotency_state,
            reason=projection.idempotency_reason,
        )
        response = MemoryRevectorizationStartResponse.from_projection(projection)
        status_code = start_status_code(projection)
    except HTTPException:
        raise
    except Exception:
        raise_http_error(503, "Memory revectorization endpoint is unavailable.")
    return no_store_json(
        response,
        status_code=status_code,
    )


@router.post("/{job_id}/cancel", response_model=MemoryRevectorizationCancelResponse)
@update_continuation
async def post_memory_revectorization_cancel(
    job_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    idempotency_key: Annotated[list[str] | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    endpoint = require_endpoint(services)
    exact_idempotency_key = require_memory_idempotency_key(idempotency_key)
    exact_job_id = require_job_id(job_id)

    try:
        projection = await endpoint.cancel(
            authority_scope=authority_scope,
            idempotency_key=exact_idempotency_key,
            job_id=exact_job_id,
        )
        if type(projection) is not MemoryRevectorizationCancelProjection:
            raise TypeError
        require_fixed_result_reason(
            result_state=projection.result_state,
            result_reason=projection.result_reason,
            expected_reasons=_CANCEL_RESULT_REASONS,
        )
        require_fixed_idempotency_reason(
            state=projection.idempotency_state,
            reason=projection.idempotency_reason,
        )
        response = MemoryRevectorizationCancelResponse.from_projection(projection)
        status_code = cancel_status_code(projection)
    except HTTPException:
        raise
    except Exception:
        raise_http_error(503, "Memory revectorization endpoint is unavailable.")
    return no_store_json(
        response,
        status_code=status_code,
    )


@router.get("/{job_id}", response_model=MemoryRevectorizationStatusResponse)
async def get_memory_revectorization(
    job_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    endpoint = require_endpoint(services)
    exact_job_id = require_job_id(job_id)
    try:
        projection = await endpoint.status(job_id=exact_job_id)
        if type(projection) is not MemoryRevectorizationStatusProjection:
            raise TypeError
        require_fixed_result_reason(
            result_state=projection.result_state,
            result_reason=projection.result_reason,
            expected_reasons=_STATUS_RESULT_REASONS,
        )
        response = MemoryRevectorizationStatusResponse.from_projection(projection)
        status_code = status_status_code(projection)
    except HTTPException:
        raise
    except Exception:
        raise_http_error(503, "Memory revectorization endpoint is unavailable.")
    return no_store_json(
        response,
        status_code=status_code,
    )


def require_authority(services: HttpServices, authorization: list[str] | None) -> str:
    verifier = services.local_http_command_authority_verifier
    if verifier is None:
        raise_http_error(503, "Local HTTP command authority verifier was not configured.")
    if type(authorization) is not list or len(authorization) != 1:
        raise_http_error(401, "Exactly one Authorization header is required.")
    authorization_header = authorization[0]
    if type(authorization_header) is not str:
        raise_http_error(401, "Exactly one Authorization header is required.")
    try:
        authority = verifier.verify(authorization_header=authorization_header)
    except Exception:
        raise_http_error(503, "Local HTTP command authority verifier is unavailable.")
    if not authority.allowed:
        raise_http_error(401, authority.reason)
    if authority.authority_scope is None:
        raise_http_error(503, "Local HTTP command authority scope was not configured.")
    return authority.authority_scope


def require_endpoint(services: HttpServices) -> MemoryRevectorizationEndpoint:
    endpoint = services.memory_revectorization_endpoint
    if endpoint is None:
        raise_http_error(503, "Memory revectorization endpoint was not configured.")
    return endpoint


def require_memory_idempotency_key(value: list[str] | None) -> str:
    candidate = value[0] if type(value) is list and len(value) == 1 else None
    if type(candidate) is not str:
        candidate = None
    try:
        return require_idempotency_key("Idempotency-Key", candidate)
    except HTTPException as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=exc.detail,
            headers=NO_STORE_HEADERS,
        ) from None


def require_job_id(value: str) -> str:
    try:
        parsed = UUID(value)
    except AttributeError, TypeError, ValueError:
        raise_http_error(422, "job_id must be a canonical UUID.")
    if str(parsed) != value:
        raise_http_error(422, "job_id must be a canonical UUID.")
    return value


def require_fixed_result_reason(
    *,
    result_state: str,
    result_reason: str,
    expected_reasons: dict[str, str],
) -> None:
    if result_state not in expected_reasons or result_reason != expected_reasons[result_state]:
        raise ValueError("Memory revectorization projection is unavailable.")


def require_fixed_idempotency_reason(*, state: str | None, reason: str | None) -> None:
    if state is None:
        if reason is not None:
            raise ValueError("Memory revectorization projection is unavailable.")
        return
    if state not in _IDEMPOTENCY_REASONS or reason != _IDEMPOTENCY_REASONS[state]:
        raise ValueError("Memory revectorization projection is unavailable.")


def validate_start_request(body: object) -> MemoryRevectorizationStartRequest:
    try:
        return MemoryRevectorizationStartRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(exc),
            headers=NO_STORE_HEADERS,
        ) from None


def start_status_code(projection: MemoryRevectorizationStartProjection) -> int:
    if projection.result_state in {
        "conflict",
        "idempotency_conflict",
        "revision_conflict",
    }:
        return 409
    if projection.result_state == "input_invalid":
        return 422
    if projection.result_state in {"authority_denied", "consent_required"}:
        return 403
    if projection.result_state in {"outcome_unknown", "unavailable"}:
        return 503
    if projection.result_state in {"duplicate_in_progress", "queued"}:
        return 202
    if projection.result_state in {
        "completed",
        "duplicate_completed",
        "duplicate_failed",
        "no_generation",
        "ready",
        "compatible",
    }:
        return 200
    raise ValueError("Memory revectorization start projection is unavailable.")


def cancel_status_code(projection: MemoryRevectorizationCancelProjection) -> int:
    if projection.result_state == "idempotency_conflict":
        return 409
    if projection.result_state == "input_invalid":
        return 422
    if projection.result_state in {"outcome_unknown", "unavailable"}:
        return 503
    if projection.result_state in {
        "cancel_requested",
        "duplicate_in_progress",
    }:
        return 202
    if projection.result_state in {
        "already_requested",
        "already_terminal",
        "cutover_won",
        "duplicate_completed",
        "duplicate_failed",
    }:
        return 200
    raise ValueError("Memory revectorization cancel projection is unavailable.")


def status_status_code(projection: MemoryRevectorizationStatusProjection) -> int:
    status_code = {
        "found": 200,
        "not_found": 404,
        "input_invalid": 422,
        "unavailable": 503,
    }.get(projection.result_state)
    if status_code is None:
        raise ValueError("Memory revectorization status projection is unavailable.")
    return status_code


def no_store_json(
    response: (
        MemoryRevectorizationStartResponse
        | MemoryRevectorizationCancelResponse
        | MemoryRevectorizationStatusResponse
    ),
    *,
    status_code: int,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content=response.model_dump(mode="json"),
        headers=NO_STORE_HEADERS,
    )


def raise_http_error(status_code: int, detail: str) -> NoReturn:
    raise HTTPException(
        status_code=status_code,
        detail=detail,
        headers=NO_STORE_HEADERS,
    )

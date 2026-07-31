from __future__ import annotations

import json
from typing import Annotated, Any, NoReturn
from uuid import RFC_4122, UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from branespace.kernel.domain.computer.executions.execution_results import (
    ComputerExecutionDirectResult,
    ComputerExecutionOperationInspection,
    revalidate_computer_execution_direct_result,
    revalidate_computer_execution_operation_inspection,
)
from branespace.kernel.domain.computer.executions.supervision_plans import (
    ComputerExecutionPrepareResult,
    parse_computer_execution_prepare_result,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    ComputerExecutionDirectResultState,
)
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    ComputerResourceInspectionRecord,
    parse_computer_resource_inspection_record,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_RESOURCE_MAX_MOUNTED_DESCRIPTORS,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyValidationError,
    validate_idempotency_key,
)
from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    json_object_without_duplicate_keys,
    to_json_compatible,
)
from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.computer_executions.contracts import (
    ComputerExecutionEndpoint,
    ComputerExecutionPreparationOutcome,
    ComputerExecutionPreparationState,
)

router = APIRouter(tags=["computer-executions"])

NO_STORE_HEADERS = {"Cache-Control": "no-store"}
MAX_HTTP_REQUEST_BODY_BYTES = 131_072
MAX_IDEMPOTENCY_KEY_BYTES = 128
_MIN_SIGNED_64_BIT_INTEGER = -(1 << 63)
_MAX_SIGNED_64_BIT_INTEGER = (1 << 63) - 1


@router.get("/api/v1/computer-resources")
async def get_computer_resources(
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    endpoint = require_endpoint(services)
    try:
        records = _resource_records(await endpoint.list_resources())
        content = [
            _exact_json_object(record.payload, label="computer resource record")
            for record in records
        ]
    except HTTPException:
        raise
    except Exception:
        raise_http_error(503, "Computer resource inspection is unavailable.")
    return no_store_json(content)


@router.post("/api/v1/computer-execution-challenges")
async def post_computer_execution_challenge(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    endpoint = require_endpoint(services)
    body = await parse_bounded_json_object(request)
    try:
        outcome = await endpoint.prepare(
            authority_scope=authority_scope,
            prepare_request_payload=body,
        )
        if type(outcome) is not ComputerExecutionPreparationOutcome:
            raise TypeError("computer execution preparation outcome is unavailable.")
        status_code = preparation_status_code(outcome.state)
        if outcome.state is not ComputerExecutionPreparationState.PREPARED:
            raise_preparation_error(outcome.state, status_code=status_code)
        prepare_result = _prepare_result(outcome.prepare_result)
        content = prepare_result.to_transport_payload()
    except HTTPException:
        raise
    except Exception:
        raise_http_error(503, "Computer execution challenge preparation is unavailable.")
    return no_store_json(content, status_code=status_code)


@router.post("/api/v1/computer-executions")
async def post_computer_execution(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    idempotency_key: Annotated[list[str] | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    exact_idempotency_key = require_exact_idempotency_key(idempotency_key)
    require_idempotency_key_distinct_from_authority(
        services,
        idempotency_key=exact_idempotency_key,
    )
    endpoint = require_endpoint(services)
    body = await parse_bounded_json_object(request)
    try:
        result = await endpoint.execute_supervised(
            authority_scope=authority_scope,
            idempotency_key=exact_idempotency_key,
            packet_payload=body,
        )
        result = _direct_result(result)
        status_code = execution_status_code(result.state)
        content = result.to_payload()
    except HTTPException:
        raise
    except Exception:
        raise_http_error(503, "Computer execution is unavailable.")
    return no_store_json(content, status_code=status_code)


@router.get("/api/v1/computer-executions/{operation_id}")
async def get_computer_execution(
    operation_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    endpoint = require_endpoint(services)
    exact_operation_id = require_operation_id(operation_id)
    try:
        inspection = await endpoint.inspect(operation_id=exact_operation_id)
        if inspection is None:
            raise_http_error(404, "Computer execution operation was not found.")
        exact_inspection = _operation_inspection(inspection)
        content = exact_inspection.to_payload()
    except HTTPException:
        raise
    except Exception:
        raise_http_error(503, "Computer execution inspection is unavailable.")
    return no_store_json(content)


def require_authority(
    services: HttpServices,
    authorization: list[str] | None,
) -> str:
    verifier = services.local_http_command_authority_verifier
    if verifier is None:
        raise_http_error(503, "Local HTTP command authority verifier was not configured.")
    if type(authorization) is not list or len(authorization) != 1:
        raise_http_error(401, "Exactly one Authorization header is required.")
    authorization_header = authorization[0]
    if type(authorization_header) is not str:
        raise_http_error(401, "Exactly one Authorization header is required.")
    try:
        decision = verifier.verify(authorization_header=authorization_header)
    except Exception:
        raise_http_error(503, "Local HTTP command authority verifier is unavailable.")
    if type(decision) is not LocalHttpCommandAuthorityDecision:
        raise_http_error(503, "Local HTTP command authority verifier is unavailable.")
    if not decision.allowed:
        raise_http_error(401, "Local HTTP command authority is required.")
    if type(decision.authority_scope) is not str:
        raise_http_error(503, "Local HTTP command authority scope was not configured.")
    return decision.authority_scope


def require_endpoint(services: HttpServices) -> ComputerExecutionEndpoint:
    endpoint = services.computer_execution_endpoint
    if endpoint is None:
        raise_http_error(503, "Computer execution endpoint was not configured.")
    return endpoint


def require_exact_idempotency_key(value: list[str] | None) -> str:
    if type(value) is not list or len(value) != 1 or type(value[0]) is not str:
        raise_http_error(422, "Exactly one valid Idempotency-Key header is required.")
    candidate = value[0]
    try:
        exact = validate_idempotency_key(candidate)
        if len(exact.encode("utf-8")) > MAX_IDEMPOTENCY_KEY_BYTES:
            raise CommandIdempotencyValidationError("idempotency key is too long.")
    except CommandIdempotencyValidationError, UnicodeEncodeError:
        raise_http_error(422, "Exactly one valid Idempotency-Key header is required.")
    return exact


def require_idempotency_key_distinct_from_authority(
    services: HttpServices,
    *,
    idempotency_key: str,
) -> None:
    verifier = services.local_http_command_authority_verifier
    if verifier is None:
        raise_http_error(503, "Local HTTP command authority verifier was not configured.")
    try:
        collision = verifier.idempotency_key_collides_with_authority(
            idempotency_key=idempotency_key,
        )
    except Exception:
        raise_http_error(503, "Local HTTP command authority verifier is unavailable.")
    if type(collision) is not bool:
        raise_http_error(503, "Local HTTP command authority verifier is unavailable.")
    if collision:
        raise_http_error(422, "Exactly one valid Idempotency-Key header is required.")


async def parse_bounded_json_object(request: Request) -> dict[str, object]:
    body = bytearray()
    decoded: str | None = None
    try:
        try:
            async for chunk in request.stream():
                if type(chunk) is not bytes:
                    raise ValueError("request body chunk is invalid.")
                if len(body) + len(chunk) > MAX_HTTP_REQUEST_BODY_BYTES:
                    raise_http_error(413, "Computer execution request body is too large.")
                body.extend(chunk)
        except HTTPException:
            raise
        except Exception:
            raise_http_error(400, "Malformed JSON request body.")

        if not body:
            raise_http_error(400, "Malformed JSON request body.")
        try:
            decoded = bytes(body).decode("utf-8", errors="strict")
            parsed = json.loads(
                decoded,
                object_pairs_hook=json_object_without_duplicate_keys,
                parse_int=_parse_signed_64_bit_integer,
                parse_float=_reject_json_number,
                parse_constant=_reject_json_number,
            )
        except JsonValueValidationError:
            raise_http_error(422, "JSON object keys must be unique.")
        except _RejectedJsonNumber:
            raise_http_error(422, "JSON numbers must be signed 64-bit integers.")
        except UnicodeDecodeError, json.JSONDecodeError, RecursionError:
            raise_http_error(400, "Malformed JSON request body.")
        except Exception:
            raise_http_error(400, "Malformed JSON request body.")

        if type(parsed) is not dict:
            raise_http_error(422, "Computer execution request body must be a JSON object.")
        return parsed
    finally:
        # Python strings cannot be wiped; drop the decoder's transient reference
        # promptly and never include request content in logs or diagnostics.
        decoded = None
        for index in range(len(body)):
            body[index] = 0
        body.clear()


def preparation_status_code(state: ComputerExecutionPreparationState) -> int:
    status_code = {
        ComputerExecutionPreparationState.PREPARED: 201,
        ComputerExecutionPreparationState.COMMAND_DENIED: 422,
        ComputerExecutionPreparationState.UNAVAILABLE: 503,
        ComputerExecutionPreparationState.RESOURCE_QUARANTINED: 423,
        ComputerExecutionPreparationState.APPROVED_EXISTS: 409,
        ComputerExecutionPreparationState.ACTIVE_LIMIT_REACHED: 409,
    }.get(state)
    if status_code is None:
        raise ValueError("computer execution preparation state is unavailable.")
    return status_code


def raise_preparation_error(
    state: ComputerExecutionPreparationState,
    *,
    status_code: int,
) -> NoReturn:
    detail = {
        ComputerExecutionPreparationState.COMMAND_DENIED: (
            "Computer execution challenge request was rejected."
        ),
        ComputerExecutionPreparationState.UNAVAILABLE: (
            "Computer execution challenge preparation is unavailable."
        ),
        ComputerExecutionPreparationState.RESOURCE_QUARANTINED: (
            "Computer resource is quarantined."
        ),
        ComputerExecutionPreparationState.APPROVED_EXISTS: (
            "An approved computer execution challenge already exists."
        ),
        ComputerExecutionPreparationState.ACTIVE_LIMIT_REACHED: (
            "Computer execution challenge limit was reached."
        ),
    }.get(state)
    if detail is None:
        raise ValueError("computer execution preparation state is unavailable.")
    raise_http_error(status_code, detail)


def execution_status_code(state: ComputerExecutionDirectResultState) -> int:
    status_code = {
        ComputerExecutionDirectResultState.COMMAND_DENIED: 422,
        ComputerExecutionDirectResultState.UNAVAILABLE: 503,
        ComputerExecutionDirectResultState.CHALLENGE_REQUIRED: 409,
        ComputerExecutionDirectResultState.CHALLENGE_EXPIRED: 410,
        ComputerExecutionDirectResultState.APPROVAL_DENIED: 403,
        ComputerExecutionDirectResultState.DUPLICATE_IN_PROGRESS: 202,
        ComputerExecutionDirectResultState.DUPLICATE_COMPLETED: 200,
        ComputerExecutionDirectResultState.IDEMPOTENCY_CONFLICT: 409,
        ComputerExecutionDirectResultState.RESOURCE_QUARANTINED: 423,
        ComputerExecutionDirectResultState.OUTCOME_UNKNOWN: 503,
        ComputerExecutionDirectResultState.SUCCEEDED: 200,
    }.get(state)
    if status_code is None:
        raise ValueError("computer execution result state is unavailable.")
    return status_code


def require_operation_id(value: str) -> str:
    try:
        parsed = UUID(value)
    except AttributeError, TypeError, ValueError:
        raise_http_error(422, "operation_id must be a canonical UUID.")
    if parsed.variant != RFC_4122 or str(parsed) != value:
        raise_http_error(422, "operation_id must be a canonical UUID.")
    return value


def _resource_records(value: object) -> tuple[ComputerResourceInspectionRecord, ...]:
    if type(value) is not tuple or len(value) > COMPUTER_RESOURCE_MAX_MOUNTED_DESCRIPTORS:
        raise TypeError("computer resource inspection is unavailable.")
    records: list[ComputerResourceInspectionRecord] = []
    for record in value:
        if type(record) is not ComputerResourceInspectionRecord:
            raise TypeError("computer resource inspection is unavailable.")
        snapshot = parse_computer_resource_inspection_record(record.payload)
        if snapshot != record:
            raise ValueError("computer resource inspection is unavailable.")
        records.append(snapshot)
    return tuple(records)


def _prepare_result(value: object) -> ComputerExecutionPrepareResult:
    if type(value) is not ComputerExecutionPrepareResult:
        raise TypeError("computer execution preparation result is unavailable.")
    contract_id = value.challenge_packet.request.contract_id
    snapshot = parse_computer_execution_prepare_result(
        value.to_transport_payload(),
        contract_id=contract_id,
    )
    if snapshot != value:
        raise ValueError("computer execution preparation result is unavailable.")
    return snapshot


def _direct_result(value: object) -> ComputerExecutionDirectResult:
    if type(value) is not ComputerExecutionDirectResult:
        raise TypeError("computer execution result is unavailable.")
    return revalidate_computer_execution_direct_result(value)


def _operation_inspection(value: object) -> ComputerExecutionOperationInspection:
    if type(value) is not ComputerExecutionOperationInspection:
        raise TypeError("computer execution inspection is unavailable.")
    return revalidate_computer_execution_operation_inspection(value)


def _exact_json_object(value: object, *, label: str) -> dict[str, Any]:
    compatible = to_json_compatible(value)
    if type(compatible) is not dict:
        raise TypeError(f"{label} is unavailable.")
    return compatible


def _parse_signed_64_bit_integer(token: str) -> int:
    if type(token) is not str or not token or len(token) > 20:
        raise _RejectedJsonNumber
    try:
        value = int(token)
    except ValueError:
        raise _RejectedJsonNumber from None
    if not _MIN_SIGNED_64_BIT_INTEGER <= value <= _MAX_SIGNED_64_BIT_INTEGER:
        raise _RejectedJsonNumber
    return value


def _reject_json_number(token: str) -> int:
    del token
    raise _RejectedJsonNumber


class _RejectedJsonNumber(ValueError):
    pass


def no_store_json(content: object, *, status_code: int = 200) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content=content,
        headers=NO_STORE_HEADERS,
    )


def raise_http_error(status_code: int, detail: str) -> NoReturn:
    raise HTTPException(
        status_code=status_code,
        detail=detail,
        headers=NO_STORE_HEADERS,
    ) from None

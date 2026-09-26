from __future__ import annotations

from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError
from starlette.concurrency import run_in_threadpool

from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.extensions.domain_records.contracts import (
    DomainRecordEndpoint,
    DomainRecordEndpointConflict,
    DomainRecordEndpointInvalid,
    DomainRecordEndpointNotFound,
    DomainRecordEndpointOutcomeUnknown,
    DomainRecordEndpointUnavailable,
    DomainRecordMutationProjection,
)
from branespace.surfaces.http.features.extensions.domain_records.schemas import (
    DomainRecordActionInspectionRequest,
    DomainRecordActionInspectionResponse,
    DomainRecordActionRecoveryInstruction,
    DomainRecordCreateRequest,
    DomainRecordMutationOutcomeUnknownResponse,
    DomainRecordMutationResponse,
    DomainRecordPageResponse,
    DomainRecordQueryRequest,
    DomainRecordReadRequest,
    DomainRecordReadResponse,
    DomainRecordReplaceRequest,
    DomainRecordTombstoneRequest,
    DomainRecordTypeCatalogResponse,
)
from branespace.surfaces.http.transport.idempotency import require_idempotency_key
from branespace.surfaces.http.transport.request_validation import (
    parse_bounded_json_body,
    sanitized_validation_errors,
)

router = APIRouter(prefix="/api/v1", tags=["domain-records"])

NO_STORE_HEADERS = {"Cache-Control": "no-store"}
MAX_DOMAIN_RECORD_REQUEST_BYTES = 70 * 1_024
DOMAIN_RECORD_MUTATION_ERROR_RESPONSES = {
    503: {
        "model": DomainRecordMutationOutcomeUnknownResponse,
        "description": (
            "An external mutation may have occurred. The response carries only the exact "
            "read-only action-inspection correlation needed for recovery."
        ),
    }
}


@router.get("/domain-record-types", response_model=DomainRecordTypeCatalogResponse)
async def get_domain_record_types(
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    try:
        projection = await run_in_threadpool(require_endpoint(services).list_record_types)
    except DomainRecordEndpointUnavailable:
        raise_http_error(503, "Domain-record type catalog is unavailable.")
    return JSONResponse(
        content=DomainRecordTypeCatalogResponse.from_projection(projection).model_dump(mode="json"),
        headers=NO_STORE_HEADERS,
    )


@router.post("/domain-records/query", response_model=DomainRecordPageResponse)
async def post_domain_record_query(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    body = await parse_request(request, DomainRecordQueryRequest)
    try:
        projection = await run_in_threadpool(
            require_endpoint(services).query,
            declaring_plugin_id=body.declaring_plugin_id,
            record_type_id=body.record_type_id,
            declaration_digest=body.declaration_digest,
            limit=body.limit,
            cursor=body.cursor,
        )
    except DomainRecordEndpointInvalid:
        raise_http_error(422, "Domain-record query is invalid.")
    except DomainRecordEndpointUnavailable:
        raise_http_error(503, "Domain-record query is unavailable.")
    return JSONResponse(
        content=DomainRecordPageResponse.from_projection(projection).model_dump(
            mode="json",
            exclude_none=True,
        ),
        headers=NO_STORE_HEADERS,
    )


@router.post("/domain-records/read", response_model=DomainRecordReadResponse)
async def post_domain_record_read(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    body = await parse_request(request, DomainRecordReadRequest)
    try:
        projection = await run_in_threadpool(
            require_endpoint(services).read,
            declaring_plugin_id=body.declaring_plugin_id,
            record_type_id=body.record_type_id,
            declaration_digest=body.declaration_digest,
            record_id=body.record_id,
            **_expected_authority(body),
        )
    except DomainRecordEndpointConflict:
        raise_http_error(409, "Domain-record authority changed. Reopen the record.")
    except DomainRecordEndpointInvalid:
        raise_http_error(422, "Domain-record read is invalid.")
    except DomainRecordEndpointNotFound:
        raise_http_error(404, "Domain record was not found.")
    except DomainRecordEndpointUnavailable:
        raise_http_error(503, "Domain-record read is unavailable.")
    return JSONResponse(
        content=DomainRecordReadResponse.from_projection(projection).model_dump(mode="json"),
        headers=NO_STORE_HEADERS,
    )


@router.post(
    "/domain-records/inspect-action",
    response_model=DomainRecordActionInspectionResponse,
)
async def post_domain_record_inspect_action(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    body = await parse_request(request, DomainRecordActionInspectionRequest)
    try:
        projection = await run_in_threadpool(
            require_endpoint(services).inspect_action,
            declaring_plugin_id=body.declaring_plugin_id,
            action_id=body.action_id,
            request_digest=body.request_digest,
            authority_scope_digest=body.authority_scope_digest,
        )
    except DomainRecordEndpointInvalid:
        raise_http_error(422, "Domain-record action inspection is invalid.")
    except DomainRecordEndpointUnavailable:
        raise_http_error(503, "Domain-record action inspection is unavailable.")
    return JSONResponse(
        content=DomainRecordActionInspectionResponse.from_projection(projection).model_dump(
            mode="json",
            exclude_none=True,
        ),
        headers=NO_STORE_HEADERS,
    )


@router.post(
    "/domain-records/create",
    response_model=DomainRecordMutationResponse,
    responses=DOMAIN_RECORD_MUTATION_ERROR_RESPONSES,
)
async def post_domain_record_create(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    idempotency_key: Annotated[list[str] | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    key = require_exact_idempotency_key(services, idempotency_key)
    body = await parse_request(request, DomainRecordCreateRequest)
    require_matching_action_id(key, body.action_id)
    return await execute_mutation(
        require_endpoint(services).create,
        authority_scope=authority_scope,
        idempotency_key=key,
        declaring_plugin_id=body.declaring_plugin_id,
        record_type_id=body.record_type_id,
        declaration_digest=body.declaration_digest,
        action_id=body.action_id,
        document=body.document,
    )


@router.post(
    "/domain-records/replace",
    response_model=DomainRecordMutationResponse,
    responses=DOMAIN_RECORD_MUTATION_ERROR_RESPONSES,
)
async def post_domain_record_replace(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    idempotency_key: Annotated[list[str] | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    key = require_exact_idempotency_key(services, idempotency_key)
    body = await parse_request(request, DomainRecordReplaceRequest)
    require_matching_action_id(key, body.action_id)
    return await execute_mutation(
        require_endpoint(services).replace,
        authority_scope=authority_scope,
        idempotency_key=key,
        declaring_plugin_id=body.declaring_plugin_id,
        record_type_id=body.record_type_id,
        declaration_digest=body.declaration_digest,
        action_id=body.action_id,
        record_id=body.record_id,
        expected_revision=body.expected_revision,
        document=body.document,
        **_expected_authority(body),
    )


@router.post(
    "/domain-records/tombstone",
    response_model=DomainRecordMutationResponse,
    responses=DOMAIN_RECORD_MUTATION_ERROR_RESPONSES,
)
async def post_domain_record_tombstone(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    idempotency_key: Annotated[list[str] | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    key = require_exact_idempotency_key(services, idempotency_key)
    body = await parse_request(request, DomainRecordTombstoneRequest)
    require_matching_action_id(key, body.action_id)
    return await execute_mutation(
        require_endpoint(services).tombstone,
        authority_scope=authority_scope,
        idempotency_key=key,
        declaring_plugin_id=body.declaring_plugin_id,
        record_type_id=body.record_type_id,
        declaration_digest=body.declaration_digest,
        action_id=body.action_id,
        record_id=body.record_id,
        expected_revision=body.expected_revision,
    )


def _expected_authority(body: DomainRecordReadRequest | DomainRecordReplaceRequest) -> dict:
    if body.expected_authority is None:
        return {}
    return {"expected_authority": body.expected_authority.model_dump(mode="json")}


async def parse_request[RequestType: BaseModel](
    request: Request,
    request_type: type[RequestType],
) -> RequestType:
    payload = await parse_bounded_json_body(
        request,
        maximum_bytes=MAX_DOMAIN_RECORD_REQUEST_BYTES,
        reject_duplicate_keys=True,
        headers=NO_STORE_HEADERS,
    )
    try:
        return request_type.model_validate(payload)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(exc),
            headers=NO_STORE_HEADERS,
        ) from exc


def require_authority(services: HttpServices, authorization: list[str] | None) -> str:
    verifier = services.local_http_command_authority_verifier
    if verifier is None:
        raise_http_error(503, "Local HTTP command authority verifier was not configured.")
    if type(authorization) is not list or len(authorization) != 1:
        raise_http_error(401, "Exactly one Authorization header is required.")
    try:
        decision = verifier.verify(authorization_header=authorization[0])
        if type(decision) is not LocalHttpCommandAuthorityDecision:
            raise TypeError
    except Exception:
        raise_http_error(503, "Local HTTP command authority verifier is unavailable.")
    if not decision.allowed:
        raise_http_error(401, decision.reason)
    if decision.authority_scope is None:
        raise_http_error(503, "Local HTTP command authority scope was not configured.")
    return decision.authority_scope


def require_exact_idempotency_key(
    services: HttpServices,
    values: list[str] | None,
) -> str:
    if type(values) is not list or len(values) != 1:
        raise_http_error(422, "Exactly one Idempotency-Key header is required.")
    try:
        key = require_idempotency_key("Idempotency-Key", values[0])
    except ValueError:
        raise_http_error(422, "Idempotency-Key is invalid.")
    verifier = services.local_http_command_authority_verifier
    if verifier is not None and verifier.idempotency_key_collides_with_authority(
        idempotency_key=key
    ):
        raise_http_error(422, "Idempotency-Key must be unrelated to command authority.")
    return key


def require_matching_action_id(idempotency_key: str, action_id: str) -> None:
    if idempotency_key != action_id:
        raise_http_error(422, "Idempotency-Key must equal action_id.")


def require_endpoint(services: HttpServices) -> DomainRecordEndpoint:
    endpoint = services.domain_record_endpoint
    if endpoint is None:
        raise_http_error(503, "Domain-record service was not configured.")
    return endpoint


async def execute_mutation(command, **values) -> JSONResponse:
    try:
        projection = await run_in_threadpool(command, **values)
    except DomainRecordEndpointConflict:
        raise_http_error(409, "Domain-record authority changed. Reopen the record.")
    except DomainRecordEndpointInvalid:
        raise_http_error(422, "Domain-record mutation is invalid.")
    except DomainRecordEndpointOutcomeUnknown as exc:
        recovery = _validated_recovery_instruction(exc)
        response = DomainRecordMutationOutcomeUnknownResponse(
            detail=(
                "Domain-record mutation outcome is unknown; inspect the exact action before "
                "retrying."
                if recovery is not None
                else "Domain-record mutation outcome is unknown. Do not retry automatically."
            ),
            recovery=recovery,
        )
        return JSONResponse(
            status_code=503,
            content=response.model_dump(mode="json", exclude_none=True),
            headers=NO_STORE_HEADERS,
        )
    except DomainRecordEndpointUnavailable:
        raise_http_error(503, "Domain-record mutation is unavailable.")
    return mutation_response(projection)


def _validated_recovery_instruction(
    exc: DomainRecordEndpointOutcomeUnknown,
) -> DomainRecordActionRecoveryInstruction | None:
    if not exc.has_recovery_correlation:
        return None
    try:
        request = DomainRecordActionInspectionRequest.model_validate(
            {
                "declaring_plugin_id": exc.declaring_plugin_id,
                "action_id": exc.action_id,
                "request_digest": exc.request_digest,
                "authority_scope_digest": exc.authority_scope_digest,
            }
        )
    except ValidationError:
        return None
    return DomainRecordActionRecoveryInstruction(request=request)


def mutation_response(projection: DomainRecordMutationProjection) -> JSONResponse:
    return JSONResponse(
        status_code=_mutation_status_code(projection.result_state),
        content=DomainRecordMutationResponse.from_projection(projection).model_dump(
            mode="json",
            exclude_none=True,
        ),
        headers=NO_STORE_HEADERS,
    )


def _mutation_status_code(result_state: str) -> int:
    if result_state == "created":
        return 201
    if result_state == "duplicate_in_progress":
        return 202
    if result_state == "not_found":
        return 404
    if result_state in {
        "revision_conflict",
        "already_tombstoned",
        "duplicate_failed",
        "idempotency_conflict",
    }:
        return 409
    return 200


def raise_http_error(status_code: int, detail: str) -> NoReturn:
    raise HTTPException(status_code=status_code, detail=detail, headers=NO_STORE_HEADERS)


__all__ = ("router",)

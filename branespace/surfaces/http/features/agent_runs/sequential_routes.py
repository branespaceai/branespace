from __future__ import annotations

import json
import re
from typing import Annotated, NoReturn
from urllib.parse import urlsplit
from uuid import RFC_4122, UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError

from branespace.kernel.domain.agents.sequential_command_results import (
    AgentRunSequentialCommandResultState,
)
from branespace.kernel.domain.agents.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.sequential_run_challenges import (
    SequentialRunApprovalDecisionResultState,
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
)
from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.agent_runs.sequential_contracts import (
    ProfileAwareAgentRunInspectionKind,
    ProfileAwareAgentRunInspectionProjection,
    SequentialAgentRunsHttpEndpoint,
    SequentialComputerOperationApprovalDecisionProjection,
    SequentialComputerOperationApprovalDecisionState,
    SequentialComputerOperationApprovalQueryProjection,
    SequentialComputerOperationApprovalQueryState,
    SequentialRunChallengePreparationProjection,
    SequentialRunChallengePreparationState,
    SequentialRunCompositionOptionsProjection,
    validate_memory_scope_id,
)
from branespace.surfaces.http.features.agent_runs.sequential_response_construction_routes import (
    _post_response_construction_challenge,
    _post_response_construction_initial_approval_decision,
    _post_response_construction_start,
)
from branespace.surfaces.http.features.agent_runs.sequential_schema_primitives import (
    MAX_CANCEL_BYTES,
    MAX_HTTP_PREPARE_START_BODY_BYTES,
    MAX_HTTP_RESPONSE_BYTES,
    MAX_INITIAL_DECISION_BYTES,
    MAX_OPERATION_DECISION_BYTES,
    MAX_SIGNED_64,
)
from branespace.surfaces.http.features.agent_runs.sequential_schemas import (
    ProfileAwareAgentRunInspectionResponse,
    SequentialComputerOperationApprovalDecisionResultResponse,
    SequentialComputerOperationApprovalHttpRequestSchema,
    SequentialComputerOperationApprovalQueryResponse,
    SequentialRunCancellationRequestSchema,
    SequentialRunCancellationResultResponse,
    SequentialRunCompositionOptionsResponse,
    SequentialRunInitialApprovalDecisionResultResponse,
    SequentialRunInitialApprovalHttpRequestSchema,
    SequentialRunInspectionQuerySchema,
    SequentialRunPrepareRequestSchema,
    SequentialRunPrepareResultResponse,
    SequentialRunStartRequestSchema,
    SequentialRunStartResultResponse,
    profile_aware_agent_run_inspection_response,
)
from branespace.surfaces.http.transport.request_validation import (
    require_unpadded_request_string,
    sanitized_validation_errors,
)

router = APIRouter(prefix="/api/v1/agent-runs", tags=["agent-runs"])

NO_STORE_HEADERS = {"Cache-Control": "no-store"}
_AGENT_PROVIDER_ID_MAX_BYTES = 255
_JOB_ID_MAX_BYTES = 255
_IDEMPOTENCY_KEY_MAX_BYTES = 128
_CHALLENGE_TOKEN_SHAPED_KEY = re.compile(r"^[A-Za-z0-9_-]{43}$", re.ASCII)
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_RESERVED_PROFILE_PATH_SEGMENTS = frozenset({"memory-aware", "sequential"})


@router.get(
    "/sequential/composition-options",
    response_model=SequentialRunCompositionOptionsResponse,
)
async def get_sequential_run_composition_options(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    agent_provider_id, memory_scope_candidates = require_composition_options_query(request)
    endpoint = require_endpoint(services)
    try:
        projection = await endpoint.composition_options(
            authority_scope=authority_scope,
            agent_provider_id=agent_provider_id,
            memory_scope_candidates=memory_scope_candidates,
        )
        if (
            type(projection) is not SequentialRunCompositionOptionsProjection
            or projection.agent_provider_id != agent_provider_id
            or any(
                (
                    option.memory_recall_provider_id,
                    option.memory_observe_provider_id,
                    option.memory_scope_id,
                )
                not in memory_scope_candidates
                for option in projection.memory_bound_options
            )
        ):
            raise TypeError
        response = SequentialRunCompositionOptionsResponse.from_projection(projection)
    except HTTPException:
        raise
    except Exception:
        raise_http_error(503, "Sequential agent Run composition options are unavailable.")
    return no_store_json(response, status_code=200)


@router.post(
    "/sequential/challenges",
    response_model=SequentialRunPrepareResultResponse,
)
async def post_sequential_run_challenge(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    origin: Annotated[list[str] | None, Header(alias="Origin")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    shell_origin = require_shell_origin(origin, required=False)
    body = await parse_bounded_json_object(
        request,
        maximum=MAX_HTTP_PREPARE_START_BODY_BYTES,
        label="Sequential agent Run challenge request",
    )
    if "response_construction_selection" in body:
        return await _post_response_construction_challenge(
            body=body,
            authority_scope=authority_scope,
            shell_origin=shell_origin,
            endpoint=require_endpoint(services),
        )
    prepare_request = validate_body(SequentialRunPrepareRequestSchema, body)
    require_prepare_presenter_cross_product(prepare_request, shell_origin=shell_origin)
    endpoint = require_endpoint(services)
    try:
        projection = await endpoint.prepare_challenge(
            authority_scope=authority_scope,
            shell_origin=shell_origin,
            prepare_request_payload=prepare_request.to_payload(),
        )
        if type(projection) is not SequentialRunChallengePreparationProjection:
            raise TypeError
        status_code = preparation_status_code(projection.state)
        if projection.state is not SequentialRunChallengePreparationState.PREPARED:
            raise_preparation_error(projection.state, status_code=status_code)
        result = projection.prepare_result
        if result is None:
            raise TypeError
        plan = result.plan.payload
        if (
            result.challenge_packet.prepare_request != prepare_request.to_domain()
            or plan["command_origin"] != "local.http"
            or plan["authority_scope"] != authority_scope
            or plan["presenter_session_id"] != prepare_request.presenter_session_id
        ):
            raise TypeError
        response = SequentialRunPrepareResultResponse.from_domain(result)
    except HTTPException:
        raise
    except Exception:
        raise_http_error(503, "Sequential agent Run challenge preparation is unavailable.")
    return no_store_json(response, status_code=status_code)


@router.post(
    "/sequential/challenges/{challenge_id}/approval-decisions",
    response_model=SequentialRunInitialApprovalDecisionResultResponse,
)
async def post_sequential_run_initial_approval_decision(
    challenge_id: str,
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    origin: Annotated[list[str] | None, Header(alias="Origin")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    shell_origin = require_shell_origin(origin, required=True)
    body = await parse_bounded_json_object(
        request,
        maximum=MAX_INITIAL_DECISION_BYTES,
        label="Sequential agent Run initial approval decision",
    )
    if body.get("schema_id") == "agent.run.approval_decision.sequential_trusted_host.v2":
        return await _post_response_construction_initial_approval_decision(
            body=body,
            authority_scope=authority_scope,
            shell_origin=shell_origin,
            challenge_id=challenge_id,
            endpoint=require_endpoint(services),
        )
    decision = validate_body(SequentialRunInitialApprovalHttpRequestSchema, body)
    exact_challenge_id = require_canonical_uuid("challenge_id", challenge_id)
    proof = decision.presenter_proof
    if (
        decision.challenge_packet.challenge_id != exact_challenge_id
        or proof.shell_origin != shell_origin
        or proof.authority_scope != authority_scope
    ):
        raise_http_error(422, "Initial approval decision does not match its request path.")
    endpoint = require_endpoint(services)
    try:
        result = await endpoint.decide_initial_approval(
            authority_scope=authority_scope,
            shell_origin=shell_origin,
            challenge_id=exact_challenge_id,
            decision_payload=decision.to_payload(),
        )
        response = SequentialRunInitialApprovalDecisionResultResponse.from_domain(result)
        if response.challenge_id != exact_challenge_id:
            raise TypeError
        status_code = approval_decision_status_code(result.state)
    except HTTPException:
        raise
    except Exception:
        raise_http_error(503, "Sequential agent Run initial approval is unavailable.")
    return no_store_json(response, status_code=status_code)


@router.post("/sequential", response_model=SequentialRunStartResultResponse)
async def post_sequential_run_start(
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
    body = await parse_bounded_json_object(
        request,
        maximum=MAX_HTTP_PREPARE_START_BODY_BYTES,
        label="Sequential agent Run start request",
    )
    if body.get("schema_id") == "agent.run.challenge_packet.sequential_trusted_host.v2":
        return await _post_response_construction_start(
            body=body,
            authority_scope=authority_scope,
            idempotency_key=exact_idempotency_key,
            endpoint=require_endpoint(services),
        )
    packet = validate_body(SequentialRunStartRequestSchema, body)
    endpoint = require_endpoint(services)
    try:
        result = await endpoint.start(
            authority_scope=authority_scope,
            idempotency_key=exact_idempotency_key,
            challenge_packet_payload=packet.to_payload(),
        )
        response = SequentialRunStartResultResponse.from_domain(result)
        if response.challenge_id is not None and response.challenge_id != packet.challenge_id:
            raise TypeError
        status_code = sequential_command_status_code(result.state)
    except HTTPException:
        raise
    except Exception:
        raise_http_error(503, "Sequential agent Run start is unavailable.")
    return no_store_json(response, status_code=status_code)


@router.get(
    "/sequential/challenges/{challenge_id}/computer-operation-approval",
    response_model=SequentialComputerOperationApprovalQueryResponse,
)
async def get_sequential_computer_operation_approval(
    challenge_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    origin: Annotated[list[str] | None, Header(alias="Origin")] = None,
    presenter_session_id: Annotated[
        list[str] | None,
        Header(alias="Branespace-Presenter-Session-Id"),
    ] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    shell_origin = require_shell_origin(origin, required=False)
    exact_challenge_id = require_canonical_uuid("challenge_id", challenge_id)
    exact_session_id = require_exact_presenter_session_id(presenter_session_id)
    endpoint = require_endpoint(services)
    try:
        projection = await endpoint.pending_computer_operation_approval(
            authority_scope=authority_scope,
            shell_origin=shell_origin,
            challenge_id=exact_challenge_id,
            presenter_session_id=exact_session_id,
        )
        if type(projection) is not SequentialComputerOperationApprovalQueryProjection:
            raise TypeError
        response = SequentialComputerOperationApprovalQueryResponse.from_projection(projection)
        if (
            response.packet is not None
            and response.packet.plan.presenter_session_id != exact_session_id
        ):
            raise TypeError
        status_code = operation_query_status_code(projection.state)
    except HTTPException:
        raise
    except Exception:
        raise_http_error(503, "Computer-operation approval query is unavailable.")
    return no_store_json(response, status_code=status_code)


@router.post(
    "/sequential/challenges/{challenge_id}/computer-operation-approvals/{approval_id}/decisions",
    response_model=SequentialComputerOperationApprovalDecisionResultResponse,
)
async def post_sequential_computer_operation_approval_decision(
    challenge_id: str,
    approval_id: str,
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    origin: Annotated[list[str] | None, Header(alias="Origin")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    shell_origin = require_shell_origin(origin, required=True)
    body = await parse_bounded_json_object(
        request,
        maximum=MAX_OPERATION_DECISION_BYTES,
        label="Computer-operation approval decision",
    )
    decision = validate_body(SequentialComputerOperationApprovalHttpRequestSchema, body)
    exact_challenge_id = require_canonical_uuid("challenge_id", challenge_id)
    exact_approval_id = require_canonical_uuid("approval_id", approval_id)
    proof = decision.presenter_proof
    if (
        decision.approval_id != exact_approval_id
        or proof.shell_origin != shell_origin
        or proof.authority_scope != authority_scope
    ):
        raise_http_error(422, "Computer-operation decision does not match its request path.")
    endpoint = require_endpoint(services)
    try:
        projection = await endpoint.decide_computer_operation_approval(
            authority_scope=authority_scope,
            shell_origin=shell_origin,
            challenge_id=exact_challenge_id,
            approval_id=exact_approval_id,
            decision_payload=decision.to_payload(),
        )
        if (
            type(projection) is not SequentialComputerOperationApprovalDecisionProjection
            or projection.approval_id != exact_approval_id
        ):
            raise TypeError
        response = SequentialComputerOperationApprovalDecisionResultResponse.from_projection(
            projection
        )
        status_code = operation_decision_status_code(projection.state)
    except HTTPException:
        raise
    except Exception:
        raise_http_error(503, "Computer-operation approval decision is unavailable.")
    return no_store_json(response, status_code=status_code)


@router.post(
    "/sequential/{job_id}/cancellations",
    response_model=SequentialRunCancellationResultResponse,
)
async def post_sequential_run_cancellation(
    job_id: str,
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
    exact_job_id = require_canonical_uuid("job_id", job_id)
    body = await parse_bounded_json_object(
        request,
        maximum=MAX_CANCEL_BYTES,
        label="Sequential agent Run cancellation request",
    )
    cancellation = validate_body(SequentialRunCancellationRequestSchema, body)
    if cancellation.job_id != exact_job_id:
        raise_http_error(422, "Cancellation request does not match its request path.")
    endpoint = require_endpoint(services)
    try:
        result = await endpoint.cancel(
            authority_scope=authority_scope,
            idempotency_key=exact_idempotency_key,
            job_id=exact_job_id,
            cancel_request_payload=cancellation.to_payload(),
        )
        response = SequentialRunCancellationResultResponse.from_domain(result)
        if (response.job_id is not None and response.job_id != exact_job_id) or (
            response.run_id is not None and response.run_id != cancellation.run_id
        ):
            raise TypeError
        status_code = sequential_command_status_code(result.state)
    except HTTPException:
        raise
    except Exception:
        raise_http_error(503, "Sequential agent Run cancellation is unavailable.")
    return no_store_json(response, status_code=status_code)


@router.get("/{job_id}", response_model=ProfileAwareAgentRunInspectionResponse)
async def get_profile_aware_agent_run_inspection(
    job_id: str,
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    if job_id in _RESERVED_PROFILE_PATH_SEGMENTS:
        raise HTTPException(
            status_code=405,
            detail="Method Not Allowed",
            headers={**NO_STORE_HEADERS, "Allow": "POST"},
        )
    require_authority(services, authorization)
    exact_job_id = require_legacy_job_id(job_id)
    query = require_inspection_query(request)
    endpoint = require_endpoint(services)
    try:
        projection = await endpoint.inspect(
            job_id=exact_job_id,
            after_sequence=query.after_sequence,
            page_limit=query.page_limit,
        )
        if type(projection) is not ProfileAwareAgentRunInspectionProjection:
            raise TypeError
        response = profile_aware_agent_run_inspection_response(projection)
        require_inspection_correlation(
            projection,
            response=response,
            job_id=exact_job_id,
        )
    except HTTPException:
        raise
    except Exception:
        raise_http_error(503, "Agent Run inspection is unavailable.")
    return no_store_json(response, status_code=200)


def require_prepare_presenter_cross_product(
    prepare_request: SequentialRunPrepareRequestSchema,
    *,
    shell_origin: str | None,
) -> None:
    presenter_session_id = prepare_request.presenter_session_id
    if presenter_session_id is None:
        if any(
            predicate.approval_requirement != "run_delegated"
            for predicate in prepare_request.computer_predicates
        ):
            raise_http_error(
                422,
                "A null presenter session requires only Run-delegated predicates.",
            )
        return
    if shell_origin is None:
        raise_http_error(401, "Exactly one trusted Web Shell Origin header is required.")


def require_shell_origin(
    value: list[str] | None,
    *,
    required: bool,
) -> str | None:
    if value is None and not required:
        return None
    if type(value) is not list or len(value) != 1 or type(value[0]) is not str:
        raise_http_error(401, "Exactly one trusted Web Shell Origin header is required.")
    candidate = value[0]
    try:
        parsed = urlsplit(candidate)
        hostname = parsed.hostname
        port = parsed.port
        encoded = candidate.encode("utf-8")
    except UnicodeEncodeError, ValueError:
        raise_http_error(401, "Exactly one trusted Web Shell Origin header is required.")
    serialized_host = f"[{hostname}]" if hostname == "::1" else hostname
    if (
        not candidate
        or len(encoded) > 255
        or candidate != candidate.strip()
        or any(character.isspace() for character in candidate)
        or "\x00" in candidate
        or parsed.scheme not in {"http", "https"}
        or parsed.username is not None
        or parsed.password is not None
        or hostname not in _LOOPBACK_HOSTS
        or port is None
        or not 1 <= port <= 65_535
        or parsed.path
        or parsed.query
        or parsed.fragment
        or candidate != f"{parsed.scheme}://{serialized_host}:{port}"
    ):
        raise_http_error(401, "Exactly one trusted Web Shell Origin header is required.")
    return candidate


def require_exact_presenter_session_id(value: list[str] | None) -> str:
    if type(value) is not list or len(value) != 1 or type(value[0]) is not str:
        raise_http_error(
            422,
            "Exactly one Branespace-Presenter-Session-Id header is required.",
        )
    return require_canonical_uuid("presenter_session_id", value[0])


def require_exact_idempotency_key(value: list[str] | None) -> str:
    if type(value) is not list or len(value) != 1 or type(value[0]) is not str:
        raise_http_error(422, "Exactly one valid Idempotency-Key header is required.")
    candidate = value[0]
    try:
        encoded = candidate.encode("utf-8")
        if (
            len(encoded) > _IDEMPOTENCY_KEY_MAX_BYTES
            or _CHALLENGE_TOKEN_SHAPED_KEY.fullmatch(candidate) is not None
        ):
            raise CommandIdempotencyValidationError("idempotency key is invalid.")
        return validate_idempotency_key(candidate)
    except CommandIdempotencyValidationError, UnicodeEncodeError:
        raise_http_error(422, "Exactly one valid Idempotency-Key header is required.")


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


def require_canonical_uuid(field_name: str, value: object) -> str:
    if type(value) is not str:
        raise_http_error(422, f"{field_name} must be a canonical UUID.")
    try:
        parsed = UUID(value)
    except ValueError:
        raise_http_error(422, f"{field_name} must be a canonical UUID.")
    if parsed.variant != RFC_4122 or str(parsed) != value:
        raise_http_error(422, f"{field_name} must be a canonical UUID.")
    return value


def require_legacy_job_id(value: object) -> str:
    if type(value) is not str or not value or value != value.strip() or "\x00" in value:
        raise_http_error(422, "job_id is invalid.")
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError:
        raise_http_error(422, "job_id is invalid.")
    if len(encoded) > _JOB_ID_MAX_BYTES:
        raise_http_error(422, "job_id is invalid.")
    return value


def require_inspection_query(request: Request) -> SequentialRunInspectionQuerySchema:
    accepted = {"after_sequence", "page_limit"}
    items = request.query_params.multi_items()
    if type(items) is not list or any(key not in accepted for key, _value in items):
        raise_http_error(422, "Agent Run inspection query is invalid.")
    values: dict[str, int] = {}
    for field_name, default, minimum, maximum in (
        ("after_sequence", 0, 0, MAX_SIGNED_64),
        ("page_limit", 256, 1, 256),
    ):
        raw_values = request.query_params.getlist(field_name)
        if not raw_values:
            values[field_name] = default
            continue
        if len(raw_values) != 1 or type(raw_values[0]) is not str:
            raise_http_error(422, "Agent Run inspection query is invalid.")
        raw_value = raw_values[0]
        if (
            not raw_value
            or len(raw_value) > 19
            or not raw_value.isascii()
            or not raw_value.isdecimal()
        ):
            raise_http_error(422, "Agent Run inspection query is invalid.")
        parsed = int(raw_value)
        if not minimum <= parsed <= maximum:
            raise_http_error(422, "Agent Run inspection query is invalid.")
        values[field_name] = parsed
    return validate_body(SequentialRunInspectionQuerySchema, values)


async def parse_bounded_json_object(
    request: Request,
    *,
    maximum: int,
    label: str,
) -> dict[str, object]:
    body = bytearray()
    decoded: str | None = None
    try:
        try:
            async for chunk in request.stream():
                if type(chunk) is not bytes:
                    raise ValueError("request body chunk is invalid.")
                if len(body) + len(chunk) > maximum:
                    raise_http_error(413, f"{label} body is too large.")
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
        except HTTPException:
            raise
        except Exception:
            raise_http_error(400, "Malformed JSON request body.")
        if type(parsed) is not dict:
            raise_http_error(422, f"{label} must be a JSON object.")
        return parsed
    finally:
        decoded = None
        for index in range(len(body)):
            body[index] = 0
        body.clear()


def validate_body[SchemaT: BaseModel](model: type[SchemaT], body: object) -> SchemaT:
    try:
        return model.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(exc),
            headers=NO_STORE_HEADERS,
        ) from None


def preparation_status_code(state: SequentialRunChallengePreparationState) -> int:
    status_code = {
        SequentialRunChallengePreparationState.PREPARED: 201,
        SequentialRunChallengePreparationState.RESOURCE_QUARANTINED: 423,
        SequentialRunChallengePreparationState.APPROVED_EXISTS: 409,
        SequentialRunChallengePreparationState.ACTIVE_LIMIT_REACHED: 409,
        SequentialRunChallengePreparationState.UNAVAILABLE: 503,
        SequentialRunChallengePreparationState.OUTCOME_UNKNOWN: 503,
    }.get(state)
    if status_code is None:
        raise ValueError("sequential challenge preparation state is unavailable.")
    return status_code


def raise_preparation_error(
    state: SequentialRunChallengePreparationState,
    *,
    status_code: int,
) -> NoReturn:
    detail = {
        SequentialRunChallengePreparationState.RESOURCE_QUARANTINED: (
            "Computer resource is quarantined."
        ),
        SequentialRunChallengePreparationState.APPROVED_EXISTS: (
            "An approved sequential agent Run challenge already exists."
        ),
        SequentialRunChallengePreparationState.ACTIVE_LIMIT_REACHED: (
            "Sequential agent Run challenge limit was reached."
        ),
        SequentialRunChallengePreparationState.UNAVAILABLE: (
            "Sequential agent Run challenge preparation is unavailable."
        ),
        SequentialRunChallengePreparationState.OUTCOME_UNKNOWN: (
            "Sequential agent Run challenge outcome is unknown."
        ),
    }.get(state)
    if detail is None:
        raise ValueError("sequential challenge preparation state is unavailable.")
    raise_http_error(status_code, detail)


def approval_decision_status_code(state: SequentialRunApprovalDecisionResultState) -> int:
    status_code = {
        SequentialRunApprovalDecisionResultState.APPROVED: 200,
        SequentialRunApprovalDecisionResultState.DENIED: 200,
        SequentialRunApprovalDecisionResultState.EXPIRED: 410,
        SequentialRunApprovalDecisionResultState.ALREADY_DECIDED: 409,
        SequentialRunApprovalDecisionResultState.UNAVAILABLE: 503,
        SequentialRunApprovalDecisionResultState.OUTCOME_UNKNOWN: 503,
    }.get(state)
    if status_code is None:
        raise ValueError("initial approval decision state is unavailable.")
    return status_code


def operation_query_status_code(state: SequentialComputerOperationApprovalQueryState) -> int:
    status_code = {
        SequentialComputerOperationApprovalQueryState.PENDING: 200,
        SequentialComputerOperationApprovalQueryState.NONE: 200,
        SequentialComputerOperationApprovalQueryState.UNAVAILABLE: 503,
        SequentialComputerOperationApprovalQueryState.OUTCOME_UNKNOWN: 503,
    }.get(state)
    if status_code is None:
        raise ValueError("computer-operation approval query state is unavailable.")
    return status_code


def operation_decision_status_code(
    state: SequentialComputerOperationApprovalDecisionState,
) -> int:
    status_code = {
        SequentialComputerOperationApprovalDecisionState.APPROVED: 200,
        SequentialComputerOperationApprovalDecisionState.DENIED: 200,
        SequentialComputerOperationApprovalDecisionState.EXPIRED: 410,
        SequentialComputerOperationApprovalDecisionState.ALREADY_DECIDED: 409,
        SequentialComputerOperationApprovalDecisionState.UNAVAILABLE: 503,
        SequentialComputerOperationApprovalDecisionState.OUTCOME_UNKNOWN: 503,
    }.get(state)
    if status_code is None:
        raise ValueError("computer-operation approval decision state is unavailable.")
    return status_code


def sequential_command_status_code(state: AgentRunSequentialCommandResultState) -> int:
    status_code = {
        AgentRunSequentialCommandResultState.COMMAND_DENIED: 422,
        AgentRunSequentialCommandResultState.UNAVAILABLE: 503,
        AgentRunSequentialCommandResultState.CHALLENGE_REQUIRED: 409,
        AgentRunSequentialCommandResultState.CHALLENGE_EXPIRED: 410,
        AgentRunSequentialCommandResultState.APPROVAL_DENIED: 403,
        AgentRunSequentialCommandResultState.DUPLICATE_IN_PROGRESS: 202,
        AgentRunSequentialCommandResultState.DUPLICATE_COMPLETED: 200,
        AgentRunSequentialCommandResultState.DUPLICATE_FAILED: 200,
        AgentRunSequentialCommandResultState.IDEMPOTENCY_CONFLICT: 409,
        AgentRunSequentialCommandResultState.ALREADY_RUNNING: 409,
        AgentRunSequentialCommandResultState.CANCELLATION_IN_PROGRESS: 409,
        AgentRunSequentialCommandResultState.REVISION_CONFLICT: 409,
        AgentRunSequentialCommandResultState.ALREADY_TERMINAL: 409,
        AgentRunSequentialCommandResultState.CANCELLED: 200,
        AgentRunSequentialCommandResultState.FAILED: 200,
        AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN: 503,
        AgentRunSequentialCommandResultState.SUCCEEDED: 200,
    }.get(state)
    if status_code is None:
        raise ValueError("sequential command result state is unavailable.")
    return status_code


def require_inspection_correlation(
    projection: ProfileAwareAgentRunInspectionProjection,
    *,
    response: ProfileAwareAgentRunInspectionResponse,
    job_id: str,
) -> None:
    if projection.profile_kind is ProfileAwareAgentRunInspectionKind.SEQUENTIAL:
        if projection.execution_profile != AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE:
            raise TypeError
        record = response.record
        if record is not None and record.get("job_id") != job_id:
            raise TypeError
        return
    if projection.execution_profile is not None or response.job_id != job_id:
        raise TypeError


def no_store_json(model: BaseModel, *, status_code: int) -> JSONResponse:
    response = JSONResponse(
        status_code=status_code,
        content=model.model_dump(mode="json"),
        headers=NO_STORE_HEADERS,
    )
    if len(response.body) > MAX_HTTP_RESPONSE_BYTES:
        raise_http_error(503, "Sequential agent Run response is unavailable.")
    return response


def _parse_signed_64_bit_integer(token: str) -> int:
    if type(token) is not str or not token or len(token) > 20:
        raise _RejectedJsonNumber
    negative = token.startswith("-")
    digits = token[1:] if negative else token
    if not digits or not digits.isascii() or not digits.isdecimal():
        raise _RejectedJsonNumber
    value = int(token)
    if not -(1 << 63) <= value <= MAX_SIGNED_64:
        raise _RejectedJsonNumber
    return value


class _RejectedJsonNumber(ValueError):
    pass


def _reject_json_number(_value: str) -> NoReturn:
    raise _RejectedJsonNumber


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
        if type(authority) is not LocalHttpCommandAuthorityDecision:
            raise TypeError
        allowed = authority.allowed
        reason = authority.reason
        authority_scope = authority.authority_scope
    except Exception:
        raise_http_error(503, "Local HTTP command authority verifier is unavailable.")
    if not allowed:
        raise_http_error(401, reason)
    if authority_scope is None:
        raise_http_error(503, "Local HTTP command authority scope was not configured.")
    return authority_scope


def require_composition_options_query(
    request: Request,
) -> tuple[str, tuple[tuple[str, str, str], ...]]:
    items = request.query_params.multi_items()
    without_memory = ("agent_provider_id",)
    with_memory = (
        "agent_provider_id",
        "memory_recall_provider_id",
        "memory_observe_provider_id",
        "memory_scope_id",
    )
    if type(items) is not list or tuple(name for name, _value in items) not in {
        without_memory,
        with_memory,
    }:
        raise_http_error(422, "Sequential composition-options query is invalid.")
    if any(type(value) is not str for _name, value in items):
        raise_http_error(422, "Sequential composition-options query is invalid.")

    agent_provider_id = _composition_query_identifier("agent_provider_id", items[0][1])
    if len(items) == 1:
        return agent_provider_id, ()

    memory_recall_provider_id = _composition_query_identifier(
        "memory_recall_provider_id",
        items[1][1],
    )
    memory_observe_provider_id = _composition_query_identifier(
        "memory_observe_provider_id",
        items[2][1],
    )
    try:
        memory_scope_id = validate_memory_scope_id(
            require_unpadded_request_string(
                "memory_scope_id",
                items[3][1],
                headers=NO_STORE_HEADERS,
            )
        )
    except HTTPException:
        raise
    except Exception:
        raise_http_error(422, "memory_scope_id is invalid.")
    return agent_provider_id, (
        (
            memory_recall_provider_id,
            memory_observe_provider_id,
            memory_scope_id,
        ),
    )


def _composition_query_identifier(field_name: str, value: str) -> str:
    exact = require_unpadded_request_string(
        field_name,
        value,
        headers=NO_STORE_HEADERS,
    )
    try:
        encoded = exact.encode("utf-8")
    except UnicodeEncodeError:
        raise_http_error(422, f"{field_name} is invalid.")
    if not 1 <= len(encoded) <= _AGENT_PROVIDER_ID_MAX_BYTES or "\x00" in exact:
        raise_http_error(422, f"{field_name} is invalid.")
    return exact


def require_endpoint(services: HttpServices) -> SequentialAgentRunsHttpEndpoint:
    endpoint = services.sequential_agent_runs_http_endpoint
    if endpoint is None:
        raise_http_error(503, "Sequential agent Run HTTP endpoint was not configured.")
    return endpoint


def raise_http_error(status_code: int, detail: str) -> NoReturn:
    raise HTTPException(
        status_code=status_code,
        detail=detail,
        headers=NO_STORE_HEADERS,
    )


__all__ = ("router",)

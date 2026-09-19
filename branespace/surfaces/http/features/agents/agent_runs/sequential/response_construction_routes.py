"""Private selected-v2 HTTP route handlers."""

from __future__ import annotations

from typing import NoReturn
from uuid import RFC_4122, UUID

from fastapi import HTTPException
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ValidationError

from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionResultState,
)
from branespace.surfaces.http.features.agents.agent_runs.sequential.contracts import (
    SequentialAgentRunsHttpEndpoint,
    SequentialRunResponseConstructionChallengePreparationProjection,
    SequentialRunResponseConstructionChallengePreparationState,
)
from branespace.surfaces.http.features.agents.agent_runs.sequential.response_construction_schemas import (
    SequentialRunResponseConstructionInitialApprovalHttpRequestSchema,
    SequentialRunResponseConstructionPrepareRequestSchema,
    SequentialRunResponseConstructionPrepareResultResponse,
    SequentialRunResponseConstructionStartRequestSchema,
)
from branespace.surfaces.http.features.agents.agent_runs.sequential.schema_primitives import (
    MAX_HTTP_RESPONSE_BYTES,
)
from branespace.surfaces.http.features.agents.agent_runs.sequential.schemas import (
    SequentialRunInitialApprovalDecisionResultResponse,
)
from branespace.surfaces.http.transport.request_validation import (
    sanitized_validation_errors,
)

_NO_STORE_HEADERS = {"Cache-Control": "no-store"}


async def _post_response_construction_challenge(
    *,
    body: dict[str, object],
    authority_scope: str,
    shell_origin: str | None,
    endpoint: SequentialAgentRunsHttpEndpoint,
) -> JSONResponse:
    error_status_code = 503
    error_detail: object = (
        "Sequential agent Run response-construction challenge preparation is unavailable."
    )
    prepare_request = None
    projection = None
    result = None
    plan = None
    response = None
    status_code = None
    try:
        prepare_request = _validate_body(
            SequentialRunResponseConstructionPrepareRequestSchema,
            body,
        )
        _require_prepare_presenter_cross_product(
            prepare_request,
            shell_origin=shell_origin,
        )
        projection = await endpoint.prepare_response_construction_challenge(
            authority_scope=authority_scope,
            shell_origin=shell_origin,
            prepare_request_payload=prepare_request.to_payload(),
        )
        if type(projection) is not SequentialRunResponseConstructionChallengePreparationProjection:
            raise TypeError
        status_code = _preparation_status_code(projection.state)
        if (
            projection.state
            is not SequentialRunResponseConstructionChallengePreparationState.PREPARED
        ):
            _raise_preparation_error(
                projection.state,
                status_code=status_code,
            )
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
        response = SequentialRunResponseConstructionPrepareResultResponse.from_domain(result)
    except HTTPException as error:
        error_status_code = error.status_code
        error_detail = error.detail
    except Exception:
        pass
    else:
        return _no_store_json(response, status_code=status_code)

    body = None
    authority_scope = None
    shell_origin = None
    endpoint = None
    prepare_request = None
    projection = None
    result = None
    plan = None
    response = None
    status_code = None
    raise HTTPException(
        status_code=error_status_code,
        detail=error_detail,
        headers=_NO_STORE_HEADERS,
    ) from None


async def _post_response_construction_initial_approval_decision(
    *,
    body: dict[str, object],
    authority_scope: str,
    shell_origin: str,
    challenge_id: str,
    endpoint: SequentialAgentRunsHttpEndpoint,
) -> JSONResponse:
    error_status_code = 503
    error_detail: object = (
        "Sequential agent Run response-construction initial approval is unavailable."
    )
    decision = None
    exact_challenge_id = None
    proof = None
    result = None
    response = None
    status_code = None
    try:
        decision = _validate_body(
            SequentialRunResponseConstructionInitialApprovalHttpRequestSchema,
            body,
        )
        exact_challenge_id = _require_canonical_uuid("challenge_id", challenge_id)
        proof = decision.presenter_proof
        if (
            decision.challenge_packet.challenge_id != exact_challenge_id
            or proof.shell_origin != shell_origin
            or proof.authority_scope != authority_scope
        ):
            _raise_http_error(
                422,
                "Initial approval decision does not match its request path.",
            )
        result = await endpoint.decide_response_construction_initial_approval(
            authority_scope=authority_scope,
            shell_origin=shell_origin,
            challenge_id=exact_challenge_id,
            decision_payload=decision.to_payload(),
        )
        response = SequentialRunInitialApprovalDecisionResultResponse.from_domain(result)
        if response.challenge_id != exact_challenge_id:
            raise TypeError
        status_code = _approval_decision_status_code(result.state)
    except HTTPException as error:
        error_status_code = error.status_code
        error_detail = error.detail
    except Exception:
        pass
    else:
        return _no_store_json(response, status_code=status_code)

    body = None
    authority_scope = None
    shell_origin = None
    challenge_id = None
    endpoint = None
    decision = None
    exact_challenge_id = None
    proof = None
    result = None
    response = None
    status_code = None
    raise HTTPException(
        status_code=error_status_code,
        detail=error_detail,
        headers=_NO_STORE_HEADERS,
    ) from None


async def _post_response_construction_start(
    *,
    body: dict[str, object],
    authority_scope: str,
    idempotency_key: str,
    endpoint: SequentialAgentRunsHttpEndpoint,
) -> Response:
    error_status_code = 503
    error_detail: object = "Sequential agent Run response construction is unavailable."
    packet = None
    handoff = None
    transport = None
    try:
        packet = _validate_body(SequentialRunResponseConstructionStartRequestSchema, body)
        handoff = await endpoint.start_response_construction(
            authority_scope=authority_scope,
            idempotency_key=idempotency_key,
            challenge_packet_payload=packet.to_payload(),
        )
        transport = handoff.take()
        handoff = None
        if (
            type(transport.status_code) is not int
            or not 100 <= transport.status_code <= 599
            or type(transport.body) is not bytes
            or len(transport.body) > MAX_HTTP_RESPONSE_BYTES
            or transport.content_type != "application/json"
            or transport.cache_control != "no-store"
        ):
            raise TypeError
        return Response(
            content=transport.body,
            status_code=transport.status_code,
            headers={
                "Content-Type": transport.content_type,
                "Cache-Control": transport.cache_control,
            },
        )
    except HTTPException as error:
        error_status_code = error.status_code
        error_detail = error.detail
    except Exception:
        pass

    body = None
    authority_scope = None
    idempotency_key = None
    endpoint = None
    packet = None
    handoff = None
    transport = None
    raise HTTPException(
        status_code=error_status_code,
        detail=error_detail,
        headers=_NO_STORE_HEADERS,
    ) from None


def _require_prepare_presenter_cross_product(
    prepare_request: SequentialRunResponseConstructionPrepareRequestSchema,
    *,
    shell_origin: str | None,
) -> None:
    presenter_session_id = prepare_request.presenter_session_id
    if presenter_session_id is None:
        if any(
            predicate.approval_requirement != "run_delegated"
            for predicate in prepare_request.computer_predicates
        ):
            _raise_http_error(
                422,
                "A null presenter session requires only Run-delegated predicates.",
            )
        return
    if shell_origin is None:
        _raise_http_error(401, "Exactly one trusted Web Shell Origin header is required.")


def _require_canonical_uuid(field_name: str, value: object) -> str:
    if type(value) is not str:
        _raise_http_error(422, f"{field_name} must be a canonical UUID.")
    try:
        parsed = UUID(value)
    except ValueError:
        _raise_http_error(422, f"{field_name} must be a canonical UUID.")
    if parsed.variant != RFC_4122 or str(parsed) != value:
        _raise_http_error(422, f"{field_name} must be a canonical UUID.")
    return value


def _validate_body[SchemaT: BaseModel](model: type[SchemaT], body: object) -> SchemaT:
    try:
        return model.model_validate(body)
    except ValidationError as error:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(error),
            headers=_NO_STORE_HEADERS,
        ) from None


def _preparation_status_code(
    state: SequentialRunResponseConstructionChallengePreparationState,
) -> int:
    status_code = {
        SequentialRunResponseConstructionChallengePreparationState.PREPARED: 201,
        SequentialRunResponseConstructionChallengePreparationState.CLEANUP_REQUIRED: 503,
        SequentialRunResponseConstructionChallengePreparationState.RESOURCE_QUARANTINED: 423,
        SequentialRunResponseConstructionChallengePreparationState.APPROVED_EXISTS: 409,
        SequentialRunResponseConstructionChallengePreparationState.ACTIVE_LIMIT_REACHED: 409,
        SequentialRunResponseConstructionChallengePreparationState.UNAVAILABLE: 503,
        SequentialRunResponseConstructionChallengePreparationState.OUTCOME_UNKNOWN: 503,
    }.get(state)
    if status_code is None:
        raise ValueError("response-construction challenge preparation state is unavailable.")
    return status_code


def _raise_preparation_error(
    state: SequentialRunResponseConstructionChallengePreparationState,
    *,
    status_code: int,
) -> NoReturn:
    detail = {
        SequentialRunResponseConstructionChallengePreparationState.CLEANUP_REQUIRED: (
            "Sequential agent Run response-construction cleanup is required."
        ),
        SequentialRunResponseConstructionChallengePreparationState.RESOURCE_QUARANTINED: (
            "Computer resource is quarantined."
        ),
        SequentialRunResponseConstructionChallengePreparationState.APPROVED_EXISTS: (
            "An approved sequential agent Run challenge already exists."
        ),
        SequentialRunResponseConstructionChallengePreparationState.ACTIVE_LIMIT_REACHED: (
            "Sequential agent Run challenge limit was reached."
        ),
        SequentialRunResponseConstructionChallengePreparationState.UNAVAILABLE: (
            "Sequential agent Run response-construction challenge preparation is unavailable."
        ),
        SequentialRunResponseConstructionChallengePreparationState.OUTCOME_UNKNOWN: (
            "Sequential agent Run response-construction challenge outcome is unknown."
        ),
    }.get(state)
    if detail is None:
        raise ValueError("response-construction challenge preparation state is unavailable.")
    _raise_http_error(status_code, detail)


def _approval_decision_status_code(state: SequentialRunApprovalDecisionResultState) -> int:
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


def _no_store_json(model: BaseModel, *, status_code: int) -> JSONResponse:
    response = JSONResponse(
        status_code=status_code,
        content=model.model_dump(mode="json", exclude_unset=True),
        headers=_NO_STORE_HEADERS,
    )
    if len(response.body) > MAX_HTTP_RESPONSE_BYTES:
        _raise_http_error(503, "Sequential agent Run response is unavailable.")
    return response


def _raise_http_error(status_code: int, detail: str) -> NoReturn:
    raise HTTPException(
        status_code=status_code,
        detail=detail,
        headers=_NO_STORE_HEADERS,
    )


__all__ = ()

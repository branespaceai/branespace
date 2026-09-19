"""Authenticated read projections, without a public generic tool invocation."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.agents.agent_runs.function_tools.schemas import (
    FunctionToolRunInspectionResponse,
    FunctionToolTurnReceiptPageResponse,
)
from branespace.surfaces.http.features.agents.agent_runs.sequential.routes import (
    NO_STORE_HEADERS,
    raise_http_error,
    require_authority,
    require_inspection_query,
)

router = APIRouter(tags=["agent-tools"])


@router.get(
    "/api/v1/agent-runs/{job_id}/function-tool-inspection",
    response_model=FunctionToolRunInspectionResponse,
)
async def function_tool_run_inspection(
    job_id: str,
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
):
    require_authority(services, authorization)
    _require_id(job_id)
    query = require_inspection_query(request)
    endpoint = _endpoint(services)
    try:
        projection = await run_in_threadpool(
            endpoint.inspect_run,
            job_id=job_id,
            after_sequence=query.after_sequence,
            page_limit=query.page_limit,
        )
        response = (
            None
            if projection is None
            else FunctionToolRunInspectionResponse.model_validate(to_json_compatible(projection))
        )
        if response is not None and response.record is not None:
            record = response.record
            if (
                record.job_id != job_id
                or len(record.moves.items) > query.page_limit
                or any(item.sequence <= query.after_sequence for item in record.moves.items)
            ):
                raise ValueError
    except Exception:
        raise_http_error(503, "Function-tool Run inspection is unavailable.")
    if response is None:
        raise_http_error(404, "Agent Run was not found.")
    status = 503 if response.classification in {"unavailable", "structural_invalid"} else 200
    return _json(response, status=status)


@router.get(
    "/api/v1/agent-sessions/{session_id}/turns/{turn_id}/tool-receipts",
    response_model=FunctionToolTurnReceiptPageResponse,
)
async def function_tool_turn_receipts(
    session_id: str,
    turn_id: str,
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
):
    require_authority(services, authorization)
    _require_id(session_id)
    _require_id(turn_id)
    query = require_inspection_query(request)
    endpoint = _endpoint(services)
    try:
        projection = await run_in_threadpool(
            endpoint.turn_receipts,
            session_id=session_id,
            turn_id=turn_id,
            after_sequence=query.after_sequence,
            page_limit=query.page_limit,
        )
        response = (
            None
            if projection is None
            else FunctionToolTurnReceiptPageResponse.model_validate(to_json_compatible(projection))
        )
        if response is not None and (
            response.session_id != session_id
            or response.turn_id != turn_id
            or len(response.items) > query.page_limit
            or any(item.sequence <= query.after_sequence for item in response.items)
        ):
            raise ValueError
    except Exception:
        raise_http_error(503, "Function-tool turn receipts are unavailable.")
    if response is None:
        raise_http_error(404, "Conversation turn was not found in this session.")
    return _json(response, status=200)


def _require_id(value):
    try:
        require_correlation_id(value)
    except ValueError:
        raise_http_error(422, "Inspection identity is invalid.")


def _endpoint(services):
    endpoint = services.function_tool_inspection_endpoint
    if endpoint is None:
        raise_http_error(503, "Function-tool inspection is unavailable.")
    return endpoint


def _json(response, *, status):
    try:
        value = response.model_dump(mode="json")
        if len(canonical_json_bytes(value)) > 8 * 1024 * 1024:
            raise ValueError
        return JSONResponse(value, status_code=status, headers=NO_STORE_HEADERS)
    except Exception:
        raise_http_error(503, "Function-tool inspection response is unavailable.")

"""Closed enrolled-origin execution messages, separate from human API login."""

from fastapi import APIRouter, HTTPException, Request
from starlette.responses import JSONResponse

from branespace.kernel.ports.governance.managed_access import (
    MANAGED_CONTEXTUAL_EXECUTION_CONTRACT,
    MAX_MANAGED_CONTEXTUAL_EXCHANGE_BYTES,
)
from branespace.surfaces.http.features.governance.managed_access.routes import (
    NO_STORE,
    _authority,
    _error,
    _invoke,
    _query,
)
from branespace.surfaces.http.transport.request_validation import parse_bounded_json_body

router = APIRouter(prefix="/api/managed/v1/execution", tags=["managed-origin-execution"])


@router.post("/node/proof")
async def node_proof(request: Request) -> JSONResponse:
    return await _message(request, "node_proof")


@router.post("/turns")
async def submit(request: Request) -> JSONResponse:
    return await _message(request, "submit")


@router.post("/model/start")
async def model_start(request: Request) -> JSONResponse:
    return await _message(request, "begin_model", secondary_evidence=True)


@router.post("/model/evidence")
async def model_evidence(request: Request) -> JSONResponse:
    return await _message(request, "model_evidence")


@router.post("/complete")
async def complete(request: Request) -> JSONResponse:
    return await _message(request, "complete")


async def _message(request, method, *, secondary_evidence=False):
    _query(request, set())
    authority = _authority(request)
    # A node proof has a fixed canonical size; OIDC tokens are never accepted by
    # the execution endpoint's credential parser.
    if len(authority["authorization"]) != 91:
        _error("authentication_required")
    evidence = request.headers.getlist("Branespace-Evidence-Authorization")
    if secondary_evidence:
        if len(evidence) != 1 or len(evidence[0]) != 91:
            _error("authentication_required")
        authority["evidence_authorization"] = evidence[0]
    elif evidence:
        _error("invalid_request")
    endpoint = request.app.state.managed_execution_endpoint
    contextual_body = authority["contract"] == MANAGED_CONTEXTUAL_EXECUTION_CONTRACT and method in (
        "begin_model",
        "model_evidence",
    )
    jobs = request.headers.getlist("Branespace-Job")
    if contextual_body:
        if len(jobs) != 1 or len(jobs[0]) != 36:
            _error("invalid_request")
        await _invoke(
            endpoint.check_contextual_body, job_id=jobs[0], operation_kind=method, **authority
        )
    elif jobs:
        _error("invalid_request")
    try:
        payload = await parse_bounded_json_body(
            request,
            maximum_bytes=MAX_MANAGED_CONTEXTUAL_EXCHANGE_BYTES if contextual_body else 262_144,
            reject_duplicate_keys=True,
            headers=NO_STORE,
        )
    except HTTPException as exc:
        raise HTTPException(exc.status_code, "invalid_request", headers=NO_STORE) from None
    if contextual_body and (type(payload) is not dict or payload.get("job_id") != jobs[0]):
        _error("invalid_request")
    value = await _invoke(getattr(endpoint, method), payload=payload, **authority)
    return JSONResponse(value, headers=NO_STORE)

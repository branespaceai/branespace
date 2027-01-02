"""Authenticated conversation submission and exact signed Run/tool consent."""

from __future__ import annotations

import asyncio
import re
import time
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.application.update_admission import (
    update_continuation,
    update_observation,
)
from branespace.surfaces.http.features.agents.agent_runs.sequential.routes import (
    NO_STORE_HEADERS,
    raise_http_error,
    require_authority,
)
from branespace.surfaces.http.features.agents.agent_runs.sequential.schema_primitives import (
    StrictSchema,
)
from branespace.surfaces.http.transport.request_validation import parse_bounded_json_body
from branespace.surfaces.http.transport.trusted_shell_headers import (
    require_exact_presenter_session_id,
    require_shell_origin,
)

from .artifact_approval_schemas import (
    ComputerArtifactApprovalResponse,
    ComputerArtifactDecisionRequest,
    ComputerArtifactDecisionResponse,
)
from .contracts import AgentSessionEndpointSkillRejected
from .function_tool_contracts import (
    AppHistoryReviewNeeded,
    FunctionToolWebEndpointConflict,
    FunctionToolWebEndpointOutcomeUnknown,
    FunctionToolWebEndpointStorageBusy,
    FunctionToolWebEndpointToolsChanged,
    FunctionToolWebEndpointUnavailable,
    WorkspaceConversationUnavailable,
    WorkspaceProfileUnavailable,
    WorkspaceReviewStorageUnavailable,
)
from .function_tool_schemas import (
    FunctionToolApprovalQuery,
    FunctionToolApprovalResponse,
    FunctionToolInitialDecisionRequest,
    FunctionToolInitialDecisionResponse,
    FunctionToolInitialQuery,
    FunctionToolInitialResponse,
    FunctionToolOperationDecisionRequest,
    FunctionToolOperationDecisionResponse,
    FunctionToolPresenterResponse,
    FunctionToolPresenterRetirementResponse,
    FunctionToolSubmissionReceiptResponse,
    InteractiveFunctionToolTurnSubmitRequest,
    RememberedToolConsentPage,
    RememberedToolConsentQuery,
    RememberedToolConsentResponse,
    RememberedToolConsentRevoke,
)
from .routes import require_exact_idempotency_key
from .schemas import AgentSessionTurnSubmissionResponse

router = APIRouter(tags=["agent-tools"])


async def _controls(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    origin: Annotated[list[str] | None, Header(alias="Origin")] = None,
    presenter: Annotated[list[str] | None, Header(alias="Branespace-Presenter-Session-Id")] = None,
):
    authority = require_authority(services, authorization)
    shell_origin = require_shell_origin(origin, required=request.method != "GET")
    presenter_id = require_exact_presenter_session_id(presenter)
    endpoint = services.function_tool_web_endpoint
    if endpoint is None:
        raise_http_error(503, "Function-tool Web controls are unavailable.")
    surface = await _call(
        endpoint.require_surface,
        authority_scope=authority,
        shell_origin=shell_origin,
        presenter_session_id=presenter_id,
    )
    return services, endpoint, surface


type Controls = Annotated[tuple, Depends(_controls)]


@router.post("/api/v1/workspace-documents/conversation")
async def open_workspace_conversation(request: Request, controls: Controls):
    from .app_document_schemas import Window

    _, endpoint, surface = controls
    body = await _body(request, Window, maximum=4096)
    result = await _call(
        endpoint.open_workspace_conversation, document=body.document.model_dump(), **surface
    )
    return JSONResponse(result, headers=NO_STORE_HEADERS)


@router.post("/api/v1/agent-sessions/{session_id}/workspace-document/{action}")
async def workspace_document(session_id: str, action: str, request: Request, controls: Controls):
    from starlette.responses import JSONResponse

    from .app_document_schemas import ACTIONS

    _, endpoint, surface = controls
    _id(session_id)
    if action not in ACTIONS:
        raise_http_error(404, "Unknown workspace action.")
    data = await _body(request, ACTIONS[action], maximum=100_000 if action == "reply" else 4096)
    result = await _call(
        endpoint.workspace_document,
        session_id=session_id,
        action=action,
        data=data.model_dump(exclude_unset=True),
        **surface,
    )
    return JSONResponse(result, headers=NO_STORE_HEADERS)


@router.get("/api/v1/agent-tools/remembered-approvals", response_model=RememberedToolConsentPage)
async def list_remembered_tool_approvals(request: Request, controls: Controls):
    _, endpoint, surface = controls
    await _no_body(request)
    query = _query(request, RememberedToolConsentQuery)
    result = await _call(endpoint.remembered_consents, **surface, **query.model_dump())
    return _json(_response(RememberedToolConsentPage, result))


@router.post(
    "/api/v1/agent-tools/remembered-approvals/{consent_id}/revoke",
    response_model=RememberedToolConsentResponse,
)
async def revoke_remembered_tool_approval(consent_id: str, request: Request, controls: Controls):
    _, endpoint, surface = controls
    _id(consent_id)
    _no_query(request)
    body = await _body(request, RememberedToolConsentRevoke, maximum=4096)
    result = await _call(
        endpoint.revoke_remembered_consent, **surface, consent_id=consent_id, **body.model_dump()
    )
    return _json(_response(RememberedToolConsentResponse, result))


@router.post(
    "/api/v1/agent-sessions/{session_id}/function-tool-turns",
    response_model=AgentSessionTurnSubmissionResponse,
)
async def submit_function_tool_turn(session_id: str, request: Request, controls: Controls):
    services, endpoint, surface = controls
    _id(session_id)
    key = _key(request, services)
    body = await _body(request, InteractiveFunctionToolTurnSubmitRequest, maximum=2_000_000)
    projection = await _call(
        endpoint.submit,
        **surface,
        session_id=session_id,
        preset_id=body.preset_id,
        **({"app_document_grant": body.app_document_grant} if body.app_document_grant else {}),
        expected_revision=body.expected_revision,
        text_blocks=tuple(block.text for block in body.goal),
        attachments=tuple(item.model_dump() for item in body.attachments),
        attachment_egress_confirmed=body.attachment_egress_confirmed,
        computer_allowance=body.computer_allowance,
        delegation_lifetime_seconds=body.delegation_lifetime_seconds,
        read_requests=[entry.model_dump() for entry in body.read_requests],
        **(
            {"response_construction": body.response_construction.model_dump()}
            if body.response_construction is not None
            else {}
        ),
        idempotency_key=key,
    )
    try:
        response = AgentSessionTurnSubmissionResponse.from_projection(projection)
        if response.turn.session_id != session_id:
            raise ValueError
    except Exception:
        _response_unavailable()

    return _json(response, status=202)


@router.get(
    "/api/v1/agent-sessions/{session_id}/function-tool-turns/submission",
    response_model=FunctionToolSubmissionReceiptResponse,
)
async def read_function_tool_submission(session_id: str, request: Request, controls: Controls):
    services, endpoint, surface = controls
    _id(session_id)
    _no_query(request)
    await _no_body(request)
    projection = await _call(
        endpoint.read_submission,
        **surface,
        session_id=session_id,
        idempotency_key=require_exact_idempotency_key(
            services,
            request.headers.getlist("Idempotency-Key") or None,
            pending_input_receipt=True,
        ),
    )
    try:
        submitted = (
            None
            if projection is None
            else AgentSessionTurnSubmissionResponse.from_projection(projection)
        )
        if submitted is not None and submitted.turn.session_id != session_id:
            raise ValueError
        response = FunctionToolSubmissionReceiptResponse(
            state="pending" if submitted is None else "accepted", submission=submitted
        )
    except Exception:
        _response_unavailable()
    return _json(response)


@router.get(
    "/api/v1/agent-sessions/{session_id}/function-tool-turns/{turn_id}/initial-consent",
    response_model=FunctionToolInitialResponse,
)
@update_observation
async def initial_function_tool_consent(
    session_id: str, turn_id: str, request: Request, controls: Controls
):
    _, endpoint, surface = controls
    _id(session_id)
    _id(turn_id)
    await _no_body(request)
    query = _query(request, FunctionToolInitialQuery)
    response = await _observe(
        request,
        endpoint.initial,
        subscribe=endpoint.subscribe_observation,
        observation="initial",
        schema=FunctionToolInitialResponse,
        revision_field="revision",
        terminal_states=("finished", "unavailable", "outcome_unknown"),
        **surface,
        session_id=session_id,
        turn_id=turn_id,
        **query.model_dump(),
    )
    if response.session_id != session_id or response.turn_id != turn_id:
        _response_unavailable()
    return _json(response)


@router.post(
    "/api/v1/agent-sessions/{session_id}/function-tool-turns/{turn_id}/initial-consent/{challenge_id}/{decision}",
    response_model=FunctionToolInitialDecisionResponse,
)
@update_continuation
async def decide_initial_function_tool_consent(
    session_id: str,
    turn_id: str,
    challenge_id: str,
    decision: str,
    request: Request,
    controls: Controls,
):
    services, endpoint, surface = controls
    for identity in (session_id, turn_id, challenge_id):
        _id(identity)
    _decision(decision)
    key = _key(request, services)
    body = await _body(request, FunctionToolInitialDecisionRequest, maximum=4_194_304)
    if body.presenter_proof.decision != decision or body.presenter_proof.target_id != challenge_id:
        raise_http_error(422, "The initial proof does not match the requested decision.")
    projection = await _call(
        endpoint.decide_initial,
        **surface,
        session_id=session_id,
        turn_id=turn_id,
        challenge_id=challenge_id,
        decision=decision,
        idempotency_key=key,
        **body.model_dump(mode="json"),
    )
    response = _response(FunctionToolInitialDecisionResponse, projection)
    if response.challenge_id != challenge_id:
        _response_unavailable()
    return _json(response)


@router.post(
    "/api/v1/agent-runs/{job_id}/function-tool-operation-approval/presenter-session",
    response_model=FunctionToolPresenterResponse,
)
@update_continuation
async def function_tool_presenter_session(job_id: str, request: Request, controls: Controls):
    _, endpoint, surface = controls
    _id(job_id)
    await _body(request, StrictSchema, maximum=1024)
    projection = await _call(endpoint.tool_session, **surface, job_id=job_id)
    response = _response(FunctionToolPresenterResponse, projection)
    if (
        response.job_id != job_id
        or response.session.job_id != job_id
        or response.session.shell_origin != surface["shell_origin"]
        or response.session.authority_scope != surface["authority_scope"]
    ):
        _response_unavailable()
    return _json(response)


@router.delete(
    "/api/v1/agent-runs/{job_id}/function-tool-operation-approval/presenter-session/{tool_presenter_session_id}",
    response_model=FunctionToolPresenterRetirementResponse,
)
@update_continuation
async def retire_function_tool_presenter_session(
    job_id: str, tool_presenter_session_id: str, request: Request, controls: Controls
):
    _, endpoint, surface = controls
    _id(job_id)
    _id(tool_presenter_session_id)
    _no_query(request)
    await _no_body(request)
    projection = await _call(
        endpoint.retire_tool_session,
        **surface,
        job_id=job_id,
        tool_presenter_session_id=tool_presenter_session_id,
    )
    response = _response(FunctionToolPresenterRetirementResponse, projection)
    if response.job_id != job_id or response.presenter_session_id != tool_presenter_session_id:
        _response_unavailable()
    return _json(response)


@router.get(
    "/api/v1/agent-runs/{job_id}/function-tool-operation-approval",
    response_model=FunctionToolApprovalResponse,
)
@update_observation
async def function_tool_operation_approval(job_id: str, request: Request, controls: Controls):
    _, endpoint, surface = controls
    _id(job_id)
    await _no_body(request)
    query = _query(request, FunctionToolApprovalQuery)
    response = await _observe(
        request,
        endpoint.tool_approval,
        subscribe=endpoint.subscribe_observation,
        observation="tool",
        schema=FunctionToolApprovalResponse,
        **surface,
        job_id=job_id,
        **query.model_dump(),
    )
    if (
        response.job_id != job_id
        or response.presenter_session_id != query.tool_presenter_session_id
    ):
        _response_unavailable()
    accept = request.headers.get("accept")
    if accept != "application/json; profile=conversation-domain-approval":
        hidden = {"conversation_connection"}
        if accept != "application/json; profile=request-domain-approval":
            hidden.add("request_connection")
            if accept != "application/json; profile=request-approval":
                hidden.add("request")
        response = response.model_copy(
            update={
                "remember_scopes": [
                    scope for scope in response.remember_scopes if scope not in hidden
                ]
            }
        )
    return _json(response)


@router.post(
    "/api/v1/agent-runs/{job_id}/function-tool-operation-approval/{approval_id}/{decision}",
    response_model=FunctionToolOperationDecisionResponse,
)
@update_continuation
async def decide_function_tool_operation(
    job_id: str, approval_id: str, decision: str, request: Request, controls: Controls
):
    services, endpoint, surface = controls
    _id(job_id)
    _id(approval_id)
    _decision(decision)
    key = _key(request, services)
    body = await _body(request, FunctionToolOperationDecisionRequest, maximum=16_384)
    if body.presenter_proof.decision != decision or body.presenter_proof.approval_id != approval_id:
        raise_http_error(422, "The operation proof does not match the requested decision.")
    projection = await _call(
        endpoint.decide_tool,
        **surface,
        job_id=job_id,
        approval_id=approval_id,
        decision=decision,
        idempotency_key=key,
        **body.model_dump(mode="json"),
    )
    response = _response(FunctionToolOperationDecisionResponse, projection)
    if response.approval_id != approval_id:
        _response_unavailable()
    return _json(response)


@router.get(
    "/api/v1/agent-runs/{job_id}/computer-artifact-approval",
    response_model=ComputerArtifactApprovalResponse,
)
@update_observation
async def computer_artifact_approval(job_id: str, request: Request, controls: Controls):
    _, endpoint, surface = controls
    _id(job_id)
    await _no_body(request)
    query = _query(request, FunctionToolApprovalQuery)
    response = await _observe(
        request,
        endpoint.artifact_approval,
        subscribe=endpoint.subscribe_observation,
        observation="artifact",
        schema=ComputerArtifactApprovalResponse,
        **surface,
        job_id=job_id,
        **query.model_dump(),
    )
    if (
        response.job_id != job_id
        or response.presenter_session_id != query.tool_presenter_session_id
    ):
        _response_unavailable()
    return _json(response)


@router.post(
    "/api/v1/agent-runs/{job_id}/computer-artifact-approvals/{approval_id}/decisions",
    response_model=ComputerArtifactDecisionResponse,
)
@update_continuation
async def decide_computer_artifact(
    job_id: str, approval_id: str, request: Request, controls: Controls
):
    services, endpoint, surface = controls
    _id(job_id)
    _id(approval_id)
    key = _key(request, services)
    body = await _body(request, ComputerArtifactDecisionRequest, maximum=16_384)
    if body.presenter_proof.approval_id != approval_id:
        raise_http_error(422, "The artifact proof does not match the requested approval.")
    result = await _call(
        endpoint.decide_artifact,
        **surface,
        job_id=job_id,
        approval_id=approval_id,
        idempotency_key=key,
        **body.model_dump(mode="json"),
    )
    response = _response(ComputerArtifactDecisionResponse, result)
    if response.approval_id != approval_id or response.job_id != job_id:
        _response_unavailable()
    return _json(response)


async def _observe(
    request,
    operation,
    *,
    schema,
    subscribe,
    observation,
    after_revision,
    wait_ms,
    revision_field="approval_revision",
    terminal_states=("closed",),
    **inputs,
):
    """Wait only in the HTTP task; each snapshot retains exact owner authority.

    These GET bodies have already been consumed. Disconnect or cancellation
    ends observation, never an approval decision or the underlying Run.
    """
    deadline = time.monotonic() + wait_ms / 1000
    disconnected = asyncio.create_task(_wait_for_disconnect(request))
    changed, loop = asyncio.Event(), asyncio.get_running_loop()
    remove, waiting = None, None
    try:
        if wait_ms:
            # Subscribe before the first read. Clear before each fresh snapshot,
            # never after it: a publication during that read must not be lost.
            remove = await _subscribe(
                subscribe,
                callback=lambda: loop.call_soon_threadsafe(changed.set),
                observation=observation,
                **inputs,
            )
        while True:
            changed.clear()
            value = _response(
                schema,
                await _call(operation, after_revision=after_revision, wait_ms=0, **inputs),
            )
            remaining = deadline - time.monotonic()
            if (
                getattr(value, revision_field) > after_revision
                or value.state in terminal_states
                or remaining <= 0
                or disconnected.done()
            ):
                return value
            waiting = asyncio.create_task(changed.wait())
            done, _ = await asyncio.wait(
                (disconnected, waiting),
                timeout=remaining,
                return_when=asyncio.FIRST_COMPLETED,
            )
            waiting.cancel()
            await asyncio.gather(waiting, return_exceptions=True)
            waiting = None
            if disconnected in done:
                return value
    finally:
        if remove is not None:
            remove()
        if waiting is not None:
            waiting.cancel()
        disconnected.cancel()
        await asyncio.gather(
            disconnected, *(() if waiting is None else (waiting,)), return_exceptions=True
        )


async def _subscribe(operation, **inputs):
    pending = asyncio.create_task(_call(operation, **inputs))
    try:
        return await asyncio.shield(pending)
    except asyncio.CancelledError:
        # Thread-pool setup can finish after the HTTP task disconnects. Dispose
        # its eventual subscription without retaining a request or retrying it.
        def dispose(completed):
            if not completed.cancelled() and completed.exception() is None:
                completed.result()()

        pending.add_done_callback(dispose)
        raise


async def _wait_for_disconnect(request):
    # Await the consumed GET's receive channel directly: is_disconnected()'s
    # cancelled nonblocking read cannot observe all middleware receive streams.
    while (await request.receive())["type"] != "http.disconnect":
        pass


async def _call(operation, **inputs):
    try:
        return await run_in_threadpool(operation, **inputs)
    except WorkspaceConversationUnavailable:
        raise_http_error(409, "workspace_conversation_unavailable")
    except WorkspaceProfileUnavailable:
        raise_http_error(409, "workspace_profile_unavailable")
    except WorkspaceReviewStorageUnavailable:
        raise_http_error(503, "workspace_review_storage_unavailable")
    except AppHistoryReviewNeeded:
        raise_http_error(409, "app_history_review_required")
    except AgentSessionEndpointSkillRejected as exc:
        raise_http_error(422, str(exc))
    except FunctionToolWebEndpointToolsChanged:
        raise_http_error(409, "profile_tools_changed")
    except FunctionToolWebEndpointConflict:
        raise_http_error(
            409, "The function-tool control request conflicts with its earlier request."
        )
    except FunctionToolWebEndpointOutcomeUnknown:
        raise_http_error(
            503, "The function-tool outcome is unknown. Inspect the turn before another command."
        )
    except FunctionToolWebEndpointStorageBusy:
        raise_http_error(503, "profile_preparation_storage_busy")
    except FunctionToolWebEndpointUnavailable:
        raise_http_error(503, "Function-tool Web controls are unavailable for this request.")
    except Exception:
        _response_unavailable()


async def _body(request, schema, *, maximum):
    _no_query(request)
    value = await parse_bounded_json_body(
        request, maximum_bytes=maximum, reject_duplicate_keys=True, headers=NO_STORE_HEADERS
    )
    try:
        return schema.model_validate(value)
    except Exception:
        raise_http_error(422, "The function-tool control request is invalid.")


def _query(request, schema):
    pairs = list(request.query_params.multi_items())
    if len(pairs) != len(dict(pairs)):
        raise_http_error(422, "Duplicate function-tool query parameter.")
    values = dict(pairs)
    for key in ("after_revision", "wait_ms"):
        if key in values:
            if re.fullmatch(r"0|[1-9][0-9]{0,18}", values[key]) is None:
                raise_http_error(422, "The function-tool wait query is invalid.")
            values[key] = int(values[key])
    try:
        return schema.model_validate(values)
    except ValidationError:
        raise_http_error(422, "The function-tool wait query is invalid.")


async def _no_body(request):
    async for chunk in request.stream():
        if chunk:
            raise_http_error(422, "This function-tool query accepts no request body.")


def _no_query(request):
    if request.query_params:
        raise_http_error(422, "This function-tool command accepts no query parameters.")


def _key(request, services):
    return require_exact_idempotency_key(
        services, request.headers.getlist("Idempotency-Key") or None
    )


def _id(value):
    try:
        require_correlation_id(value)
    except ValueError:
        raise_http_error(422, "The function-tool control identity is invalid.")


def _decision(value):
    if value not in ("approve", "deny"):
        raise_http_error(422, "The function-tool decision is invalid.")


def _response(schema, value):
    try:
        return schema.model_validate(value)
    except Exception:
        _response_unavailable()


def _json(value, *, status=200):
    try:
        payload = value.model_dump(mode="json")
        if len(canonical_json_bytes(payload)) > 8_388_608:
            raise ValueError
        return JSONResponse(payload, status_code=status, headers=NO_STORE_HEADERS)
    except Exception:
        _response_unavailable()


def _response_unavailable():
    raise_http_error(
        503, "The function-tool response is unavailable. Inspect the turn before another command."
    )

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpRequestDrainSignal, HttpServices
from branespace.surfaces.http.application.update_admission import (
    update_continuation,
    update_observation,
)
from branespace.surfaces.http.features.agents.agent_sessions.contracts import (
    AgentSessionActivityProjection,
    AgentSessionAttachmentSelection,
    AgentSessionEndpoint,
    AgentSessionEndpointBusy,
    AgentSessionEndpointNotFound,
    AgentSessionEndpointOutcomeUnknown,
    AgentSessionEndpointRejected,
    AgentSessionEndpointUnavailable,
    AgentSessionProjection,
)
from branespace.surfaces.http.features.agents.agent_sessions.schemas import (
    AgentSessionActivityResponse,
    AgentSessionCorpusRevisionResponse,
    AgentSessionCreateRequest,
    AgentSessionCreateResponse,
    AgentSessionDeletionResponse,
    AgentSessionListResponse,
    AgentSessionMutationResponse,
    AgentSessionRenameRequest,
    AgentSessionResponse,
    AgentSessionSequentialChallengeResponse,
    AgentSessionSummaryResponse,
    AgentSessionTurnCancellationResponse,
    AgentSessionTurnResponse,
    AgentSessionTurnSubmissionResponse,
    AgentSessionTurnSubmitRequest,
)
from branespace.surfaces.http.transport.idempotency import require_idempotency_key
from branespace.surfaces.http.transport.request_validation import (
    parse_bounded_json_body,
    sanitized_validation_errors,
)
from branespace.surfaces.http.transport.trusted_shell_headers import (
    require_exact_presenter_session_id,
    require_shell_origin,
)

router = APIRouter(prefix="/api/v1/agent-sessions", tags=["agent-sessions"])
NO_STORE_HEADERS = {"Cache-Control": "no-store"}
MAX_SESSION_COMMAND_BYTES = 65_536
DEFAULT_SESSION_LIMIT = 50
DEFAULT_TURN_LIMIT = 100
SESSION_STREAM_POLL_SECONDS = 0.1
SESSION_STREAM_PROJECTION_POLL_SECONDS = 0.5
SESSION_STREAM_KEEPALIVE_SECONDS = 15.0
CORPUS_REVISION_POLL_SECONDS = 0.75
DEFAULT_CORPUS_REVISION_WAIT_MILLISECONDS = 15_000
MAX_CORPUS_REVISION_WAIT_MILLISECONDS = 20_000


@router.get("", response_model=AgentSessionListResponse)
async def list_agent_sessions(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    require_supported_query_parameters(request, {"limit", "include_archived"})
    limit = require_query_integer(request, "limit", default=DEFAULT_SESSION_LIMIT, maximum=100)
    include_archived = require_query_boolean(request, "include_archived", default=False)
    endpoint = require_endpoint(services)
    try:
        sessions = await run_in_threadpool(
            endpoint.list,
            limit=limit,
            include_archived=include_archived,
        )
    except AgentSessionEndpointRejected as exc:
        raise_error(422, str(exc))
    except AgentSessionEndpointUnavailable as exc:
        raise_error(503, str(exc))
    response = AgentSessionListResponse(
        sessions=[AgentSessionSummaryResponse.from_projection(value) for value in sessions]
    )
    return json_response(response)


@router.get("/corpus-revision", response_model=AgentSessionCorpusRevisionResponse)
@update_observation
async def wait_for_agent_session_corpus_revision(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    """Wait for metadata-only semantic-projection invalidation advancement.

    The opaque cursor covers relevant canonical Agent-session/turn facts,
    plugin lifecycle, feedback, and host-local relevance projection jobs.
    Feedback-only intervals are marked
    so presentation may refresh ranking without removing eligible content.
    No event payload, identity, or user content is disclosed.
    """

    require_authority(services, authorization)
    require_supported_query_parameters(request, {"after_revision", "wait_ms"})
    after_revision = require_query_integer(
        request,
        "after_revision",
        default=0,
        minimum=0,
        maximum=2**63 - 1,
    )
    wait_milliseconds = require_query_integer(
        request,
        "wait_ms",
        default=DEFAULT_CORPUS_REVISION_WAIT_MILLISECONDS,
        minimum=0,
        maximum=MAX_CORPUS_REVISION_WAIT_MILLISECONDS,
    )
    assert after_revision is not None
    assert wait_milliseconds is not None
    endpoint = require_endpoint(services)
    deadline = asyncio.get_running_loop().time() + (wait_milliseconds / 1_000)

    while True:
        try:
            projection = await run_in_threadpool(endpoint.corpus_revision)
        except AgentSessionEndpointUnavailable as exc:
            raise_error(503, str(exc))
        if projection.revision > after_revision:
            break
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            break
        if await request.is_disconnected():
            break
        if await _wait_for_request_drain(
            request_drain_signal=services.request_drain_signal,
            delay_seconds=min(CORPUS_REVISION_POLL_SECONDS, remaining),
        ):
            break

    return json_response(
        AgentSessionCorpusRevisionResponse.from_projection(
            projection,
            after_revision=after_revision,
        )
    )


async def _wait_for_request_drain(
    *,
    request_drain_signal: HttpRequestDrainSignal | None,
    delay_seconds: float,
) -> bool:
    if request_drain_signal is None:
        await asyncio.sleep(delay_seconds)
        return False
    if request_drain_signal.is_set():
        return True
    try:
        await asyncio.wait_for(request_drain_signal.wait(), timeout=delay_seconds)
    except TimeoutError:
        return request_drain_signal.is_set()
    return True


def _request_drain_started(signal: HttpRequestDrainSignal | None) -> bool:
    return signal is not None and signal.is_set()


@router.post("", response_model=AgentSessionCreateResponse)
async def create_agent_session(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    idempotency_key: Annotated[list[str] | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    key = require_exact_idempotency_key(services, idempotency_key)
    body = await parse_bounded_json_body(
        request,
        maximum_bytes=MAX_SESSION_COMMAND_BYTES,
        headers=NO_STORE_HEADERS,
    )
    validate_create_request(body)
    endpoint = require_endpoint(services)
    try:
        projection = await run_in_threadpool(
            endpoint.create,
            authority_scope=authority_scope,
            idempotency_key=key,
        )
    except AgentSessionEndpointRejected as exc:
        raise_error(409, str(exc))
    except AgentSessionEndpointOutcomeUnknown as exc:
        raise_error(503, str(exc))
    except AgentSessionEndpointUnavailable as exc:
        raise_error(503, str(exc))
    response = AgentSessionCreateResponse.from_projection(projection)
    return json_response(response, status_code=(200 if projection.duplicate else 201))


@router.patch("/{session_id}", response_model=AgentSessionMutationResponse)
async def rename_agent_session(
    session_id: str,
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    idempotency_key: Annotated[list[str] | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    key = require_exact_idempotency_key(services, idempotency_key)
    body = await parse_bounded_json_body(
        request,
        maximum_bytes=MAX_SESSION_COMMAND_BYTES,
        headers=NO_STORE_HEADERS,
    )
    command = validate_rename_request(body)
    endpoint = require_endpoint(services)
    try:
        projection = await run_in_threadpool(
            endpoint.rename,
            session_id=session_id,
            title=command.title,
            authority_scope=authority_scope,
            idempotency_key=key,
        )
    except AgentSessionEndpointNotFound as exc:
        raise_error(404, str(exc))
    except AgentSessionEndpointRejected as exc:
        raise_error(409, str(exc))
    except AgentSessionEndpointOutcomeUnknown as exc:
        raise_error(503, str(exc))
    except AgentSessionEndpointUnavailable as exc:
        raise_error(503, str(exc))
    return json_response(AgentSessionMutationResponse.from_projection(projection))


@router.delete("/{session_id}", response_model=AgentSessionMutationResponse)
async def archive_agent_session(
    session_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    idempotency_key: Annotated[list[str] | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    return await mutate_archive_state(
        session_id=session_id,
        operation="archive",
        services=services,
        authorization=authorization,
        idempotency_key=idempotency_key,
    )


@router.post("/{session_id}/restore", response_model=AgentSessionMutationResponse)
async def restore_agent_session(
    session_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    idempotency_key: Annotated[list[str] | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    return await mutate_archive_state(
        session_id=session_id,
        operation="restore",
        services=services,
        authorization=authorization,
        idempotency_key=idempotency_key,
    )


@router.post(
    "/{session_id}/delete-permanently",
    response_model=AgentSessionDeletionResponse,
)
async def delete_agent_session_permanently(
    session_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    idempotency_key: Annotated[list[str] | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    key = require_exact_idempotency_key(services, idempotency_key)
    endpoint = require_endpoint(services)
    try:
        projection = await run_in_threadpool(
            endpoint.delete_permanently,
            session_id=session_id,
            authority_scope=authority_scope,
            idempotency_key=key,
        )
    except AgentSessionEndpointNotFound as exc:
        raise_error(404, str(exc))
    except AgentSessionEndpointBusy as exc:
        raise_error(409, str(exc))
    except AgentSessionEndpointRejected as exc:
        raise_error(409, str(exc))
    except AgentSessionEndpointOutcomeUnknown as exc:
        raise_error(503, str(exc))
    except AgentSessionEndpointUnavailable as exc:
        raise_error(503, str(exc))
    return json_response(AgentSessionDeletionResponse.from_projection(projection))


@router.get("/{session_id}", response_model=AgentSessionResponse)
async def get_agent_session(
    session_id: str,
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    require_supported_query_parameters(request, {"limit", "after_sequence"})
    limit = require_query_integer(request, "limit", default=DEFAULT_TURN_LIMIT, maximum=100)
    after_sequence = require_query_integer(
        request,
        "after_sequence",
        default=None,
        minimum=0,
        maximum=2**63 - 1,
    )
    endpoint = require_endpoint(services)
    try:
        projection = await run_in_threadpool(
            endpoint.get,
            session_id=session_id,
            limit=limit,
            after_sequence=after_sequence,
        )
    except AgentSessionEndpointNotFound as exc:
        raise_error(404, str(exc))
    except AgentSessionEndpointRejected as exc:
        raise_error(422, str(exc))
    except AgentSessionEndpointUnavailable as exc:
        raise_error(503, str(exc))
    return json_response(AgentSessionResponse.from_projection(projection))


@router.get("/{session_id}/stream")
@update_observation
async def stream_agent_session(
    session_id: str,
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> StreamingResponse:
    """Stream durable lifecycle snapshots and bounded transient live activity."""
    require_authority(services, authorization)
    require_supported_query_parameters(request, {"limit", "activity_after"})
    snapshot_values = request.headers.getlist("X-Branespace-Activity-Features")
    if snapshot_values and snapshot_values != ["output_text_snapshot"]:
        raise_error(422, "X-Branespace-Activity-Features is invalid.")
    limit = require_query_integer(request, "limit", default=DEFAULT_TURN_LIMIT, maximum=100)
    activity_after_by_turn = require_activity_cursors(request)
    endpoint = require_endpoint(services)

    # Prove the session and the first projection before returning a streaming
    # response. This keeps missing/unavailable failures as ordinary HTTP facts.
    try:
        initial = await _projection_with_latest_turn(
            endpoint=endpoint,
            projection=await run_in_threadpool(
                endpoint.get,
                session_id=session_id,
                limit=limit,
                after_sequence=None,
            ),
        )
    except AgentSessionEndpointNotFound as exc:
        raise_error(404, str(exc))
    except AgentSessionEndpointRejected as exc:
        raise_error(422, str(exc))
    except AgentSessionEndpointUnavailable as exc:
        raise_error(503, str(exc))

    return StreamingResponse(
        _session_stream(
            request=request,
            endpoint=endpoint,
            session_id=session_id,
            limit=limit,
            initial=initial,
            initial_activity_cursor=activity_after_by_turn,
            output_text_snapshot=bool(snapshot_values),
            request_drain_signal=services.request_drain_signal,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/{session_id}/turns/{turn_id}", response_model=AgentSessionTurnResponse)
async def get_agent_session_turn(
    session_id: str,
    turn_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    endpoint = require_endpoint(services)
    try:
        projection = await run_in_threadpool(
            endpoint.get_turn,
            session_id=session_id,
            turn_id=turn_id,
        )
    except AgentSessionEndpointNotFound as exc:
        raise_error(404, str(exc))
    except AgentSessionEndpointRejected as exc:
        raise_error(422, str(exc))
    except AgentSessionEndpointUnavailable as exc:
        raise_error(503, str(exc))
    return json_response(AgentSessionTurnResponse.from_projection(projection))


@router.get(
    "/{session_id}/turns/{turn_id}/sequential-challenge",
    response_model=AgentSessionSequentialChallengeResponse,
)
async def get_agent_session_sequential_challenge(
    session_id: str,
    turn_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    endpoint = require_endpoint(services)
    try:
        projection = await run_in_threadpool(
            endpoint.get_sequential_challenge,
            session_id=session_id,
            turn_id=turn_id,
        )
    except AgentSessionEndpointNotFound as exc:
        raise_error(404, str(exc))
    except AgentSessionEndpointRejected as exc:
        raise_error(422, str(exc))
    except AgentSessionEndpointUnavailable as exc:
        raise_error(503, str(exc))
    return json_response(AgentSessionSequentialChallengeResponse.from_projection(projection))


@router.get("/{session_id}/turns/{turn_id}/artifacts/{artifact_version_id}/content")
async def get_agent_session_artifact_content(
    session_id: str,
    turn_id: str,
    artifact_version_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> Response:
    require_authority(services, authorization)
    endpoint = require_endpoint(services)
    try:
        projection = await run_in_threadpool(
            endpoint.read_artifact_content,
            session_id=session_id,
            turn_id=turn_id,
            artifact_version_id=artifact_version_id,
        )
    except AgentSessionEndpointNotFound as exc:
        raise_error(404, str(exc))
    except AgentSessionEndpointRejected as exc:
        raise_error(422, str(exc))
    except AgentSessionEndpointUnavailable as exc:
        raise_error(503, str(exc))
    return Response(
        content=projection.content,
        media_type=projection.media_type,
        headers={
            **NO_STORE_HEADERS,
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/{session_id}/turn-submission")
async def read_agent_session_turn_submission(
    session_id: str,
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    idempotency_key: Annotated[list[str] | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    key = require_exact_idempotency_key(services, idempotency_key, pending_input_receipt=True)
    require_supported_query_parameters(request, {"agent_provider_id"})
    providers = request.query_params.getlist("agent_provider_id")
    if len(providers) != 1 or not providers[0] or len(providers[0]) > 255:
        raise_error(422, "agent_provider_id is invalid.")
    try:
        turn_id = await run_in_threadpool(
            require_endpoint(services).submission_turn_id,
            session_id=session_id,
            authority_scope=authority_scope,
            agent_provider_id=providers[0],
            idempotency_key=key,
        )
    except AgentSessionEndpointRejected as exc:
        raise_error(422, str(exc))
    except AgentSessionEndpointUnavailable as exc:
        raise_error(503, str(exc))
    return JSONResponse({"turn_id": turn_id}, headers=NO_STORE_HEADERS)


@router.post(
    "/{session_id}/turns",
    response_model=AgentSessionTurnSubmissionResponse,
)
async def submit_agent_session_turn(
    session_id: str,
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    idempotency_key: Annotated[list[str] | None, Header(alias="Idempotency-Key")] = None,
    origin: Annotated[list[str] | None, Header(alias="Origin")] = None,
    presenter_session_id: Annotated[
        list[str] | None,
        Header(alias="Branespace-Presenter-Session-Id"),
    ] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    key = require_exact_idempotency_key(services, idempotency_key)
    body = await parse_bounded_json_body(
        request,
        maximum_bytes=MAX_SESSION_COMMAND_BYTES,
        headers=NO_STORE_HEADERS,
    )
    command = validate_turn_request(body)
    if command.sequential_preset_id is None:
        if presenter_session_id is not None:
            raise_error(
                422,
                "Branespace-Presenter-Session-Id is valid only for a sequential turn.",
            )
        web_presenter_session_id = None
        shell_origin = None
    else:
        shell_origin = require_shell_origin(origin, required=True)
        web_presenter_session_id = require_exact_presenter_session_id(presenter_session_id)
    endpoint = require_endpoint(services)
    try:
        projection = await run_in_threadpool(
            endpoint.submit_turn,
            session_id=session_id,
            preset_id=command.preset_id,
            preset_revision=command.preset_revision,
            sequential_preset_id=command.sequential_preset_id,
            sequential_preset_revision=command.sequential_preset_revision,
            web_presenter_session_id=web_presenter_session_id,
            shell_origin=shell_origin,
            model_id=command.model_id,
            text_blocks=tuple(block.text for block in command.goal),
            attachments=tuple(
                AgentSessionAttachmentSelection(
                    position=item.position,
                    artifact_id=item.artifact_id,
                    artifact_version_id=item.artifact_version_id,
                    content_object_id=item.content_object_id,
                    display_name=item.display_name,
                    media_type=item.media_type,
                    size_bytes=item.size_bytes,
                )
                for item in command.attachments
            ),
            attachment_egress_confirmed=command.attachment_egress_confirmed,
            **(
                {"run_defaults": command.run_defaults.model_dump()}
                if command.run_defaults is not None
                else {}
            ),
            authority_scope=authority_scope,
            idempotency_key=key,
        )
    except AgentSessionEndpointNotFound as exc:
        raise_error(404, str(exc))
    except AgentSessionEndpointBusy as exc:
        raise_error(409, str(exc))
    except AgentSessionEndpointRejected as exc:
        raise_error(422, str(exc))
    except AgentSessionEndpointOutcomeUnknown as exc:
        raise_error(503, str(exc))
    except AgentSessionEndpointUnavailable as exc:
        raise_error(503, str(exc))
    return json_response(
        AgentSessionTurnSubmissionResponse.from_projection(projection),
        status_code=202,
    )


@router.post(
    "/{session_id}/turns/{turn_id}/cancel",
    response_model=AgentSessionTurnCancellationResponse,
)
@update_continuation
async def cancel_agent_session_turn(
    session_id: str,
    turn_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    idempotency_key: Annotated[list[str] | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    key = require_exact_idempotency_key(services, idempotency_key)
    endpoint = require_endpoint(services)
    try:
        projection = await run_in_threadpool(
            endpoint.cancel_turn,
            session_id=session_id,
            turn_id=turn_id,
            authority_scope=authority_scope,
            idempotency_key=key,
        )
    except AgentSessionEndpointNotFound as exc:
        raise_error(404, str(exc))
    except AgentSessionEndpointRejected as exc:
        raise_error(409, str(exc))
    except AgentSessionEndpointOutcomeUnknown as exc:
        raise_error(503, str(exc))
    except AgentSessionEndpointUnavailable as exc:
        raise_error(503, str(exc))
    return json_response(
        AgentSessionTurnCancellationResponse.from_projection(projection),
        status_code=202,
    )


async def mutate_archive_state(
    *,
    session_id: str,
    operation: str,
    services: HttpServices,
    authorization: list[str] | None,
    idempotency_key: list[str] | None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    key = require_exact_idempotency_key(services, idempotency_key)
    endpoint = require_endpoint(services)
    command = endpoint.archive if operation == "archive" else endpoint.restore
    try:
        projection = await run_in_threadpool(
            command,
            session_id=session_id,
            authority_scope=authority_scope,
            idempotency_key=key,
        )
    except AgentSessionEndpointNotFound as exc:
        raise_error(404, str(exc))
    except AgentSessionEndpointRejected as exc:
        raise_error(409, str(exc))
    except AgentSessionEndpointOutcomeUnknown as exc:
        raise_error(503, str(exc))
    except AgentSessionEndpointUnavailable as exc:
        raise_error(503, str(exc))
    return json_response(AgentSessionMutationResponse.from_projection(projection))


async def _session_stream(
    *,
    request: Request,
    endpoint: AgentSessionEndpoint,
    session_id: str,
    limit: int,
    initial: AgentSessionProjection,
    initial_activity_cursor: dict[str, int] | None = None,
    output_text_snapshot: bool = False,
    request_drain_signal: HttpRequestDrainSignal | None = None,
) -> AsyncIterator[bytes]:
    projection = initial
    fingerprint: tuple[object, ...] | None = None
    activity_cursor = dict(initial_activity_cursor or {})
    elapsed_since_keepalive = 0.0
    elapsed_since_projection = 0.0
    while not await request.is_disconnected():
        if _request_drain_started(request_drain_signal):
            return
        next_fingerprint = _session_projection_fingerprint(projection)
        if next_fingerprint != fingerprint:
            response = AgentSessionResponse.from_projection(projection)
            yield _encode_session_snapshot(response)
            fingerprint = next_fingerprint
            elapsed_since_keepalive = 0.0
        if _request_drain_started(request_drain_signal):
            return
        try:
            activity = await run_in_threadpool(
                endpoint.activity_snapshot,
                session_id=session_id,
                after_by_turn=activity_cursor,
            )
        except AgentSessionEndpointRejected, AgentSessionEndpointUnavailable:
            if not _request_drain_started(request_drain_signal):
                yield b"event: unavailable\ndata: {}\n\n"
            return
        if _request_drain_started(request_drain_signal):
            return
        for item in activity:
            if _request_drain_started(request_drain_signal):
                return
            previous_sequence = activity_cursor.setdefault(item.turn_id, 0)
            activity_cursor[item.turn_id] = max(
                previous_sequence,
                item.sequence,
            )
            if item.kind == "output_text_snapshot" and not output_text_snapshot:
                continue
            yield _encode_agent_activity(item)
            elapsed_since_keepalive = 0.0
        if (
            next_fingerprint == fingerprint
            and not activity
            and elapsed_since_keepalive >= SESSION_STREAM_KEEPALIVE_SECONDS
        ):
            yield b": keepalive\n\n"
            elapsed_since_keepalive = 0.0

        # A terminal durable snapshot is the authoritative completion fact.
        # Flush any activity retained for that snapshot, then close the
        # operation-scoped transport instead of leaving an idle browser (or a
        # development proxy after reload/HMR) polling Core indefinitely.
        if projection.summary.active_turn_state is None:
            return

        if await _wait_for_request_drain(
            request_drain_signal=request_drain_signal,
            delay_seconds=SESSION_STREAM_POLL_SECONDS,
        ):
            return
        elapsed_since_keepalive += SESSION_STREAM_POLL_SECONDS
        elapsed_since_projection += SESSION_STREAM_POLL_SECONDS
        if await request.is_disconnected() or _request_drain_started(request_drain_signal):
            return
        if elapsed_since_projection < SESSION_STREAM_PROJECTION_POLL_SECONDS:
            continue
        elapsed_since_projection = 0.0
        try:
            projection = await run_in_threadpool(
                endpoint.get,
                session_id=session_id,
                limit=limit,
                after_sequence=None,
            )
            if _request_drain_started(request_drain_signal):
                return
            projection = await _projection_with_latest_turn(
                endpoint=endpoint,
                projection=projection,
            )
        except AgentSessionEndpointRejected, AgentSessionEndpointUnavailable:
            if not _request_drain_started(request_drain_signal):
                yield b"event: unavailable\ndata: {}\n\n"
            return


async def _projection_with_latest_turn(
    *,
    endpoint: AgentSessionEndpoint,
    projection: AgentSessionProjection,
) -> AgentSessionProjection:
    """Keep lifecycle streams current even when the first bounded page is full."""
    latest_turn_id = projection.summary.latest_turn_id
    if latest_turn_id is None or any(turn.turn_id == latest_turn_id for turn in projection.turns):
        return projection
    latest_turn = await run_in_threadpool(
        endpoint.get_turn,
        session_id=projection.summary.session_id,
        turn_id=latest_turn_id,
    )
    turns = tuple(
        sorted(
            (*projection.turns, latest_turn),
            key=lambda turn: (turn.accepted_event_sequence, turn.turn_id),
        )
    )
    return AgentSessionProjection(
        summary=projection.summary,
        turns=turns,
        has_more=projection.has_more,
        next_cursor=projection.next_cursor,
    )


def _session_projection_fingerprint(
    projection: AgentSessionProjection,
) -> tuple[object, ...]:
    return (
        projection.summary.revision,
        projection.summary.archived,
        projection.summary.updated_at,
        # Optional usage can advance between lifecycle events during a Run.
        tuple(
            (turn.turn_id, turn.revision, turn.state, turn.token_usage, turn.context_compaction)
            for turn in projection.turns
        ),
        projection.has_more,
        projection.next_cursor,
    )


def _encode_session_snapshot(response: AgentSessionResponse) -> bytes:
    payload = json.dumps(
        response.model_dump(mode="json"),
        ensure_ascii=False,
        separators=(",", ":"),
    )
    latest_sequence = max(
        (turn.latest_event_sequence for turn in response.turns),
        default=0,
    )
    event_id = f"{response.session.revision}.{latest_sequence}"
    return f"id: {event_id}\nevent: session\ndata: {payload}\n\n".encode()


def _encode_agent_activity(activity: AgentSessionActivityProjection) -> bytes:
    response = AgentSessionActivityResponse.from_projection(activity)
    payload = json.dumps(
        response.model_dump(mode="json"),
        ensure_ascii=False,
        separators=(",", ":"),
    )
    event_id = f"activity.{activity.turn_id}.{activity.sequence}"
    return f"id: {event_id}\nevent: activity\ndata: {payload}\n\n".encode()


def require_endpoint(services: HttpServices) -> AgentSessionEndpoint:
    endpoint = services.agent_session_endpoint
    if endpoint is None:
        raise_error(503, "Durable Agentic session service was not configured.")
    return endpoint


def require_authority(services: HttpServices, values: list[str] | None) -> str:
    verifier = services.local_http_command_authority_verifier
    if verifier is None:
        raise_error(503, "Local HTTP command authority verifier was not configured.")
    if type(values) is not list or len(values) != 1 or not isinstance(values[0], str):
        raise_error(401, "Exactly one Authorization header is required.")
    try:
        decision = verifier.verify(authorization_header=values[0])
    except Exception:
        raise_error(503, "Local HTTP command authority verifier is unavailable.")
    if not decision.allowed:
        raise_error(401, decision.reason)
    if decision.authority_scope is None:
        raise_error(503, "Local HTTP command authority scope was not configured.")
    return decision.authority_scope


def require_exact_idempotency_key(
    services: HttpServices,
    values: list[str] | None,
    *,
    pending_input_receipt: bool = False,
) -> str:
    if type(values) is not list or len(values) != 1:
        raise_error(422, "Exactly one Idempotency-Key header is required.")
    try:
        key = require_idempotency_key("Idempotency-Key", values[0])
    except HTTPException, ValueError:
        raise_error(
            422,
            "Idempotency-Key must not be missing, empty, padded, too long, or secret-shaped.",
        )
    verifier = services.local_http_command_authority_verifier
    try:
        collision = verifier is not None and verifier.idempotency_key_collides_with_authority(
            idempotency_key=key
        )
    except Exception:
        raise_error(503, "Local HTTP command authority verifier is unavailable.")
    if collision:
        raise_error(422, "Idempotency-Key must be unrelated to command authority.")
    # Only exact submission-receipt GETs may inspect Core's queue namespace.
    # Mutation routes must never replay or collide with a queued handoff.
    if key.startswith("scheduled-") or (
        key.startswith("pending-input-") and not pending_input_receipt
    ):
        raise_error(422, "This idempotency namespace belongs to queued input handoffs.")
    return key


def validate_create_request(body: object) -> AgentSessionCreateRequest:
    try:
        return AgentSessionCreateRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(exc),
            headers=NO_STORE_HEADERS,
        ) from None


def validate_turn_request(body: object) -> AgentSessionTurnSubmitRequest:
    try:
        return AgentSessionTurnSubmitRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(exc),
            headers=NO_STORE_HEADERS,
        ) from None


def validate_rename_request(body: object) -> AgentSessionRenameRequest:
    try:
        return AgentSessionRenameRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(exc),
            headers=NO_STORE_HEADERS,
        ) from None


def require_query_boolean(request: Request, name: str, *, default: bool) -> bool:
    values = request.query_params.getlist(name)
    if not values:
        return default
    if len(values) != 1 or values[0] not in {"true", "false"}:
        raise_error(422, f"{name} is invalid.")
    return values[0] == "true"


def require_query_integer(
    request: Request,
    name: str,
    *,
    default: int | None,
    maximum: int,
    minimum: int = 1,
) -> int | None:
    values = request.query_params.getlist(name)
    if not values:
        return default
    if len(values) != 1 or not values[0].isascii() or not values[0].isdigit():
        raise_error(422, f"{name} is invalid.")
    value = int(values[0])
    if not minimum <= value <= maximum:
        raise_error(422, f"{name} is invalid.")
    return value


def require_supported_query_parameters(request: Request, supported: set[str]) -> None:
    if any(key not in supported for key in request.query_params):
        raise_error(422, "Unsupported Agentic session query parameter.")


def require_activity_cursors(request: Request) -> dict[str, int]:
    values = request.query_params.getlist("activity_after")
    if len(values) > 100:
        raise_error(422, "activity_after is invalid.")
    result: dict[str, int] = {}
    for value in values:
        turn_id, separator, sequence_text = value.partition(":")
        if (
            separator != ":"
            or not sequence_text
            or not sequence_text.isascii()
            or not sequence_text.isdigit()
        ):
            raise_error(422, "activity_after is invalid.")
        try:
            parsed_turn_id = str(uuid.UUID(turn_id))
        except ValueError, AttributeError:
            raise_error(422, "activity_after is invalid.")
        sequence = int(sequence_text)
        if parsed_turn_id != turn_id or sequence > 2**63 - 1 or turn_id in result:
            raise_error(422, "activity_after is invalid.")
        result[turn_id] = sequence
    return result


def json_response(model, *, status_code: int = 200) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content=model.model_dump(mode="json"),
        headers=NO_STORE_HEADERS,
    )


def raise_error(status_code: int, detail: str) -> NoReturn:
    raise HTTPException(
        status_code=status_code,
        detail=detail,
        headers=NO_STORE_HEADERS,
    )

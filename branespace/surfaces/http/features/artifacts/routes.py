from __future__ import annotations

import json
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    json_object_without_duplicate_keys,
)
from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.artifacts.contracts import (
    ArtifactImportRejected,
    ArtifactImportUnavailable,
)
from branespace.surfaces.http.features.artifacts.schemas import (
    ArtifactImportMetadataRequest,
    ArtifactImportResponse,
)
from branespace.surfaces.http.transport.idempotency import require_idempotency_key
from branespace.surfaces.http.transport.request_validation import sanitized_validation_errors

router = APIRouter(prefix="/api/v1", tags=["artifacts"])

ARTIFACT_IMPORT_CONTENT_TYPE = "application/vnd.branespace.artifact-import.v1"
MAX_ARTIFACT_CONTENT_BYTES = 16 * 1024 * 1024
MAX_ARTIFACT_DISPLAY_NAME_UTF8_BYTES = 255
MAX_ARTIFACT_MEDIA_TYPE_ASCII_BYTES = 127
MAX_ARTIFACT_IMPORT_METADATA_BYTES = 4_096
MAX_ARTIFACT_IMPORT_ENVELOPE_BYTES = (
    4 + MAX_ARTIFACT_IMPORT_METADATA_BYTES + MAX_ARTIFACT_CONTENT_BYTES
)
NO_STORE_HEADERS = {"Cache-Control": "no-store"}


@router.post("/artifact-imports", response_model=ArtifactImportResponse)
async def post_artifact_import(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    idempotency_key: Annotated[list[str] | None, Header(alias="Idempotency-Key")] = None,
    content_type: Annotated[list[str] | None, Header(alias="Content-Type")] = None,
    content_encoding: Annotated[list[str] | None, Header(alias="Content-Encoding")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    validated_idempotency_key = require_exact_idempotency_key(services, idempotency_key)
    require_import_content_type(content_type, content_encoding)
    metadata, content = await parse_artifact_import_envelope(request)
    endpoint = services.artifact_import_endpoint
    if endpoint is None:
        raise HTTPException(
            status_code=503,
            detail="Artifact import service was not configured.",
            headers=dict(NO_STORE_HEADERS),
        )
    try:
        projection = await run_in_threadpool(
            endpoint.import_artifact,
            authority_scope=authority_scope,
            idempotency_key=validated_idempotency_key,
            content=content,
            display_name=metadata.display_name,
            media_type=metadata.media_type,
        )
    except ArtifactImportRejected as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
            headers=dict(NO_STORE_HEADERS),
        ) from None
    except ArtifactImportUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail=str(exc),
            headers=dict(NO_STORE_HEADERS),
        ) from None
    response = ArtifactImportResponse.from_projection(projection)
    return JSONResponse(
        status_code=status_code_for_projection(projection.result_state),
        content=response.model_dump(mode="json"),
        headers=dict(NO_STORE_HEADERS),
    )


def require_authority(services: HttpServices, values: list[str] | None) -> str:
    verifier = services.local_http_command_authority_verifier
    if verifier is None:
        raise HTTPException(
            status_code=503,
            detail="Local HTTP command authority verifier was not configured.",
            headers=dict(NO_STORE_HEADERS),
        )
    if values is None or len(values) != 1:
        raise HTTPException(
            status_code=401,
            detail="Exactly one Authorization header is required.",
            headers=dict(NO_STORE_HEADERS),
        )
    decision = verifier.verify(authorization_header=values[0])
    if not decision.allowed:
        raise HTTPException(
            status_code=401,
            detail=decision.reason,
            headers=dict(NO_STORE_HEADERS),
        )
    if decision.authority_scope is None:
        raise HTTPException(
            status_code=503,
            detail="Local HTTP command authority scope was not configured.",
            headers=dict(NO_STORE_HEADERS),
        )
    return decision.authority_scope


def require_exact_idempotency_key(
    services: HttpServices,
    values: list[str] | None,
) -> str:
    if values is None or len(values) != 1:
        raise HTTPException(
            status_code=422,
            detail="Exactly one Idempotency-Key header is required.",
            headers=dict(NO_STORE_HEADERS),
        )
    try:
        key = require_idempotency_key("Idempotency-Key", values[0])
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
            headers=dict(NO_STORE_HEADERS),
        ) from None
    verifier = services.local_http_command_authority_verifier
    if verifier is not None and verifier.idempotency_key_collides_with_authority(
        idempotency_key=key
    ):
        raise HTTPException(
            status_code=422,
            detail="Idempotency-Key must be unrelated to command authority.",
            headers=dict(NO_STORE_HEADERS),
        )
    return key


def require_import_content_type(
    content_type: list[str] | None,
    content_encoding: list[str] | None,
) -> None:
    if content_type != [ARTIFACT_IMPORT_CONTENT_TYPE] or content_encoding is not None:
        raise HTTPException(
            status_code=415,
            detail="Artifact import media type is not supported.",
            headers=dict(NO_STORE_HEADERS),
        )


async def parse_artifact_import_envelope(
    request: Request,
) -> tuple[ArtifactImportMetadataRequest, bytes]:
    body = bytearray()
    try:
        try:
            async for chunk in request.stream():
                if type(chunk) is not bytes:
                    raise ValueError("request body chunk is invalid.")
                if len(body) + len(chunk) > MAX_ARTIFACT_IMPORT_ENVELOPE_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail="Artifact import body is too large.",
                        headers=dict(NO_STORE_HEADERS),
                    )
                body.extend(chunk)
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(
                status_code=400,
                detail="Malformed artifact import body.",
                headers=dict(NO_STORE_HEADERS),
            ) from None
        if len(body) < 4:
            raise HTTPException(
                status_code=400,
                detail="Malformed artifact import body.",
                headers=dict(NO_STORE_HEADERS),
            )
        metadata_length = int.from_bytes(body[:4], byteorder="big", signed=False)
        if not 1 <= metadata_length <= MAX_ARTIFACT_IMPORT_METADATA_BYTES:
            raise HTTPException(
                status_code=422,
                detail="Artifact import metadata length is invalid.",
                headers=dict(NO_STORE_HEADERS),
            )
        content_offset = 4 + metadata_length
        if content_offset > len(body):
            raise HTTPException(
                status_code=400,
                detail="Malformed artifact import body.",
                headers=dict(NO_STORE_HEADERS),
            )
        metadata = parse_metadata(bytes(body[4:content_offset]))
        content = bytes(body[content_offset:])
        if len(content) > MAX_ARTIFACT_CONTENT_BYTES:
            raise HTTPException(
                status_code=413,
                detail="Artifact content exceeds the 16 MiB import limit.",
                headers=dict(NO_STORE_HEADERS),
            )
        return metadata, content
    finally:
        for index in range(len(body)):
            body[index] = 0
        body.clear()


def parse_metadata(source: bytes) -> ArtifactImportMetadataRequest:
    try:
        value = json.loads(
            source,
            object_pairs_hook=json_object_without_duplicate_keys,
        )
    except UnicodeDecodeError, json.JSONDecodeError, JsonValueValidationError, RecursionError:
        raise HTTPException(
            status_code=400,
            detail="Malformed artifact import metadata.",
            headers=dict(NO_STORE_HEADERS),
        ) from None
    try:
        metadata = ArtifactImportMetadataRequest.model_validate(value)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(exc),
            headers=dict(NO_STORE_HEADERS),
        ) from None
    try:
        display_name_bytes = metadata.display_name.encode("utf-8", errors="strict")
        media_type_bytes = (
            metadata.media_type.encode("ascii", errors="strict")
            if metadata.media_type is not None
            else b""
        )
    except UnicodeEncodeError:
        raise HTTPException(
            status_code=422,
            detail="Artifact import metadata is invalid.",
            headers=dict(NO_STORE_HEADERS),
        ) from None
    if (
        len(display_name_bytes) > MAX_ARTIFACT_DISPLAY_NAME_UTF8_BYTES
        or len(media_type_bytes) > MAX_ARTIFACT_MEDIA_TYPE_ASCII_BYTES
    ):
        raise HTTPException(
            status_code=422,
            detail="Artifact import metadata is invalid.",
            headers=dict(NO_STORE_HEADERS),
        )
    return metadata


def status_code_for_projection(result_state: str) -> int:
    if result_state == "completed":
        return 201
    if result_state == "duplicate_completed":
        return 200
    if result_state == "duplicate_in_progress":
        return 202
    if result_state in {"idempotency_conflict", "duplicate_failed"}:
        return 409
    return 503

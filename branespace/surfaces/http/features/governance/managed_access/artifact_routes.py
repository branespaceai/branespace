"""Bounded managed material; a digest never acts as an object-download credential."""

from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from starlette.responses import JSONResponse, Response

from branespace.surfaces.http.features.artifacts.routes import (
    parse_artifact_import_envelope,
    require_import_content_type,
)

from .routes import NO_STORE, _authority, _error, _invoke, _query

router = APIRouter(prefix="/api/managed/v1", tags=["managed-artifacts"])


@router.post("/artifact-imports")
async def import_artifact(request: Request):
    _query(request, set())
    authority = _authority(request)
    operation_id = request.headers.getlist("Idempotency-Key")
    if len(operation_id) != 1:
        _error("invalid_request")
    _uuid(operation_id[0])
    endpoint = request.app.state.managed_artifact_endpoint
    # Authenticate before accepting bytes, then authenticate again at commit.
    await _invoke(endpoint.check_upload, **authority)
    try:
        require_import_content_type(
            request.headers.getlist("Content-Type") or None,
            request.headers.getlist("Content-Encoding") or None,
        )
        metadata, content = await parse_artifact_import_envelope(request)
    except HTTPException as error:
        raise HTTPException(error.status_code, "invalid_request", headers=NO_STORE) from None
    value = await _invoke(
        endpoint.import_artifact,
        **authority,
        operation_id=operation_id[0],
        content=content,
        display_name=metadata.display_name,
        media_type=metadata.media_type,
    )
    return JSONResponse(value, status_code=200 if value["duplicate"] else 201, headers=NO_STORE)


@router.post("/artifact-imports/{operation_id}/inspect")
async def inspect_import(request: Request, operation_id: str):
    _query(request, set())
    _uuid(operation_id)
    if request.headers.getlist("Idempotency-Key"):
        _error("invalid_request")
    # This body-free operation cannot reserve a key or repeat an import.
    if request.headers.getlist("Content-Length") not in ([], ["0"]):
        _error("invalid_request")
    if request.headers.getlist("Transfer-Encoding"):
        _error("invalid_request")
    value = await _invoke(
        request.app.state.managed_artifact_endpoint.inspect_import,
        **_authority(request),
        operation_id=operation_id,
    )
    return JSONResponse(value, headers=NO_STORE)


@router.get("/artifacts/{artifact_id}/versions/{version_id}/content")
async def artifact_content(request: Request, artifact_id: str, version_id: str):
    _query(request, set())
    _uuid(artifact_id)
    _uuid(version_id)
    # No ranges, cache validator or digest-only lookup can supply an earlier
    # content grant. Each response is one freshly authorized bounded release.
    if request.headers.getlist("Range"):
        _error("invalid_request")
    content = await _invoke(
        request.app.state.managed_artifact_endpoint.read_content,
        **_authority(request),
        artifact_id=artifact_id,
        version_id=version_id,
    )
    return Response(
        content,
        media_type="application/octet-stream",
        headers={**NO_STORE, "Content-Disposition": 'attachment; filename="artifact.bin"'},
    )


def _uuid(value):
    try:
        if str(UUID(value)) != value:
            _error("invalid_request")
    except ValueError, TypeError, AttributeError:
        _error("invalid_request")

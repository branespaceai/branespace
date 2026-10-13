"""Explicit Shell file transfer to the selected managed workspace."""

from fastapi import APIRouter, HTTPException, Request
from starlette.responses import JSONResponse, Response

from branespace.surfaces.http.features.artifacts.routes import (
    parse_artifact_import_envelope,
    require_import_content_type,
)

from .routes import _AUTH, _HEADERS, _SERVICES, _body, _endpoint, _failure
from .schemas import EmptyRequest

router = APIRouter(prefix="/api/v1/managed/contexts/{context_id}/artifacts")


@router.post("/imports/{operation_id}")
async def import_artifact(
    context_id: str,
    operation_id: str,
    request: Request,
    services: _SERVICES,
    authorization: _AUTH = None,
):
    endpoint = _endpoint(request, services, authorization, context_id, operation_id)
    try:
        # The local human lease is checked before receiving bytes and again
        # around the remote exchange. Body reception retains no storage session.
        await endpoint.check_artifact_upload(context_id=context_id)
    except Exception as error:
        _failure(error)
    try:
        require_import_content_type(
            request.headers.getlist("Content-Type") or None,
            request.headers.getlist("Content-Encoding") or None,
        )
        metadata, content = await parse_artifact_import_envelope(request)
    except HTTPException as error:
        raise HTTPException(
            error.status_code, "Invalid artifact upload.", headers=_HEADERS
        ) from None
    try:
        value = await endpoint.import_artifact(
            context_id=context_id,
            operation_id=operation_id,
            content=content,
            display_name=metadata.display_name,
            media_type=metadata.media_type,
        )
        return JSONResponse(value, headers=_HEADERS)
    except Exception as error:
        _failure(error)


@router.post("/imports/{operation_id}/inspect")
async def inspect_import(
    context_id: str,
    operation_id: str,
    request: Request,
    services: _SERVICES,
    authorization: _AUTH = None,
):
    endpoint = _endpoint(request, services, authorization, context_id, operation_id)
    await _body(request, EmptyRequest)
    try:
        return JSONResponse(
            await endpoint.inspect_artifact_import(
                context_id=context_id,
                operation_id=operation_id,
            ),
            headers=_HEADERS,
        )
    except Exception as error:
        _failure(error)


@router.post("/{artifact_id}/versions/{version_id}/content")
async def content(
    context_id: str,
    artifact_id: str,
    version_id: str,
    request: Request,
    services: _SERVICES,
    authorization: _AUTH = None,
):
    endpoint = _endpoint(request, services, authorization, context_id, artifact_id, version_id)
    # Same-origin browser GET has no Origin header. Keep the existing exact
    # origin/authority contract with the same POST read convention as history.
    await _body(request, EmptyRequest)
    if request.headers.getlist("Range"):
        raise HTTPException(422, "Unsupported content selector.", headers=_HEADERS)
    try:
        material = await endpoint.artifact_content(
            context_id=context_id,
            artifact_id=artifact_id,
            version_id=version_id,
        )
        return Response(
            material,
            media_type="application/octet-stream",
            headers={
                **_HEADERS,
                "X-Content-Type-Options": "nosniff",
                "Content-Disposition": 'attachment; filename="artifact.bin"',
            },
        )
    except Exception as error:
        _failure(error)

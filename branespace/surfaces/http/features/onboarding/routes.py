from __future__ import annotations

from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.onboarding.contracts import (
    OnboardingCommand,
    OnboardingCommandOutcomeUnknown,
    OnboardingCommandRejected,
    OnboardingReader,
    OnboardingReaderUnavailable,
)
from branespace.surfaces.http.features.onboarding.schemas import (
    NativeToolOptionsResponse,
    OnboardingApplyRequest,
    OnboardingApplyResponse,
    OnboardingProviderPreparationRequest,
    OnboardingProviderPreparationResponse,
    OnboardingRejectedResponse,
    OnboardingResponse,
)
from branespace.surfaces.http.transport.request_validation import parse_bounded_json_body

router = APIRouter(prefix="/api/v1/onboarding", tags=["onboarding"])
MAX_ONBOARDING_REQUEST_BYTES = 65_536


@router.get("/native-tool-options", response_model=NativeToolOptionsResponse)
async def get_native_tool_options(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    _require_authority(services, authorization)
    if request.query_params:
        raise HTTPException(status_code=422, detail="Native tool options query is invalid.")
    reader = _require_reader(services)
    try:
        result = await run_in_threadpool(reader.list_native_tool_options)
        response = NativeToolOptionsResponse(options=[asdict(item) for item in result])
        identities = {
            (item.capability_name, item.provider_id, item.provider_plugin_id, item.model_id)
            for item in response.options
        }
        if len(identities) != len(response.options):
            raise ValueError("Native tool options contain duplicate identities.")
    except Exception:
        raise HTTPException(
            status_code=503, detail="Native tool options are unavailable."
        ) from None
    return JSONResponse(
        content=response.model_dump(mode="json"),
        headers={"Cache-Control": "no-store"},
    )


@router.get("", response_model=OnboardingResponse)
async def get_onboarding(
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    _require_authority(services, authorization)
    reader = _require_reader(services)
    try:
        result = await run_in_threadpool(reader.inspect)
    except OnboardingReaderUnavailable:
        raise HTTPException(
            status_code=503,
            detail="Onboarding status is temporarily unavailable.",
        ) from None
    response = OnboardingResponse.from_result(result)
    return JSONResponse(
        content=response.model_dump(mode="json"),
        headers={"Cache-Control": "no-store"},
    )


def _require_reader(services: HttpServices) -> OnboardingReader:
    reader = services.onboarding_reader
    if reader is None:
        raise HTTPException(status_code=503, detail="Onboarding service was not configured.")
    return reader


@router.post(
    "/prepare-provider",
    response_model=OnboardingProviderPreparationResponse,
)
async def post_onboarding_prepare_provider(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    _require_authority(services, authorization)
    command = _require_command(services)
    try:
        body = await parse_bounded_json_body(
            request,
            maximum_bytes=MAX_ONBOARDING_REQUEST_BYTES,
            reject_duplicate_keys=True,
        )
        prepare_request = OnboardingProviderPreparationRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail="Onboarding request was rejected.") from exc
    try:
        result = await run_in_threadpool(
            command.prepare_provider,
            provider_key=prepare_request.provider_key,
            settings=prepare_request.settings,
            secret_values={
                name: value.get_secret_value()
                for name, value in prepare_request.secret_values.items()
            },
        )
    except OnboardingCommandRejected as exc:
        return _rejected_response(exc)
    response = OnboardingProviderPreparationResponse.from_result(result)
    return JSONResponse(
        content=response.model_dump(mode="json"),
        headers={"Cache-Control": "no-store"},
    )


@router.post("/apply", response_model=OnboardingApplyResponse)
async def post_onboarding_apply(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    _require_authority(services, authorization)
    command = _require_command(services)
    try:
        body = await parse_bounded_json_body(
            request,
            maximum_bytes=MAX_ONBOARDING_REQUEST_BYTES,
            reject_duplicate_keys=True,
        )
        apply_request = OnboardingApplyRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail="Onboarding request was rejected.") from exc
    try:
        result = await run_in_threadpool(
            command.apply,
            inference_provider_key=apply_request.inference.provider_key,
            inference_model_id=apply_request.inference.model_id,
            inference_settings=apply_request.inference.settings,
            inference_secret_values={
                name: value.get_secret_value()
                for name, value in apply_request.inference.secret_values.items()
            },
            embedding_provider_key=apply_request.embedding.provider_key,
            embedding_model_id=apply_request.embedding.model_id,
            embedding_settings=apply_request.embedding.settings,
            embedding_secret_values={
                name: value.get_secret_value()
                for name, value in apply_request.embedding.secret_values.items()
            },
        )
    except OnboardingCommandOutcomeUnknown:
        raise HTTPException(
            status_code=503,
            detail=("Onboarding outcome is unknown; refetch authoritative state and do not retry."),
        ) from None
    except OnboardingCommandRejected as exc:
        return _rejected_response(exc)
    response = OnboardingApplyResponse.from_result(result)
    return JSONResponse(
        content=response.model_dump(mode="json"),
        headers={"Cache-Control": "no-store"},
    )


def _require_command(services: HttpServices) -> OnboardingCommand:
    command = services.onboarding_command
    if command is None:
        raise HTTPException(status_code=503, detail="Onboarding service was not configured.")
    return command


def _rejected_response(exc: OnboardingCommandRejected) -> JSONResponse:
    response = OnboardingRejectedResponse(
        failure_code=exc.failure_code,
        completed_steps=list(exc.completed_steps),
        repair_plugin_ids=list(exc.repair_plugin_ids),
    )
    return JSONResponse(
        status_code=422,
        content=response.model_dump(mode="json"),
        headers={"Cache-Control": "no-store"},
    )


def _require_authority(services: HttpServices, headers: list[str] | None) -> None:
    verifier = services.local_http_command_authority_verifier
    if verifier is None:
        raise HTTPException(status_code=503, detail="Command authority was not configured.")
    if headers is None or len(headers) != 1:
        raise HTTPException(status_code=401, detail="Exactly one Authorization header is required.")
    decision = verifier.verify(authorization_header=headers[0])
    if not decision.allowed:
        raise HTTPException(status_code=401, detail=decision.reason)

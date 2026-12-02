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
    OnboardingSelectionChanged,
)
from branespace.surfaces.http.features.onboarding.schemas import (
    FunctionModelCheckRequest,
    FunctionModelReviewResponse,
    FunctionModelSelection,
    NativeToolCandidatesResponse,
    NativeToolCatalogRequest,
    NativeToolCheckRequest,
    NativeToolCheckResponse,
    NativeToolOptionsResponse,
    OnboardingApplyRequest,
    OnboardingApplyResponse,
    OnboardingChatOnlyRequest,
    OnboardingChatOnlyResponse,
    OnboardingProviderPreparationRequest,
    OnboardingProviderPreparationResponse,
    OnboardingRejectedResponse,
    OnboardingResponse,
    WindowsShellChoiceRequest,
    WindowsShellChoiceResponse,
    WindowsShellProfileRequest,
    WindowsShellProfileResponse,
)
from branespace.surfaces.http.transport.request_validation import parse_bounded_json_body

from .runtime_setup_routes import router as runtime_setup_router

router = APIRouter(prefix="/api/v1/onboarding", tags=["onboarding"])
MAX_ONBOARDING_REQUEST_BYTES = 65_536

router.include_router(runtime_setup_router)


@router.get("/windows-powershell", response_model=WindowsShellChoiceResponse)
async def inspect_windows_shell(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    _require_authority(services, authorization)
    if request.query_params:
        raise HTTPException(status_code=422, detail="Invalid PowerShell selection request.")
    reader = _require_reader(services)
    try:
        selection = await run_in_threadpool(reader.inspect_windows_shell)
        response = WindowsShellChoiceResponse(selection=selection)
    except Exception:
        raise HTTPException(
            status_code=503, detail="PowerShell selection is unavailable."
        ) from None
    return JSONResponse(response.model_dump(mode="json"), headers={"Cache-Control": "no-store"})


@router.post("/windows-powershell", response_model=WindowsShellChoiceResponse)
async def save_windows_shell(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    _require_authority(services, authorization)
    command = _require_command(services)
    if request.query_params:
        raise HTTPException(status_code=422, detail="Invalid PowerShell selection request.")
    body = await parse_bounded_json_body(request, maximum_bytes=2048, reject_duplicate_keys=True)
    try:
        choice = WindowsShellChoiceRequest.model_validate(body)
    except ValidationError:
        raise HTTPException(
            status_code=422, detail="Invalid PowerShell selection request."
        ) from None
    try:
        selection = await run_in_threadpool(
            command.save_windows_shell, **choice.model_dump(exclude_none=True)
        )
        response = WindowsShellChoiceResponse(selection=selection)
    except OnboardingSelectionChanged:
        raise HTTPException(
            status_code=409, detail="Review the current PowerShell choice again."
        ) from None
    except Exception:
        raise HTTPException(
            status_code=503,
            detail="Save could not be confirmed. Refresh the PowerShell choice.",
        ) from None
    return JSONResponse(response.model_dump(mode="json"), headers={"Cache-Control": "no-store"})


@router.post("/windows-powershell/review-profile", response_model=WindowsShellProfileResponse)
async def review_profile_shell(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    _require_authority(services, authorization)
    reader = _require_reader(services)
    if request.query_params:
        raise HTTPException(status_code=422, detail="Invalid PowerShell profile request.")
    body = await parse_bounded_json_body(request, maximum_bytes=2048, reject_duplicate_keys=True)
    try:
        profile = WindowsShellProfileRequest.model_validate(body)
    except ValidationError:
        raise HTTPException(status_code=422, detail="Invalid PowerShell profile request.") from None
    try:
        required, selection = await run_in_threadpool(
            reader.profile_shell_review, **profile.model_dump()
        )
        response = WindowsShellProfileResponse(required=required, selection=selection)
    except Exception:
        raise HTTPException(
            status_code=503, detail="This profile's Computer could not be checked."
        ) from None
    return JSONResponse(response.model_dump(mode="json"), headers={"Cache-Control": "no-store"})


@router.post("/native-tool-options/query", response_model=NativeToolCandidatesResponse)
async def query_native_tool_options(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    _require_authority(services, authorization)
    query = await _native_tool_request(request, NativeToolCatalogRequest)
    include_evidence = (
        request.headers.get("accept") == "application/json; profile=tool-model-evidence"
    )
    try:
        result = await run_in_threadpool(
            _require_reader(services).query_native_tool_options,
            cursor=query.cursor,
            **(
                {"selections": tuple(item.model_dump() for item in query.selections)}
                if query.selections
                else {}
            ),
            **({"include_evidence": True} if include_evidence else {}),
        )
        response = NativeToolCandidatesResponse(
            options=[asdict(item) for item in result.options],
            catalog_digest=result.catalog_digest,
            next_cursor=result.next_cursor,
        )
        keys = {
            (item.capability_name, item.provider_id, item.provider_plugin_id, item.model_id)
            for item in response.options
        }
        if len(keys) != len(response.options) or any(
            sum(item.capability_name == capability for item in response.options) > 256
            for capability in ("image.generate", "web.search")
        ):
            raise ValueError
    except Exception:
        raise HTTPException(
            status_code=503,
            detail="Native tool discovery is unavailable.",
            headers={"Cache-Control": "no-store"},
        ) from None
    return JSONResponse(
        content=response.model_dump(
            mode="json",
            exclude=None
            if include_evidence and not query.selections
            else {"options": {"__all__": {"evidence", "catalog_provider_id"}}},
        ),
        headers={"Cache-Control": "no-store"},
    )


@router.post("/function-models/review", response_model=FunctionModelReviewResponse)
async def review_function_model(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    _require_authority(services, authorization)
    body = await _native_tool_request(request, FunctionModelSelection)
    try:
        result = await run_in_threadpool(
            _require_reader(services).review_function_model,
            **body.model_dump(exclude={"capability_name"}),
        )
        response = FunctionModelReviewResponse(**body.model_dump(), **result)
    except Exception:
        raise HTTPException(
            status_code=409,
            detail="Model check route is unavailable.",
            headers={"Cache-Control": "no-store"},
        ) from None
    return JSONResponse(
        content=response.model_dump(mode="json"), headers={"Cache-Control": "no-store"}
    )


@router.post("/function-models/check", response_model=NativeToolCheckResponse)
async def check_function_model(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    _require_authority(services, authorization)
    body = await _native_tool_request(request, FunctionModelCheckRequest)
    return await _check_native_tool(services, body)


@router.post("/native-tool-options/check", response_model=NativeToolCheckResponse)
async def check_native_tool_compatibility(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    _require_authority(services, authorization)
    body = await _native_tool_request(request, NativeToolCheckRequest)
    return await _check_native_tool(services, body)


async def _check_native_tool(services, body):
    try:
        result = await run_in_threadpool(
            _require_reader(services).check_native_tool_compatibility, **body.model_dump()
        )
        response = NativeToolCheckResponse(**asdict(result))
        if response.operation_id != body.operation_id:
            raise ValueError
    except Exception:
        # The caller must not assume a transport/settlement failure means no dispatch.
        response = NativeToolCheckResponse(operation_id=body.operation_id, state="outcome_unknown")
    return JSONResponse(
        content=response.model_dump(mode="json"), headers={"Cache-Control": "no-store"}
    )


async def _native_tool_request(request, schema):
    if request.query_params:
        raise HTTPException(status_code=422, detail="Native tool request is invalid.")
    try:
        body = await parse_bounded_json_body(
            request, maximum_bytes=2048, reject_duplicate_keys=True
        )
        return schema.model_validate(body)
    except ValidationError:
        raise HTTPException(status_code=422, detail="Native tool request is invalid.") from None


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
    except OnboardingCommandOutcomeUnknown:
        raise HTTPException(
            status_code=503,
            detail=("Onboarding outcome is unknown; refetch authoritative state and do not retry."),
        ) from None
    except OnboardingCommandRejected as exc:
        return _rejected_response(exc)
    response = OnboardingProviderPreparationResponse.from_result(result)
    return JSONResponse(
        content=response.model_dump(mode="json"),
        headers={"Cache-Control": "no-store"},
    )


@router.post("/apply-chat-only", response_model=OnboardingChatOnlyResponse)
async def post_chat_only(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    _require_authority(services, authorization)
    command = _require_command(services)
    if request.query_params:
        raise HTTPException(status_code=422, detail="Chat-only setup request is invalid.")
    try:
        body = await parse_bounded_json_body(
            request, maximum_bytes=2048, reject_duplicate_keys=True
        )
        selection = OnboardingChatOnlyRequest.model_validate(body)
    except ValidationError:
        raise HTTPException(status_code=422, detail="Chat-only setup request is invalid.") from None
    try:
        preset_id = await run_in_threadpool(command.apply_chat_only, **selection.model_dump())
    except OnboardingCommandOutcomeUnknown:
        raise HTTPException(
            status_code=503,
            detail="Onboarding outcome is unknown; refetch authoritative state and do not retry.",
            headers={"Cache-Control": "no-store"},
        ) from None
    except OnboardingCommandRejected as exc:
        return _rejected_response(exc)
    response = OnboardingChatOnlyResponse(inference_preset_id=preset_id)
    return JSONResponse(
        content=response.model_dump(mode="json"), headers={"Cache-Control": "no-store"}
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

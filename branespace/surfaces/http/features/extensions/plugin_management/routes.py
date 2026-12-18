from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError
from starlette.concurrency import run_in_threadpool

from branespace.kernel.domain.extensions.plugin_settings import (
    PluginSettingsValidationError as DomainPluginSettingsValidationError,
)
from branespace.kernel.domain.extensions.plugin_settings import validate_plugin_settings_plugin_id
from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.runtime_reconciliation import (
    arm_record_preparation_after_response,
    arm_runtime_rollover_after_response,
)
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.extensions.plugin_management.catalog_schemas import (
    ActivatedPluginContractCatalogResponse,
    PluginContractCatalogResponse,
    PluginListResponse,
    PluginPreflightResponse,
)
from branespace.surfaces.http.features.extensions.plugin_management.contracts import (
    PluginContractCatalogProjectionLimitExceeded,
    PluginLifecycleAgentActivityRejected,
    PluginLifecycleCommand,
    PluginLifecycleCommandRejected,
    PluginLifecycleIdentityConflict,
    PluginRecordPreparationProjection,
    PluginSettingsEndpoint,
    PluginSettingsNotFound,
    PluginSettingsOutcomeUnknown,
    PluginSettingsReleaseReviewRequired,
    PluginSettingsRevisionConflict,
    PluginSettingsUnavailable,
    PluginSettingsValidationRejected,
)
from branespace.surfaces.http.features.extensions.plugin_management.lifecycle_schemas import (
    PluginActivationCommandResponse,
    PluginInstallCommandResponse,
    PluginLifecycleChangeResponse,
    PluginLifecycleIdentityRequest,
    PluginRecordPreparationResponse,
    RuntimeReconciliation,
)
from branespace.surfaces.http.features.extensions.plugin_management.settings_schemas import (
    PluginSettingsListResponse,
    PluginSettingsReplaceRequest,
    PluginSettingsResponse,
    PluginSettingsSchemaCatalogResponse,
)
from branespace.surfaces.http.transport.request_validation import (
    parse_bounded_json_body,
    parse_json_body,
    require_optional_unpadded_request_string,
    sanitized_validation_errors,
)

activated_plugin_contracts_router = APIRouter(prefix="/api/v1", tags=["activated-plugin-contracts"])


@activated_plugin_contracts_router.get(
    "/activated-plugin-contracts",
    response_model=ActivatedPluginContractCatalogResponse,
)
def get_activated_plugin_contracts(
    services: Annotated[HttpServices, Depends(get_http_services)],
) -> ActivatedPluginContractCatalogResponse:
    reader = services.activated_plugin_contract_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Activated plugin contract service was not configured.",
        )
    return ActivatedPluginContractCatalogResponse.model_validate(
        reader.list_activated_plugin_contracts(), from_attributes=True
    )


plugin_contracts_router = APIRouter(prefix="/api/v1", tags=["plugin-contracts"])


@plugin_contracts_router.get("/plugin-contracts", response_model=PluginContractCatalogResponse)
def get_plugin_contracts(
    services: Annotated[HttpServices, Depends(get_http_services)],
) -> PluginContractCatalogResponse:
    reader = services.plugin_contract_catalog_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Plugin contract catalog service was not configured.",
        )
    try:
        projection = reader.list_plugin_contracts()
    except PluginContractCatalogProjectionLimitExceeded as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return PluginContractCatalogResponse.model_validate(projection, from_attributes=True)


plugin_settings_router = APIRouter(prefix="/api/v1/plugin-settings", tags=["plugin-settings"])

NO_STORE_HEADERS = {"Cache-Control": "no-store"}
DEFAULT_PLUGIN_SETTINGS_LIST_LIMIT = 50
MAX_PLUGIN_SETTINGS_LIST_LIMIT = 100
MAX_PLUGIN_LIFECYCLE_REQUEST_BYTES = 2_048


@plugin_settings_router.get("", response_model=PluginSettingsListResponse)
def get_plugin_settings_list(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    limit = require_list_limit(request)
    service = require_plugin_settings_service(services)
    try:
        projection = service.list_plugin_settings(limit=limit)
    except PluginSettingsUnavailable:
        raise_http_error(503, "Plugin settings are temporarily unavailable.")
    response = PluginSettingsListResponse.from_projection(projection)
    return no_store_json(response)


@plugin_settings_router.get("/{plugin_id}", response_model=PluginSettingsResponse)
def get_plugin_settings(
    plugin_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    validated_plugin_id = require_plugin_id(plugin_id)
    service = require_plugin_settings_service(services)
    try:
        projection = service.get_plugin_settings(plugin_id=validated_plugin_id)
    except PluginSettingsNotFound:
        raise_http_error(404, "Plugin settings were not found.")
    except PluginSettingsUnavailable:
        raise_http_error(503, "Plugin settings are temporarily unavailable.")
    response = PluginSettingsResponse.from_projection(projection)
    return no_store_json(response)


@plugin_settings_router.put("/{plugin_id}", response_model=PluginSettingsResponse)
async def put_plugin_settings(
    request: Request,
    plugin_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    validated_plugin_id = require_plugin_id(plugin_id)
    body = await parse_json_body(request, headers=NO_STORE_HEADERS)
    replacement = validate_replace_request(body)
    service = require_plugin_settings_service(services)
    try:
        projection = await run_in_threadpool(
            service.replace_plugin_settings,
            plugin_id=validated_plugin_id,
            expected_revision=replacement.expected_revision,
            settings=replacement.settings,
            **(
                {"expected_manifest_digest": replacement.expected_manifest_digest}
                if replacement.expected_manifest_digest is not None
                else {}
            ),
        )
    except PluginSettingsRevisionConflict:
        raise_http_error(409, "Plugin settings revision conflict.")
    except PluginSettingsReleaseReviewRequired:
        raise_http_error(412, "The saved settings could not be verified for this release.")
    except PluginSettingsOutcomeUnknown:
        raise_http_error(
            503, "Plugin settings outcome is unknown. Inspect current settings before retrying."
        )
    except PluginSettingsValidationRejected:
        raise_http_error(422, "Plugin settings replacement was rejected.")
    except PluginSettingsUnavailable:
        raise_http_error(503, "Plugin settings are temporarily unavailable.")
    response = PluginSettingsResponse.from_projection(projection)
    return no_store_json(response)


def require_plugin_settings_service(services: HttpServices) -> PluginSettingsEndpoint:
    service = services.plugin_settings_service
    if service is None:
        raise_http_error(503, "Plugin settings service was not configured.")
    return service


def require_authority(services: HttpServices, authorization: list[str] | None) -> str:
    verifier = services.local_http_command_authority_verifier
    if verifier is None:
        raise_http_error(
            503,
            "Local HTTP command authority verifier was not configured.",
        )
    if type(authorization) is not list or len(authorization) != 1:
        raise_http_error(401, "Exactly one Authorization header is required.")
    authorization_header = authorization[0]
    if type(authorization_header) is not str:
        raise_http_error(401, "Exactly one Authorization header is required.")
    try:
        authority = verifier.verify(authorization_header=authorization_header)
        if type(authority) is not LocalHttpCommandAuthorityDecision:
            raise TypeError
    except Exception:
        raise_http_error(503, "Local HTTP command authority verifier is unavailable.")
    if not authority.allowed:
        raise_http_error(401, authority.reason)
    if authority.authority_scope is None:
        raise_http_error(
            503,
            "Local HTTP command authority scope was not configured.",
        )
    return authority.authority_scope


def require_plugin_id(value: str) -> str:
    try:
        return validate_plugin_settings_plugin_id(value)
    except DomainPluginSettingsValidationError:
        raise_http_error(422, "plugin_id is invalid.")


def require_list_limit(request: Request) -> int:
    raw_values = request.query_params.getlist("limit")
    if not raw_values:
        return DEFAULT_PLUGIN_SETTINGS_LIST_LIMIT
    if len(raw_values) != 1:
        raise_http_error(422, "limit must be supplied at most once.")
    raw_value = raw_values[0]
    if not raw_value or len(raw_value) > 3 or not raw_value.isascii() or not raw_value.isdecimal():
        raise_http_error(422, "limit must be an integer.")
    limit = int(raw_value)
    if not 1 <= limit <= MAX_PLUGIN_SETTINGS_LIST_LIMIT:
        raise_http_error(
            422,
            f"limit must be between 1 and {MAX_PLUGIN_SETTINGS_LIST_LIMIT}.",
        )
    return limit


def validate_replace_request(body: object) -> PluginSettingsReplaceRequest:
    try:
        request = PluginSettingsReplaceRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(exc),
            headers=NO_STORE_HEADERS,
        ) from None
    require_optional_unpadded_request_string(
        "expected_revision",
        request.expected_revision,
        headers=NO_STORE_HEADERS,
    )
    return request


def no_store_json(
    response: PluginSettingsListResponse | PluginSettingsResponse,
) -> JSONResponse:
    return JSONResponse(
        content=response.model_dump(mode="json"),
        headers=NO_STORE_HEADERS,
    )


def raise_http_error(status_code: int, detail: str) -> NoReturn:
    raise HTTPException(
        status_code=status_code,
        detail=detail,
        headers=NO_STORE_HEADERS,
    )


plugin_settings_schemas_router = APIRouter(prefix="/api/v1", tags=["plugin-settings-schemas"])


@plugin_settings_schemas_router.get(
    "/plugin-settings-schemas",
    response_model=PluginSettingsSchemaCatalogResponse,
)
def get_plugin_settings_schemas(
    services: Annotated[HttpServices, Depends(get_http_services)],
) -> PluginSettingsSchemaCatalogResponse:
    reader = services.plugin_settings_schema_catalog_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Plugin settings schema catalog service was not configured.",
        )
    return PluginSettingsSchemaCatalogResponse.from_projection(
        reader.list_plugin_settings_schemas()
    )


plugins_router = APIRouter(prefix="/api/v1", tags=["plugins"])


@plugins_router.post("/plugins/record-preparation/status", include_in_schema=False)
@plugins_router.post("/plugins/record-preparation/claim", include_in_schema=False)
async def post_preparation_status(
    request: Request, services: Annotated[HttpServices, Depends(get_http_services)]
) -> Response:
    from .preparation_monitor import preparation_monitor_error, preparation_monitor_token

    reader = services.preparation_status_reader
    if reader is None:
        return preparation_monitor_error(404)
    token = await preparation_monitor_token(
        request, listener_host=reader.listener_host, shell_origin=reader.shell_origin
    )
    if isinstance(token, Response):
        return token
    operation = reader.claim if request.url.path.endswith("/claim") else reader.status
    status = await run_in_threadpool(operation, token)
    if status is None:
        return preparation_monitor_error(404)
    return JSONResponse(status, headers=NO_STORE_HEADERS)


@plugins_router.get("/plugins", response_model=PluginListResponse)
def get_plugins(
    services: Annotated[HttpServices, Depends(get_http_services)],
) -> PluginListResponse:
    reader = services.plugin_list_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Plugin list service was not configured.",
        )
    return PluginListResponse.model_validate(reader.list_plugins(), from_attributes=True)


PLUGIN_PREVIEW_UNAVAILABLE = "plugin.preview_unavailable"


@plugins_router.get("/plugins/{plugin_id}/preview")
async def get_plugin_preview(
    request: Request,
    plugin_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> Response:
    """Serve one bound preview image; any mismatch or unusable file is one quiet 404."""
    require_authority(services, authorization)
    validated_plugin_id = require_plugin_id(plugin_id)
    digests = request.query_params.getlist("descriptor_digest")
    if len(digests) != 1 or re.fullmatch(r"sha256:[0-9a-f]{64}", digests[0]) is None:
        raise_http_error(422, "descriptor_digest is invalid.")
    reader = services.plugin_list_reader
    if reader is None:
        raise_http_error(503, "Plugin list service was not configured.")
    preview = await run_in_threadpool(
        reader.read_plugin_preview,
        plugin_id=validated_plugin_id,
        descriptor_digest=digests[0],
    )
    if preview is None:
        raise_http_error(404, PLUGIN_PREVIEW_UNAVAILABLE)
    return Response(
        content=preview.content,
        media_type=preview.media_type,
        headers={**NO_STORE_HEADERS, "X-Content-Type-Options": "nosniff"},
    )


@plugins_router.get("/plugins/preflight", response_model=PluginPreflightResponse)
def get_plugin_preflight(
    services: Annotated[HttpServices, Depends(get_http_services)],
) -> PluginPreflightResponse:
    reader = services.plugin_preflight_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Plugin preflight service was not configured.",
        )
    return PluginPreflightResponse.model_validate(reader.preflight(), from_attributes=True)


@plugins_router.post(
    "/plugins/{plugin_id}/install",
    response_model=PluginInstallCommandResponse,
)
async def post_plugin_install(
    request: Request,
    plugin_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    validated_plugin_id = require_plugin_id(plugin_id)
    identity = await parse_plugin_lifecycle_identity(request)
    command = require_plugin_lifecycle_command(services)
    try:
        projection, cancellation = await _run_lifecycle_command_to_settlement(
            command.install,
            plugin_id=validated_plugin_id,
            **plugin_lifecycle_identity_arguments(identity),
        )
    except PluginLifecycleIdentityConflict:
        raise_http_error(409, "Plugin lifecycle identity conflict.")
    except PluginLifecycleAgentActivityRejected:
        raise_http_error(422, PLUGIN_AGENT_ACTIVITY_CODE)
    except PluginLifecycleCommandRejected:
        raise_http_error(422, "Plugin install was rejected.")
    reconciliation = runtime_reconciliation(
        required=projection.release_replaced
        and _plugin_runtime_change(services, validated_plugin_id),
        services=services,
    )
    if reconciliation == "managed_reconnect":
        arm_runtime_rollover_after_response(request.scope)
    if cancellation is not None:
        raise cancellation
    return no_store_model(
        PluginInstallCommandResponse.from_projection(
            projection,
            runtime_reconciliation=reconciliation,
        )
    )


@plugins_router.post(
    "/plugins/{plugin_id}/enable",
    response_model=PluginLifecycleChangeResponse,
)
async def post_plugin_enable(
    request: Request,
    plugin_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    return await post_plugin_lifecycle_change(
        request=request,
        plugin_id=plugin_id,
        services=services,
        authorization=authorization,
        operation="enable",
    )


@plugins_router.post(
    "/plugins/{plugin_id}/disable",
    response_model=PluginLifecycleChangeResponse,
)
async def post_plugin_disable(
    request: Request,
    plugin_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    return await post_plugin_lifecycle_change(
        request=request,
        plugin_id=plugin_id,
        services=services,
        authorization=authorization,
        operation="disable",
    )


@plugins_router.post(
    "/plugins/{plugin_id}/uninstall",
    response_model=PluginLifecycleChangeResponse,
)
async def post_plugin_uninstall(
    request: Request,
    plugin_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    return await post_plugin_lifecycle_change(
        request=request,
        plugin_id=plugin_id,
        services=services,
        authorization=authorization,
        operation="uninstall",
    )


PLUGIN_AGENT_ACTIVITY_CODE = "plugin.agent_activity"


async def post_plugin_lifecycle_change(
    *,
    request: Request,
    plugin_id: str,
    services: HttpServices,
    authorization: list[str] | None,
    operation: str,
) -> JSONResponse:
    require_authority(services, authorization)
    validated_plugin_id = require_plugin_id(plugin_id)
    identity = await parse_plugin_lifecycle_identity(request)
    command = require_plugin_lifecycle_command(services)
    if operation == "uninstall":
        change = command.uninstall
    elif operation == "enable":
        change = command.enable
    else:
        change = command.disable
    try:
        projection, cancellation = await _run_lifecycle_command_to_settlement(
            change,
            plugin_id=validated_plugin_id,
            **plugin_lifecycle_identity_arguments(identity),
        )
    except PluginLifecycleIdentityConflict:
        raise_http_error(409, "Plugin lifecycle identity conflict.")
    except PluginLifecycleAgentActivityRejected:
        raise_http_error(422, PLUGIN_AGENT_ACTIVITY_CODE)
    except PluginLifecycleCommandRejected:
        raise_http_error(422, f"Plugin {operation} was rejected.")
    required = projection.changed and _plugin_runtime_change(services, validated_plugin_id)
    if required and operation == "uninstall" and identity.expected_lifecycle_state != "enabled":
        required = not _runtime_confirms_plugin_absent(services, validated_plugin_id)
    reconciliation = runtime_reconciliation(
        required=required,
        services=services,
    )
    if reconciliation == "managed_reconnect":
        arm_runtime_rollover_after_response(request.scope)
    if cancellation is not None:
        raise cancellation
    response = no_store_model(
        PluginLifecycleChangeResponse.from_projection(
            projection,
            runtime_reconciliation=reconciliation,
        )
    )
    return response


@plugins_router.post(
    "/plugins/{plugin_id}/activate",
    response_model=PluginActivationCommandResponse,
    responses={202: {"model": PluginRecordPreparationResponse}},
)
async def post_plugin_activate(
    request: Request,
    plugin_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    monitor_headers = request.headers.getlist("branespace-preparation-token")
    if monitor_headers and (
        len(monitor_headers) != 1
        or re.fullmatch(r"[A-Za-z0-9_-]{42}[AEIMQUYcgkosw048]", monitor_headers[0]) is None
    ):
        raise_http_error(422, "Invalid preparation monitor credential.")
    validated_plugin_id = require_plugin_id(plugin_id)
    identity = await parse_plugin_lifecycle_identity(request)
    command = require_plugin_lifecycle_command(services)
    try:
        projection, cancellation = await _run_lifecycle_command_to_settlement(
            command.activate,
            **({"monitor_token": monitor_headers[0]} if monitor_headers else {}),
            plugin_id=validated_plugin_id,
            **plugin_lifecycle_identity_arguments(identity),
        )
    except PluginLifecycleIdentityConflict:
        raise_http_error(409, "Plugin lifecycle identity conflict.")
    except PluginLifecycleAgentActivityRejected:
        raise_http_error(422, PLUGIN_AGENT_ACTIVITY_CODE)
    except PluginLifecycleCommandRejected:
        raise_http_error(422, "Plugin activation was rejected.")
    if isinstance(projection, PluginRecordPreparationProjection):
        arm_record_preparation_after_response(request.scope)
        if cancellation is not None:
            raise cancellation
        return JSONResponse(
            PluginRecordPreparationResponse.from_projection(projection).model_dump(),
            status_code=202,
            headers=NO_STORE_HEADERS,
        )
    reconciliation = runtime_reconciliation(
        required=projection.activated
        and (not projection.already_activated or projection.runtime_reconciliation_required)
        and _plugin_runtime_change(services, validated_plugin_id),
        services=services,
    )
    if reconciliation == "managed_reconnect":
        arm_runtime_rollover_after_response(request.scope)
    if cancellation is not None:
        raise cancellation
    response = no_store_model(
        PluginActivationCommandResponse.from_projection(
            projection,
            runtime_reconciliation=reconciliation,
        )
    )
    return response


def require_plugin_lifecycle_command(services: HttpServices) -> PluginLifecycleCommand:
    command = services.plugin_lifecycle_command
    if command is None:
        raise_http_error(503, "Plugin lifecycle command service was not configured.")
    return command


def _runtime_confirms_plugin_absent(services: HttpServices, plugin_id: str) -> bool:
    reader = services.plugin_runtime_inspection_reader
    if reader is None:
        return False
    try:
        runtime = reader.inspect_runtime()
    except Exception:
        # Removal has already committed. Incomplete mounted evidence requires reconciliation.
        return False
    return (
        runtime.started
        and runtime.lifecycle_error is None
        and runtime.activation_error is None
        and runtime.source_conflict_count == runtime.source_error_count == 0
        and runtime.activated_plugin_omitted_count == 0
        and runtime.activated_plugin_count == len(runtime.activated_plugins)
        and all(identity.plugin_id != plugin_id for identity in runtime.activated_plugins)
        and all(
            result.state == "skipped_not_activated"
            for result in runtime.plugin_results
            if result.plugin_id == plugin_id
        )
    )


def _plugin_runtime_change(services, plugin_id):
    endpoint = services.skill_management_endpoint
    return endpoint is None or endpoint.requires_runtime_reconciliation(plugin_id)


def runtime_reconciliation(
    *,
    required: bool,
    services: HttpServices,
) -> RuntimeReconciliation:
    if not required:
        return "not_required"
    if services.request_runtime_rollover is not None:
        return "managed_reconnect"
    return "manual_development_restart"


async def _run_lifecycle_command_to_settlement[**P, T](
    operation: Callable[P, T],
    /,
    *args: P.args,
    **kwargs: P.kwargs,
) -> tuple[T, asyncio.CancelledError | None]:
    task = asyncio.create_task(run_in_threadpool(operation, *args, **kwargs))
    cancellation: asyncio.CancelledError | None = None
    # ``asyncio.wait`` isolates the command task from repeated cancellation of
    # this route while still letting us preserve the first cancellation.
    while not task.done():
        try:
            await asyncio.wait((task,))
        except asyncio.CancelledError as error:
            if cancellation is None:
                cancellation = error
            continue

    try:
        result = task.result()
    except BaseException:
        if cancellation is not None:
            raise cancellation from None
        raise
    return result, cancellation


async def parse_plugin_lifecycle_identity(
    request: Request,
) -> PluginLifecycleIdentityRequest:
    body = await parse_bounded_json_body(
        request,
        maximum_bytes=MAX_PLUGIN_LIFECYCLE_REQUEST_BYTES,
        headers=NO_STORE_HEADERS,
    )
    try:
        identity = PluginLifecycleIdentityRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(exc),
            headers=NO_STORE_HEADERS,
        ) from None
    require_optional_unpadded_request_string(
        "expected_source_version",
        identity.expected_source_version,
        headers=NO_STORE_HEADERS,
    )
    require_optional_unpadded_request_string(
        "expected_lifecycle_version",
        identity.expected_lifecycle_version,
        headers=NO_STORE_HEADERS,
    )
    return identity


def plugin_lifecycle_identity_arguments(
    identity: PluginLifecycleIdentityRequest,
) -> dict[str, str | None]:
    return {
        "expected_source_version": identity.expected_source_version,
        "expected_source_manifest_digest": identity.expected_source_manifest_digest,
        "expected_lifecycle_version": identity.expected_lifecycle_version,
        "expected_lifecycle_state": identity.expected_lifecycle_state,
    }


def no_store_model(response: BaseModel) -> JSONResponse:
    return JSONResponse(
        content=response.model_dump(mode="json"),
        headers=NO_STORE_HEADERS,
    )

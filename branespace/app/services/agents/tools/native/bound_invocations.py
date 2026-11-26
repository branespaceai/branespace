"""Dedicated bound invocation services for ADR-148 native Agent tools."""

from __future__ import annotations

import inspect
from collections.abc import Callable, Mapping
from contextlib import nullcontext
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from uuid import UUID

from branespace.app.services.agents.runs.sequential.callbacks.native.preparation import (
    PreparedSequentialNativeTool,
    prepare_sequential_native_tool,
)
from branespace.app.services.agents.tools.preparation.storage import (
    profile_read_session,
    runtime_storage_provider,
)
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
    runtime_admission_unavailable_reason,
)
from branespace.app.services.extensions.runtime.facets.agent_tool_facets import (
    AgentToolProviderAuthorityDescriptor,
    AgentToolProviderOption,
    AgentToolProviderOptionsResolverReference,
)
from branespace.app.services.extensions.runtime.loading.dtos import (
    ActivatedPluginManifestDigest,
    ProviderContractSidecarResult,
    ProviderHandlerReference,
)
from branespace.app.services.extensions.runtime.mounted.mount import MountedPluginRuntime
from branespace.app.services.governance.capabilities.invocation_envelopes.dtos import (
    CapabilityInvocationEnvelopePreparationResult,
)
from branespace.app.services.governance.capabilities.invocation_preflights import (
    CAPABILITY_INVOCATION_COMMAND,
)
from branespace.app.services.governance.capabilities.invocations.dtos import (
    CapabilityProviderInvocationResult,
    PreparedCapabilityProviderInvocation,
)
from branespace.app.services.governance.capabilities.invocations.queries import (
    _invoke_provider_handler_membrane,
)
from branespace.app.services.operational_failures.fallback import capture_bound_invocation
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.sequential.contracts.sequential_native_tool_bindings import (
    SequentialNativeToolBinding,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
    CapabilityInvocationResponseEnvelope,
)
from branespace.kernel.domain.capabilities.provider_failures import (
    CapabilityProviderFailureCode,
    provider_failure_code_or_default,
    provider_failure_code_or_none,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.tools.capabilities.image_generation_authority_v2 import (
    ImageGenerationAuthorityScope,
)
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_CAPABILITY_NAME,
    IMAGE_GENERATE_REQUEST_SCHEMA_ID,
    IMAGE_GENERATE_RESPONSE_SCHEMA_ID,
    ImageGenerationRequest,
    ImageGenerationResponse,
    validate_image_generate_response_for_request,
)
from branespace.kernel.domain.tools.capabilities.web_search import (
    WEB_SEARCH_CAPABILITY_NAME,
    WEB_SEARCH_MAX_SOURCES,
    WEB_SEARCH_REQUEST_SCHEMA_ID,
    WEB_SEARCH_RESPONSE_SCHEMA_ID,
    WebSearchRequest,
    WebSearchResponse,
    validate_web_search_response_for_request,
)
from branespace.kernel.domain.tools.capabilities.web_search_authority import (
    WebSearchAuthorityScope,
)
from branespace.kernel.ports.substrate.secrets import SecretVault
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)

from .provider_options import ResolvedAgentToolProviderOption

_BOUND_COMMAND_ORIGINS = frozenset((LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN))
_BOUND_STATES = frozenset(
    (
        "succeeded",
        "authority_denied",
        "unavailable",
        "request_invalid",
        "provider_failed",
        "response_invalid",
        "outcome_unknown",
    )
)
_IMAGE_REASONS = {
    "succeeded": "Bound image generation succeeded.",
    "authority_denied": "Bound image generation authority denied.",
    "unavailable": "Bound image generation unavailable.",
    "request_invalid": "Bound image generation request invalid.",
    "provider_failed": "Bound image generation provider failed.",
    "response_invalid": "Bound image generation response invalid.",
    "outcome_unknown": "Bound image generation outcome is unknown.",
}
_WEB_REASONS = {
    "succeeded": "Bound Web search succeeded.",
    "authority_denied": "Bound Web search authority denied.",
    "unavailable": "Bound Web search unavailable.",
    "request_invalid": "Bound Web search request invalid.",
    "provider_failed": "Bound Web search provider failed.",
    "response_invalid": "Bound Web search response invalid.",
    "outcome_unknown": "Bound Web search outcome is unknown.",
}


@dataclass(frozen=True, slots=True, repr=False)
class BoundImageGenerationInvocationResult:
    """One closed image-generation outcome; response bytes remain process-local."""

    invocation_state: str
    invocation_reason: str
    response: ImageGenerationResponse | None = field(repr=False)
    provider_failure_code: str | None = None

    def __post_init__(self) -> None:
        _validate_result(
            state=self.invocation_state,
            reason=self.invocation_reason,
            response=self.response,
            response_type=ImageGenerationResponse,
            failure_code=self.provider_failure_code,
            reasons=_IMAGE_REASONS,
        )


@dataclass(frozen=True, slots=True, repr=False)
class BoundWebSearchInvocationResult:
    """One closed Web-search outcome containing only bounded typed evidence."""

    invocation_state: str
    invocation_reason: str
    response: WebSearchResponse | None = field(repr=False)
    provider_failure_code: str | None = None

    def __post_init__(self) -> None:
        _validate_result(
            state=self.invocation_state,
            reason=self.invocation_reason,
            response=self.response,
            response_type=WebSearchResponse,
            failure_code=self.provider_failure_code,
            reasons=_WEB_REASONS,
        )


class _CurrentNativeToolState(StrEnum):
    READY = "ready"
    DENIED = "denied"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True, repr=False)
class _CurrentNativeTool:
    state: _CurrentNativeToolState
    prepared: PreparedSequentialNativeTool | None = field(default=None, repr=False)
    runtime: PluginRuntimeLoadingResult | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if (
            type(self.state) is not _CurrentNativeToolState
            or (
                self.state is _CurrentNativeToolState.READY
                and (
                    type(self.prepared) is not PreparedSequentialNativeTool
                    or type(self.runtime) is not PluginRuntimeLoadingResult
                )
            )
            or (
                self.state is not _CurrentNativeToolState.READY
                and (self.prepared is not None or self.runtime is not None)
            )
        ):
            raise ValueError("bound native-tool currentness is invalid.")


@dataclass(frozen=True, slots=True, repr=False)
class _NativeToolInvocationResult:
    state: str
    response: ImageGenerationResponse | WebSearchResponse | None = field(repr=False)
    provider_failure_code: str | None = None


def invoke_bound_image_generation(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    prepared: PreparedSequentialNativeTool,
    invocation_id: str,
    bound_agent_provider_plugin_id: str,
    caller_plugin_id: str,
    prompt: str,
    display_name: str,
    command_origin: str,
    vault: SecretVault | None,
    pre_provider_revalidation: Callable[[], str | None],
    remote=None,
) -> BoundImageGenerationInvocationResult:
    """Invoke only the exact prebound image provider and host-selected model."""

    internal = _invoke_bound_native_tool(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        prepared=prepared,
        invocation_id=invocation_id,
        bound_agent_provider_plugin_id=bound_agent_provider_plugin_id,
        caller_plugin_id=caller_plugin_id,
        capability_name=IMAGE_GENERATE_CAPABILITY_NAME,
        prompt_or_query=prompt,
        display_name=display_name,
        command_origin=command_origin,
        vault=vault,
        pre_provider_revalidation=pre_provider_revalidation,
        remote=remote,
    )
    response = internal.response
    if response is not None and type(response) is not ImageGenerationResponse:
        internal = _NativeToolInvocationResult(
            "outcome_unknown",
            None,
            provider_failure_code_or_default(None),
        )
        response = None
    return BoundImageGenerationInvocationResult(
        invocation_state=internal.state,
        invocation_reason=_IMAGE_REASONS[internal.state],
        response=response,
        provider_failure_code=internal.provider_failure_code,
    )


def invoke_bound_web_search(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    prepared: PreparedSequentialNativeTool,
    invocation_id: str,
    bound_agent_provider_plugin_id: str,
    caller_plugin_id: str,
    query: str,
    command_origin: str,
    vault: SecretVault | None,
    pre_provider_revalidation: Callable[[], str | None],
    remote=None,
) -> BoundWebSearchInvocationResult:
    """Invoke only the exact prebound Web-search provider with eight-source bound."""

    internal = _invoke_bound_native_tool(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        prepared=prepared,
        invocation_id=invocation_id,
        bound_agent_provider_plugin_id=bound_agent_provider_plugin_id,
        caller_plugin_id=caller_plugin_id,
        capability_name=WEB_SEARCH_CAPABILITY_NAME,
        prompt_or_query=query,
        display_name=None,
        command_origin=command_origin,
        vault=vault,
        pre_provider_revalidation=pre_provider_revalidation,
        remote=remote,
    )
    response = internal.response
    if response is not None and type(response) is not WebSearchResponse:
        internal = _NativeToolInvocationResult(
            "outcome_unknown",
            None,
            provider_failure_code_or_default(None),
        )
        response = None
    return BoundWebSearchInvocationResult(
        invocation_state=internal.state,
        invocation_reason=_WEB_REASONS[internal.state],
        response=response,
        provider_failure_code=internal.provider_failure_code,
    )


def _invoke_bound_native_tool(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    prepared: PreparedSequentialNativeTool,
    invocation_id: str,
    bound_agent_provider_plugin_id: str,
    caller_plugin_id: str,
    capability_name: str,
    prompt_or_query: str,
    display_name: str | None,
    command_origin: str,
    vault: SecretVault | None,
    pre_provider_revalidation: Callable[[], str | None],
    remote=None,
) -> _NativeToolInvocationResult:
    try:
        resolved_home = resolve_home(app_home)
        source_roots = _require_source_roots(plugin_source_roots)
        if (
            type(mounted_runtime) is not MountedPluginRuntime
            or type(bound_agent_provider_plugin_id) is not str
            or not bound_agent_provider_plugin_id
            or bound_agent_provider_plugin_id != bound_agent_provider_plugin_id.strip()
            or type(caller_plugin_id) is not str
            or not caller_plugin_id
            or caller_plugin_id != caller_plugin_id.strip()
            or type(command_origin) is not str
            or command_origin not in (*_BOUND_COMMAND_ORIGINS, "remote.channel")
            or not callable(pre_provider_revalidation)
        ):
            raise ValueError
        if command_origin == "remote.channel":
            from branespace.app.services.governance.remote_channels.run import _RemoteTurnAuthority

            if (
                type(remote) is not _RemoteTurnAuthority
                or remote.home != resolved_home
                or remote.presenter is None
            ):
                raise ValueError
            remote.require_current()
        elif remote is not None:
            raise ValueError
        _validate_prepared(prepared, capability_name=capability_name)
    except Exception:
        return _native_result("unavailable")

    if caller_plugin_id != bound_agent_provider_plugin_id:
        return _native_result("authority_denied")

    try:
        exact_invocation_id = _canonical_invocation_id(invocation_id)
    except Exception:
        return _native_result("request_invalid")

    current = _inspect_current_native_tool(
        app_home=resolved_home,
        plugin_source_roots=source_roots,
        mounted_runtime=mounted_runtime,
        prepared=prepared,
        caller_plugin_id=caller_plugin_id,
    )
    if current.state is not _CurrentNativeToolState.READY:
        return _native_result(
            "authority_denied" if current.state is _CurrentNativeToolState.DENIED else "unavailable"
        )

    try:
        request = _host_authored_request(
            prepared=prepared,
            capability_name=capability_name,
            prompt_or_query=prompt_or_query,
            display_name=display_name,
        )
        invocation = _prepared_invocation(
            app_home=resolved_home,
            plugin_source_roots=source_roots,
            runtime=current.runtime,
            prepared=prepared,
            invocation_id=exact_invocation_id,
            caller_plugin_id=caller_plugin_id,
            command_origin=command_origin,
            request=request,
            vault=vault,
        )
    except Exception:
        return _native_result("request_invalid")

    current_prepared = current.prepared
    if type(current_prepared) is not PreparedSequentialNativeTool:
        return _native_result("unavailable")

    def revalidate_immediately_before_handler() -> str | None:
        if remote is not None:
            try:
                remote.require_current()
            except Exception:
                return "authority_denied"
        outer_state = _inspect_outer_revalidation(pre_provider_revalidation)
        if outer_state is not _CurrentNativeToolState.READY:
            return (
                "authority_denied"
                if outer_state is _CurrentNativeToolState.DENIED
                else "unavailable"
            )
        final = _inspect_current_native_tool(
            app_home=resolved_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            prepared=prepared,
            caller_plugin_id=caller_plugin_id,
        )
        if final.state is _CurrentNativeToolState.READY:
            return None
        return (
            "authority_denied" if final.state is _CurrentNativeToolState.DENIED else "unavailable"
        )

    try:
        provider_result = _invoke_provider_handler_membrane(
            preparation=invocation.preparation,
            request_envelope=invocation.request_envelope,
            handler_ref=current_prepared.resolved.handler,
            plugin_source_roots=source_roots,
            vault=vault,
            storage_provider=invocation._storage_provider,
            operation_binding_context=None,
            enforce_bound_connection_type=True,
            bound_connection_type_id=prepared.binding.payload["connection_type_id"],
            provider_exception_is_outcome_unknown=True,
            _operational_result_reporter=capture_bound_invocation(
                invocation,
                connection_type_id=prepared.binding.payload["connection_type_id"],
                invalid_response_is_unknown=True,
            ),
            pre_handler_check=revalidate_immediately_before_handler,
        )
    except Exception:
        return _native_result("outcome_unknown")
    return _validated_provider_result(
        provider_result,
        request=request,
        invocation=invocation,
        prepared=prepared,
        capability_name=capability_name,
    )


def _inspect_current_native_tool(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    prepared: PreparedSequentialNativeTool,
    caller_plugin_id: str,
) -> _CurrentNativeTool:
    try:
        capability_name = prepared.binding.payload["capability_name"]
        _validate_prepared(prepared, capability_name=capability_name)
        runtime = mounted_runtime.loading_result_for_host(
            app_home=app_home,
            source_roots=plugin_source_roots,
        )
        if (
            type(runtime) is not PluginRuntimeLoadingResult
            or runtime_admission_unavailable_reason(runtime, caller_plugin_id=None) is not None
            or runtime_admission_unavailable_reason(
                runtime,
                caller_plugin_id=caller_plugin_id,
            )
            is not None
        ):
            return _CurrentNativeTool(_CurrentNativeToolState.UNAVAILABLE)
        registry = runtime.active_capabilities
        if not registry.has_plugin(caller_plugin_id):
            return _CurrentNativeTool(_CurrentNativeToolState.DENIED)
        binding = prepared.binding.payload
        fresh = prepare_sequential_native_tool(
            home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            capability_name=capability_name,
            provider_id=binding["provider_id"],
            provider_plugin_id=binding["provider_plugin_id"],
            model_id=binding["model_id"],
        )
    except Exception:
        return _CurrentNativeTool(_CurrentNativeToolState.UNAVAILABLE)
    if fresh is None:
        return _CurrentNativeTool(_CurrentNativeToolState.UNAVAILABLE)
    if not _prepared_matches_exact(fresh, prepared):
        return _CurrentNativeTool(_CurrentNativeToolState.DENIED)
    grant_state = _exact_grant_state(
        app_home=app_home,
        caller_plugin_id=caller_plugin_id,
        prepared=prepared,
        runtime=runtime,
    )
    if grant_state is not _CurrentNativeToolState.READY:
        return _CurrentNativeTool(grant_state)
    return _CurrentNativeTool(
        _CurrentNativeToolState.READY,
        prepared=fresh,
        runtime=runtime,
    )


def _exact_grant_state(
    *,
    app_home: Path,
    caller_plugin_id: str,
    prepared: PreparedSequentialNativeTool,
    runtime: PluginRuntimeLoadingResult | None = None,
    storage_session=None,
) -> _CurrentNativeToolState:
    try:
        expected = ScopedPermissionGrant(
            caller_plugin_id=caller_plugin_id,
            capability_name=prepared.binding.payload["capability_name"],
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=prepared.authority_scope.schema_id,
            authority_scope_digest=prepared.authority_scope.digest,
        )
        with (
            nullcontext(storage_session)
            if storage_session is not None
            else profile_read_session(app_home, runtime)
        ) as session:
            record, _ = session.scoped_permissions.get_current_with_event_revision(
                caller_plugin_id=expected.caller_plugin_id,
                capability_name=expected.capability_name,
                risk_class=expected.risk_class,
                authority_scope_schema_id=expected.authority_scope_schema_id,
                authority_scope_digest=expected.authority_scope_digest,
            )
            records = (record,)
    except Exception:
        return _CurrentNativeToolState.UNAVAILABLE
    if type(records) is not tuple or len(records) != 1:
        return _CurrentNativeToolState.UNAVAILABLE
    record = records[0]
    if record is None or (
        type(record) is ScopedPermissionGrantRecord
        and record.status is ScopedPermissionGrantStatus.REVOKED
    ):
        return _CurrentNativeToolState.DENIED
    if (
        type(record) is not ScopedPermissionGrantRecord
        or record.caller_plugin_id != expected.caller_plugin_id
        or record.capability_name != expected.capability_name
        or record.risk_class is not RiskClass.HIGH
        or record.authority_scope_schema_id != expected.authority_scope_schema_id
        or record.authority_scope_digest != expected.authority_scope_digest
        or record.authority_scope != prepared.authority_scope.payload
        or record.status is not ScopedPermissionGrantStatus.ACTIVE
    ):
        return _CurrentNativeToolState.UNAVAILABLE
    return _CurrentNativeToolState.READY


def _host_authored_request(
    *,
    prepared: PreparedSequentialNativeTool,
    capability_name: str,
    prompt_or_query: str,
    display_name: str | None,
) -> ImageGenerationRequest | WebSearchRequest:
    model_id = prepared.binding.payload["model_id"]
    if capability_name == IMAGE_GENERATE_CAPABILITY_NAME:
        return ImageGenerationRequest.from_payload(
            {
                "schema_version": 2,
                "prompt": prompt_or_query,
                "display_name": display_name,
                "model": {"requested_model_id": model_id},
                "generation": {},
                "metadata": {},
            }
        )
    if capability_name == WEB_SEARCH_CAPABILITY_NAME and display_name is None:
        return WebSearchRequest.from_payload(
            {
                "schema_version": 1,
                "query": prompt_or_query,
                "model": {"requested_model_id": model_id},
                "search": {"max_sources": WEB_SEARCH_MAX_SOURCES},
                "metadata": {},
            }
        )
    raise ValueError("bound native-tool request is unsupported.")


def _prepared_invocation(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    runtime: PluginRuntimeLoadingResult | None,
    prepared: PreparedSequentialNativeTool,
    invocation_id: str,
    caller_plugin_id: str,
    command_origin: str,
    request: ImageGenerationRequest | WebSearchRequest,
    vault: SecretVault | None,
) -> PreparedCapabilityProviderInvocation:
    binding = prepared.binding.payload
    capability_name = binding["capability_name"]
    request_envelope = CapabilityInvocationRequestEnvelope(
        invocation_id=_canonical_invocation_id(invocation_id),
        command_name=CAPABILITY_INVOCATION_COMMAND,
        command_origin=command_origin,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        requested_provider_id=binding["provider_id"],
        selected_provider_id=binding["provider_id"],
        selected_provider_plugin_id=binding["provider_plugin_id"],
        selected_capability_name=capability_name,
        selected_risk_class=RiskClass.HIGH.value,
        payload=request.payload,
    )
    preparation = CapabilityInvocationEnvelopePreparationResult(
        app_home=app_home,
        command_name=CAPABILITY_INVOCATION_COMMAND,
        command_origin=command_origin,
        command_allowed=True,
        command_reason="bound native-tool origin admitted",
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        requested_provider_id=binding["provider_id"],
        preparation_state="ready",
        preparation_reason="exact bound native-tool authority matched",
        payload_error=None,
        preflight=None,
        request_envelope=request_envelope,
    )
    return PreparedCapabilityProviderInvocation(
        preparation=preparation,
        request_envelope=request_envelope,
        response_envelope=None,
        plugin_source_roots=plugin_source_roots,
        vault=vault,
        operation_binding_context=None,
        runtime_loading_result=runtime,
        _storage_provider=(
            runtime_storage_provider(app_home, runtime)
            if runtime is not None and runtime._publication_metadata is not None
            else None
        ),
    )


def _validated_provider_result(
    result: CapabilityProviderInvocationResult,
    *,
    request: ImageGenerationRequest | WebSearchRequest,
    invocation: PreparedCapabilityProviderInvocation,
    prepared: PreparedSequentialNativeTool,
    capability_name: str,
) -> _NativeToolInvocationResult:
    expected_request = invocation.request_envelope
    if (
        type(result) is not CapabilityProviderInvocationResult
        or type(expected_request) is not CapabilityInvocationRequestEnvelope
        or result.app_home != invocation.preparation.app_home
        or result.command_name != CAPABILITY_INVOCATION_COMMAND
        or result.command_origin != expected_request.command_origin
        or result.caller_plugin_id != expected_request.caller_plugin_id
        or result.capability_name != capability_name
        or result.requested_provider_id != expected_request.requested_provider_id
        or result.request_envelope is not expected_request
    ):
        return _native_result("outcome_unknown")
    if result.invocation_state == "admission_denied":
        return _native_result("authority_denied")
    if result.invocation_state in {
        "command_denied",
        "handler_missing",
        "not_routed",
        "payload_invalid",
        "unavailable",
    }:
        return _native_result("unavailable")
    if result.invocation_state == "outcome_unknown":
        return _native_result(
            "outcome_unknown",
            failure_code=provider_failure_code_or_default(result.provider_error_reason),
        )
    if result.invocation_state == "provider_failed":
        failure_code = provider_failure_code_or_default(result.provider_error_reason)
        return _native_result(
            (
                "outcome_unknown"
                if failure_code
                in {
                    CapabilityProviderFailureCode.TIMEOUT.value,
                    CapabilityProviderFailureCode.TRANSPORT_FAILED.value,
                }
                else "provider_failed"
            ),
            failure_code=failure_code,
        )
    if result.invocation_state == "response_invalid":
        return _native_result("response_invalid")
    if result.invocation_state != "succeeded":
        return _native_result("outcome_unknown")
    try:
        response_envelope = result.response_envelope
        binding = prepared.binding.payload
        if (
            type(response_envelope) is not CapabilityInvocationResponseEnvelope
            or response_envelope.invocation_id != expected_request.invocation_id
            or response_envelope.provider_id != binding["provider_id"]
            or response_envelope.provider_plugin_id != binding["provider_plugin_id"]
            or response_envelope.capability_name != capability_name
        ):
            raise ValueError
        if capability_name == IMAGE_GENERATE_CAPABILITY_NAME:
            if type(request) is not ImageGenerationRequest:
                raise ValueError
            response: ImageGenerationResponse | WebSearchResponse = (
                ImageGenerationResponse.from_payload(response_envelope.data)
            )
            validate_image_generate_response_for_request(request, response)
            request_schema = IMAGE_GENERATE_REQUEST_SCHEMA_ID
            response_schema = IMAGE_GENERATE_RESPONSE_SCHEMA_ID
        elif capability_name == WEB_SEARCH_CAPABILITY_NAME:
            if type(request) is not WebSearchRequest:
                raise ValueError
            response = WebSearchResponse.from_payload(response_envelope.data)
            validate_web_search_response_for_request(request, response)
            request_schema = WEB_SEARCH_REQUEST_SCHEMA_ID
            response_schema = WEB_SEARCH_RESPONSE_SCHEMA_ID
        else:
            raise ValueError
        trace = response.payload["provider_trace"]
        if (
            trace["provider_id"] != binding["provider_id"]
            or trace["provider_plugin_id"] != binding["provider_plugin_id"]
            or trace["request_schema"] != request_schema
            or trace["response_schema"] != response_schema
        ):
            raise ValueError
    except Exception:
        return _native_result("response_invalid")
    return _native_result("succeeded", response=response)


def _validate_prepared(
    prepared: PreparedSequentialNativeTool,
    *,
    capability_name: str,
) -> None:
    if (
        type(prepared) is not PreparedSequentialNativeTool
        or type(prepared.binding) is not SequentialNativeToolBinding
        or type(prepared.resolved) is not ResolvedAgentToolProviderOption
    ):
        raise ValueError
    binding = prepared.binding.payload
    resolved = prepared.resolved
    expected_authority_type: type[ImageGenerationAuthorityScope] | type[WebSearchAuthorityScope]
    if capability_name == IMAGE_GENERATE_CAPABILITY_NAME:
        expected_authority_type = ImageGenerationAuthorityScope
    elif capability_name == WEB_SEARCH_CAPABILITY_NAME:
        expected_authority_type = WebSearchAuthorityScope
    else:
        raise ValueError
    if (
        type(prepared.authority_scope) is not expected_authority_type
        or type(resolved.provider) is not ActiveCapabilityProviderDescriptor
        or type(resolved.authority) is not AgentToolProviderAuthorityDescriptor
        or type(resolved.activation) is not ActivatedPluginManifestDigest
        or type(resolved.contract) is not ProviderContractSidecarResult
        or type(resolved.option) is not AgentToolProviderOption
        or type(resolved.handler) is not ProviderHandlerReference
        or type(resolved.resolver) is not AgentToolProviderOptionsResolverReference
    ):
        raise ValueError
    prepared.binding.__post_init__()
    prepared.authority_scope.__post_init__()
    resolved.provider.__post_init__()
    resolved.authority.__post_init__()
    resolved.activation.__post_init__()
    resolved.contract.__post_init__()
    resolved.option.__post_init__()
    resolved.handler.__post_init__()
    resolved.resolver.__post_init__()
    expected_authority = expected_authority_type.from_parts(
        provider_id=resolved.provider.provider_id,
        provider_plugin_id=resolved.provider.provider_plugin_id,
        provider_class=resolved.authority.provider_class,
        model_id=resolved.option.model_id,
        data_egress_class=resolved.authority.data_egress_class,
        connection_type_id=resolved.authority.connection_type_id,
    )
    expected_binding = SequentialNativeToolBinding(
        {
            "schema_id": binding["schema_id"],
            "schema_version": binding["schema_version"],
            "capability_name": capability_name,
            "provider_id": resolved.provider.provider_id,
            "provider_plugin_id": resolved.provider.provider_plugin_id,
            "model_id": resolved.option.model_id,
            "activated_manifest_digest": resolved.activation.manifest_digest,
            "runtime_artifact_revision": resolved.activation.runtime_artifact_revision,
            "contract_steward_plugin_id": resolved.contract.steward_plugin_id,
            "contract_id": resolved.contract.contract_id,
            "contract_digest": resolved.contract.contract_digest,
            "runtime_sidecar_steward_plugin_id": resolved.contract.steward_plugin_id,
            "runtime_sidecar_contract_id": resolved.contract.contract_id,
            "runtime_sidecar_contract_digest": resolved.contract.contract_digest,
            "provider_class": resolved.authority.provider_class,
            "data_egress_class": resolved.authority.data_egress_class,
            "connection_type_id": resolved.authority.connection_type_id,
            "authority_scope_schema_id": expected_authority.schema_id,
            "authority_scope_digest": expected_authority.digest,
        }
    )
    if (
        binding["capability_name"] != capability_name
        or resolved.provider.capability_name != capability_name
        or resolved.provider.risk_class is not RiskClass.HIGH
        or resolved.authority.provider_id != resolved.provider.provider_id
        or resolved.authority.provider_plugin_id != resolved.provider.provider_plugin_id
        or resolved.authority.capability_name != capability_name
        or resolved.activation.plugin_id != resolved.provider.provider_plugin_id
        or resolved.activation.runtime_artifact_revision is None
        or resolved.contract.provider_id != resolved.provider.provider_id
        or resolved.contract.provider_plugin_id != resolved.provider.provider_plugin_id
        or resolved.contract.capability_name != capability_name
        or resolved.contract.activated_manifest_digest != resolved.activation.manifest_digest
        or resolved.contract.runtime_artifact_revision
        != resolved.activation.runtime_artifact_revision
        or resolved.option.availability != "available"
        or resolved.handler.provider_id != resolved.provider.provider_id
        or resolved.handler.provider_plugin_id != resolved.provider.provider_plugin_id
        or resolved.handler.capability_name != capability_name
        or resolved.handler.accepts_context is not True
        or resolved.resolver.provider_id != resolved.provider.provider_id
        or resolved.resolver.provider_plugin_id != resolved.provider.provider_plugin_id
        or resolved.resolver.capability_name != capability_name
        or prepared.authority_scope != expected_authority
        or prepared.binding != expected_binding
    ):
        raise ValueError


def _prepared_matches_exact(
    current: PreparedSequentialNativeTool,
    sealed: PreparedSequentialNativeTool,
) -> bool:
    try:
        capability_name = sealed.binding.payload["capability_name"]
        _validate_prepared(current, capability_name=capability_name)
        _validate_prepared(sealed, capability_name=capability_name)
        return (
            current.binding == sealed.binding
            and current.authority_scope == sealed.authority_scope
            and current.resolved.provider == sealed.resolved.provider
            and current.resolved.authority == sealed.resolved.authority
            and current.resolved.activation == sealed.resolved.activation
            and current.resolved.contract == sealed.resolved.contract
            and current.resolved.option == sealed.resolved.option
            and current.resolved.handler == sealed.resolved.handler
            and current.resolved.handler._runtime_artifact_snapshot
            is sealed.resolved.handler._runtime_artifact_snapshot
            and current.resolved.resolver == sealed.resolved.resolver
            and current.resolved.resolver.resolver is sealed.resolved.resolver.resolver
        )
    except Exception:
        return False


def _inspect_outer_revalidation(
    callback: Callable[[], str | None],
) -> _CurrentNativeToolState:
    try:
        state = callback()
    except Exception:
        return _CurrentNativeToolState.UNAVAILABLE
    try:
        if inspect.isawaitable(state) or inspect.isgenerator(state) or inspect.isasyncgen(state):
            _close_escaped_callable_result(state)
            return _CurrentNativeToolState.UNAVAILABLE
    except Exception:
        return _CurrentNativeToolState.UNAVAILABLE
    if state is None:
        return _CurrentNativeToolState.READY
    if type(state) is str and state == "authority_denied":
        return _CurrentNativeToolState.DENIED
    return _CurrentNativeToolState.UNAVAILABLE


def _close_escaped_callable_result(result: object) -> None:
    if inspect.isasyncgen(result):
        closer = getattr(result, "aclose", None)
        if callable(closer):
            pending_close = closer()
            close = getattr(pending_close, "close", None)
            if callable(close):
                close()
        return
    if not (inspect.isawaitable(result) or inspect.isgenerator(result)):
        return
    close = getattr(result, "close", None)
    if callable(close):
        close()


def _validate_result(
    *,
    state: str,
    reason: str,
    response: object | None,
    response_type: type[object],
    failure_code: str | None,
    reasons: Mapping[str, str],
) -> None:
    if (
        type(state) is not str
        or state not in _BOUND_STATES
        or type(reason) is not str
        or reason != reasons.get(state)
        or (state == "succeeded" and type(response) is not response_type)
        or (state != "succeeded" and response is not None)
        or (
            state in {"provider_failed", "outcome_unknown"}
            and provider_failure_code_or_none(failure_code) is None
        )
        or (state not in {"provider_failed", "outcome_unknown"} and failure_code is not None)
    ):
        raise ValueError("bound native-tool result is invalid.")


def _require_source_roots(plugin_source_roots: tuple[Path, ...]) -> tuple[Path, ...]:
    if type(plugin_source_roots) is not tuple or any(
        not isinstance(root, Path) for root in plugin_source_roots
    ):
        raise ValueError
    return tuple(Path(root).resolve(strict=False) for root in plugin_source_roots)


def _canonical_invocation_id(value: object) -> str:
    if type(value) is not str:
        raise ValueError("bound invocation id must be a canonical UUID.")
    try:
        parsed = UUID(value)
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValueError("bound invocation id must be a canonical UUID.") from exc
    if str(parsed) != value:
        raise ValueError("bound invocation id must be a canonical UUID.")
    return value


def _native_result(
    state: str,
    *,
    response: ImageGenerationResponse | WebSearchResponse | None = None,
    failure_code: str | None = None,
) -> _NativeToolInvocationResult:
    if state in {"provider_failed", "outcome_unknown"} and failure_code is None:
        failure_code = provider_failure_code_or_default(None)
    return _NativeToolInvocationResult(
        state=state,
        response=response,
        provider_failure_code=failure_code,
    )


__all__ = (
    "BoundImageGenerationInvocationResult",
    "BoundWebSearchInvocationResult",
    "invoke_bound_image_generation",
    "invoke_bound_web_search",
)

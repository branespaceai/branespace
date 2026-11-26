from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult
from branespace.app.services.extensions.runtime.loading.lifetime import runtime_result_handoff
from branespace.app.services.governance.capabilities.admissions import (
    CapabilityAdmissionInspectionResult,
    CapabilityAdmissionProviderResult,
    inspect_capability_admission,
)
from branespace.app.services.governance.capabilities.admissions.observations import (
    PermissionAdmissionObservation,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_CAPABILITY_NAME,
)
from branespace.kernel.domain.capabilities.capability_routing import (
    CapabilityRouteRequest,
)
from branespace.kernel.domain.computer.resources.artifact_acquisition import (
    COMPUTER_ARTIFACT_ACQUISITION_CAPABILITY_NAME,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
)
from branespace.kernel.domain.construction_flows.primitives import (
    CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
)
from branespace.kernel.domain.domain_records.external_authority import (
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
)
from branespace.kernel.domain.domain_records.plugin_local_authority import (
    DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME,
)
from branespace.kernel.domain.governance.channel_setup_contracts import CHANNEL_SETUP_CAPABILITIES
from branespace.kernel.domain.governance.channel_transport import CHANNEL_TRANSPORT_CAPABILITIES
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDecision,
    CommandDescriptor,
    CommandRequest,
)
from branespace.kernel.domain.governance.permissions import PermissionRequest
from branespace.kernel.domain.memory.memory_management import (
    MEMORY_ITEM_FORGET_CAPABILITY_NAME,
    MEMORY_ITEMS_QUERY_CAPABILITY_NAME,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_REVECTORIZE_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.relevance.query_v1 import RELEVANCE_QUERY_CAPABILITY_NAME
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_CAPABILITY_NAME,
)
from branespace.kernel.domain.tools.capabilities.web_search import WEB_SEARCH_CAPABILITY_NAME
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.services.commands import CommandPolicy

from .dtos import (
    CapabilityInvocationPreflightInspectionResult,
    CapabilityInvocationPreflightProviderResult,
)

CAPABILITY_INVOCATION_COMMAND = "kernel.capability_invocations.invoke"
LOCAL_HTTP_MODEL_INFERENCE_UNSUPPORTED_REASON = (
    "model.infer is not available through the generic local HTTP capability surface."
)
GENERIC_AGENT_RUN_UNSUPPORTED_REASON = (
    "agent.run is not available through generic capability invocation."
)
GENERIC_MODEL_EMBED_UNSUPPORTED_REASON = (
    "model.embed is not available through generic capability invocation."
)
_GENERIC_CAPABILITY_INVOCATION_EXCLUSIONS = frozenset(
    (
        *CHANNEL_TRANSPORT_CAPABILITIES,
        *CHANNEL_SETUP_CAPABILITIES,
        AGENT_RUN_CAPABILITY_NAME,
        AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME,
        COMPUTER_EXECUTE_CAPABILITY_NAME,
        COMPUTER_ARTIFACT_ACQUISITION_CAPABILITY_NAME,
        CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
        DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
        DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME,
        MODEL_EMBED_CAPABILITY_NAME,
        MEMORY_OBSERVE_CAPABILITY_NAME,
        MEMORY_RECALL_CAPABILITY_NAME,
        MEMORY_REVECTORIZE_CAPABILITY_NAME,
        MEMORY_ITEMS_QUERY_CAPABILITY_NAME,
        MEMORY_ITEM_FORGET_CAPABILITY_NAME,
        RELEVANCE_QUERY_CAPABILITY_NAME,
        IMAGE_GENERATE_CAPABILITY_NAME,
        WEB_SEARCH_CAPABILITY_NAME,
        "agent.run.tool_use",
        "ollama.runtime.inspect",
        "ollama.runtime.setup",
        "profile.route",
        "context.compact",
        "schedule.next",
        "mcp.catalog.read",
        "mcp.tool.invoke",
        "connection.authorization.oauth.metadata.read",
        "connection.authorization.oauth.client.setup",
        "connection.authorization.oauth.browser.launch",
        "connection.authorization.oauth.code.exchange",
        "connection.authorization.oauth.token.refresh",
    )
)

CAPABILITY_INVOCATION_COMMAND_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=CAPABILITY_INVOCATION_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN),
        ),
    )
)


def decide_capability_invocation_command(
    *,
    command_origin: str,
) -> CommandDecision:
    return CAPABILITY_INVOCATION_COMMAND_POLICY.decide(
        CommandRequest(
            command_name=CAPABILITY_INVOCATION_COMMAND,
            origin=command_origin,
        )
    )


def generic_capability_invocation_unsupported_reason(
    capability_name: object,
) -> str | None:
    if (
        isinstance(capability_name, str)
        and capability_name in _GENERIC_CAPABILITY_INVOCATION_EXCLUSIONS
    ):
        return f"{capability_name} is not available through generic capability invocation."
    return None


def inspect_capability_invocation_preflight(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    command_origin: str,
    provider_id: str | None = None,
    plugin_source_roots: Iterable[Path] = (),
    runtime_loading_result: PluginRuntimeLoadingResult | None = None,
    storage_provider: ConversationStorageProvider | None = None,
    _permission_observation: PermissionAdmissionObservation | None = None,
    _permission_reader=None,
) -> CapabilityInvocationPreflightInspectionResult:
    command_decision = decide_capability_invocation_command(
        command_origin=command_origin,
    )

    if not command_decision.allowed:
        return command_denied_result(
            command_name=command_decision.command_name,
            command_origin=command_decision.origin,
            command_reason=command_decision.reason,
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            requested_provider_id=provider_id,
        )

    unsupported_reason = generic_capability_invocation_unsupported_reason(capability_name)
    if unsupported_reason is not None:
        return command_denied_result(
            command_name=command_decision.command_name,
            command_origin=command_decision.origin,
            command_reason=unsupported_reason,
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            requested_provider_id=provider_id,
        )

    permission_request = PermissionRequest(
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
    )
    route_request = CapabilityRouteRequest(
        capability_name=capability_name,
        provider_id=provider_id,
    )

    admission = inspect_capability_admission(
        home=home,
        caller_plugin_id=permission_request.caller_plugin_id,
        capability_name=permission_request.capability_name,
        provider_id=route_request.provider_id,
        plugin_source_roots=plugin_source_roots,
        runtime_loading_result=runtime_loading_result,
        storage_provider=storage_provider,
        _permission_observation=_permission_observation,
        _permission_reader=_permission_reader,
    )
    with runtime_result_handoff(
        admission.runtime_loading_result, owned=runtime_loading_result is None
    ):
        return result_from_admission(
            command_name=command_decision.command_name,
            command_origin=command_decision.origin,
            command_reason=command_decision.reason,
            admission=admission,
        )


def inspect_local_http_capability_invocation_preflight(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    provider_id: str | None = None,
    plugin_source_roots: Iterable[Path] = (),
    runtime_loading_result: PluginRuntimeLoadingResult | None = None,
    storage_provider: ConversationStorageProvider | None = None,
) -> CapabilityInvocationPreflightInspectionResult:
    if capability_name == MODEL_INFER_CAPABILITY_NAME:
        decision = decide_capability_invocation_command(
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        )
        return command_denied_result(
            command_name=decision.command_name,
            command_origin=decision.origin,
            command_reason=LOCAL_HTTP_MODEL_INFERENCE_UNSUPPORTED_REASON,
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            requested_provider_id=provider_id,
        )
    return inspect_capability_invocation_preflight(
        home=home,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        provider_id=provider_id,
        plugin_source_roots=plugin_source_roots,
        runtime_loading_result=runtime_loading_result,
        storage_provider=storage_provider,
    )


def command_denied_result(
    *,
    command_name: str,
    command_origin: str,
    command_reason: str,
    caller_plugin_id: str,
    capability_name: str,
    requested_provider_id: str | None,
) -> CapabilityInvocationPreflightInspectionResult:
    return CapabilityInvocationPreflightInspectionResult(
        app_home=None,
        command_name=command_name,
        command_origin=command_origin,
        command_allowed=False,
        command_reason=command_reason,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        requested_provider_id=requested_provider_id,
        preflight_state="command_denied",
        preflight_reason=command_reason,
        admission_state=None,
        admission_reason=None,
        database_error=None,
        grant_read_error=None,
        runtime_lifecycle_error=None,
        runtime_activation_error=None,
        runtime_failed_import_count=0,
        runtime_failed_entrypoint_count=0,
        runtime_failed_provider_validation_count=0,
        source_error_count=0,
        source_conflict_count=0,
        route_state=None,
        route_reason=None,
        provider_count=0,
        provider_omitted_count=0,
        selected_provider_id=None,
        selected_provider_plugin_id=None,
        selected_capability_name=None,
        selected_risk_class=None,
        permission_allowed=None,
        permission_reason=None,
        caller_active=False,
        caller_declares_capability=False,
        providers=(),
        provider_handler_count=0,
        selected_provider_handler_registered=None,
        handler_ready=None,
    )


def result_from_admission(
    *,
    command_name: str,
    command_origin: str,
    command_reason: str,
    admission: CapabilityAdmissionInspectionResult,
) -> CapabilityInvocationPreflightInspectionResult:
    return CapabilityInvocationPreflightInspectionResult(
        app_home=admission.app_home,
        command_name=command_name,
        command_origin=command_origin,
        command_allowed=True,
        command_reason=command_reason,
        caller_plugin_id=admission.caller_plugin_id,
        capability_name=admission.capability_name,
        requested_provider_id=admission.requested_provider_id,
        preflight_state=preflight_state_from_admission(admission),
        preflight_reason=preflight_reason_from_admission(admission),
        admission_state=admission.admission_state,
        admission_reason=admission.admission_reason,
        database_error=admission.database_error,
        grant_read_error=admission.grant_read_error,
        runtime_lifecycle_error=admission.runtime_lifecycle_error,
        runtime_activation_error=admission.runtime_activation_error,
        runtime_failed_import_count=admission.runtime_failed_import_count,
        runtime_failed_entrypoint_count=admission.runtime_failed_entrypoint_count,
        runtime_failed_provider_validation_count=(
            admission.runtime_failed_provider_validation_count
        ),
        source_error_count=admission.source_error_count,
        source_conflict_count=admission.source_conflict_count,
        route_state=admission.route_state,
        route_reason=admission.route_reason,
        provider_count=admission.provider_count,
        provider_omitted_count=admission.provider_omitted_count,
        selected_provider_id=admission.selected_provider_id,
        selected_provider_plugin_id=admission.selected_provider_plugin_id,
        selected_capability_name=admission.selected_capability_name,
        selected_risk_class=admission.selected_risk_class,
        permission_allowed=admission.permission_allowed,
        permission_reason=admission.permission_reason,
        caller_active=admission.caller_active,
        caller_declares_capability=admission.caller_declares_capability,
        providers=provider_results(admission.providers),
        provider_handler_count=admission.provider_handler_count,
        selected_provider_handler_registered=(
            selected_provider_handler_registered_from_admission(admission)
        ),
        selected_provider_handler_accepts_context=(
            selected_provider_handler_accepts_context_from_admission(admission)
        ),
        handler_ready=handler_ready_from_admission(admission),
        runtime_loading_result=admission.runtime_loading_result,
    )


def preflight_state_from_admission(admission: CapabilityAdmissionInspectionResult) -> str:
    if not admission.admission_available:
        return "unavailable"
    if admission.admission_state == "not_routed":
        return "not_routed"
    if admission.admission_state == "denied":
        return "admission_denied"
    if admission.admission_state == "admitted":
        if admission.selected_provider_handler_registered is True:
            return "ready"
        return "handler_missing"
    return "unavailable"


def preflight_reason_from_admission(admission: CapabilityAdmissionInspectionResult) -> str:
    if admission.admission_state == "admitted" and (
        admission.selected_provider_handler_registered is not True
    ):
        return "selected provider has no registered handler."
    if admission.admission_reason is not None:
        return admission.admission_reason
    if not admission.admission_available:
        return "capability admission unavailable."
    return f"capability admission state {admission.admission_state}."


def selected_provider_handler_registered_from_admission(
    admission: CapabilityAdmissionInspectionResult,
) -> bool | None:
    if admission.admission_state not in {"admitted", "denied"}:
        return None
    return admission.selected_provider_handler_registered


def selected_provider_handler_accepts_context_from_admission(
    admission: CapabilityAdmissionInspectionResult,
) -> bool | None:
    if admission.admission_state not in {"admitted", "denied"}:
        return None
    return admission.selected_provider_handler_accepts_context


def handler_ready_from_admission(
    admission: CapabilityAdmissionInspectionResult,
) -> bool | None:
    if admission.admission_state in {"unavailable", "not_routed"}:
        return None
    if admission.admission_state == "denied":
        return False
    if admission.admission_state == "admitted":
        return admission.selected_provider_handler_registered is True
    return None


def provider_results(
    providers: Iterable[CapabilityAdmissionProviderResult],
) -> tuple[CapabilityInvocationPreflightProviderResult, ...]:
    return tuple(provider_result(provider) for provider in providers)


def provider_result(
    provider: CapabilityAdmissionProviderResult,
) -> CapabilityInvocationPreflightProviderResult:
    return CapabilityInvocationPreflightProviderResult(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=provider.capability_name,
        risk_class=provider.risk_class,
        handler_registered=provider.handler_registered,
        handler_accepts_context=provider.handler_accepts_context,
    )

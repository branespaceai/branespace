from __future__ import annotations

from dataclasses import dataclass, field

from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    ModelInferenceProviderAuthorityDescriptor,
    PluginRuntimeLoadingResult,
    ProviderHandlerReference,
    runtime_admission_unavailable_reason,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunAuthorityScope,
    AgentRunBinding,
    AgentRunInitiator,
    AgentRunModelRequirementDescriptor,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_EXECUTION_PROFILE,
    AGENT_RUN_LIVE_SINGLE_MOVE_EXECUTION_PROFILES,
    AgentRunContractValidationError,
    agent_run_execution_profile_is_contextual,
)
from branespace.kernel.domain.agents.runs.binding_facts import AgentRunBindingFacts
from branespace.kernel.domain.agents.runs.managed_execution import ManagedAgentRunOrigin
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_DELEGATED,
    PROVIDER_CLASS_COMPOSITE_MODEL,
    ModelInferenceAuthorityScope,
    ModelInferenceAuthorityValidationError,
)
from branespace.kernel.domain.models.model_inference_contextual import (
    MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
    MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)

CALLER_INACTIVE_REASON = "caller plugin is not active for agent run authority."
CALLER_CAPABILITY_MISSING_REASON = "caller plugin does not require agent.run."
AGENT_PROVIDER_UNAVAILABLE_REASON = "agent provider is not active for agent.run."
AGENT_PROVIDER_AMBIGUOUS_REASON = "agent provider binding is ambiguous."
AGENT_PROVIDER_RISK_REASON = "agent provider risk class must be high."
AGENT_PROVIDER_DEPENDENCY_REASON = "agent provider plugin does not require model.infer."
AGENT_HANDLER_MISSING_REASON = "agent provider must have exactly one matching handler."
AGENT_HANDLER_STALE_REASON = "agent provider handler does not match the selected provider."
AGENT_HANDLER_CONTEXT_REASON = "agent provider handler must accept context."
RUNTIME_REQUIREMENT_MISSING_REASON = (
    "agent provider must have exactly one matching runtime requirement."
)
RUNTIME_REQUIREMENT_STALE_REASON = "agent provider runtime requirement is stale."
MODEL_PROVIDER_UNAVAILABLE_REASON = "model provider is not active for model.infer."
MODEL_PROVIDER_AMBIGUOUS_REASON = "model provider binding is ambiguous."
MODEL_PROVIDER_RISK_REASON = "model provider risk class must be high."
MODEL_HANDLER_MISSING_REASON = "model provider must have exactly one matching handler."
MODEL_HANDLER_STALE_REASON = "model provider handler does not match the selected provider."
MODEL_AUTHORITY_MISSING_REASON = (
    "model provider must have exactly one matching model inference authority."
)
MODEL_AUTHORITY_STALE_REASON = "model provider authority does not match the selected provider."
SAME_PLUGIN_PROVIDER_REASON = "agent and model providers must be owned by different plugins."
MODEL_DOWNSTREAM_REQUIREMENT_REASON = "bound model provider must not require a downstream model."
MODEL_PROVIDER_TERMINAL_REASON = "bound model provider must be terminal."
MANIFEST_DIGEST_MISSING_REASON = (
    "selected provider plugin must have exactly one activated manifest digest."
)
MANIFEST_DIGEST_STALE_REASON = "activated manifest digest does not match selected provider plugin."
REVALIDATION_DRIFT_REASON = "prepared agent run binding changed during revalidation."
MODEL_CONTEXTUAL_CONTRACT_REASON = (
    "model provider does not implement the contextual inference contract."
)
EXECUTION_PROFILE_LIVE_BINDING_REASON = (
    "agent run execution profile is unavailable for live binding."
)


class AgentRunBindingError(ValueError):
    """Raised when an exact ADR-116 operation binding cannot be derived."""


class AgentRunHandlerMissingError(AgentRunBindingError):
    """Raised when a selected provider has no unique canonical runtime handler."""


@dataclass(frozen=True, slots=True)
class PreparedAgentRunBinding:
    initiator: AgentRunInitiator
    agent_provider: ActiveCapabilityProviderDescriptor
    agent_handler: ProviderHandlerReference = field(repr=False, compare=False)
    runtime_requirement: AgentRunModelRequirementDescriptor
    model_provider: ActiveCapabilityProviderDescriptor
    model_handler: ProviderHandlerReference = field(repr=False, compare=False)
    model_authority: ModelInferenceProviderAuthorityDescriptor
    model_authority_scope: ModelInferenceAuthorityScope
    binding: AgentRunBinding
    authority_scope: AgentRunAuthorityScope

    @property
    def facts(self) -> AgentRunBindingFacts:
        return AgentRunBindingFacts(
            initiator=self.initiator,
            binding=self.binding,
            authority_scope=self.authority_scope,
            model_authority_scope=self.model_authority_scope,
        )

    @property
    def caller_plugin_id(self) -> str | None:
        return self.initiator.caller_plugin_id

    @property
    def agent_provider_id(self) -> str:
        return self.agent_provider.provider_id

    @property
    def agent_provider_plugin_id(self) -> str:
        return self.agent_provider.provider_plugin_id

    @property
    def model_provider_id(self) -> str:
        return self.model_provider.provider_id

    @property
    def model_provider_plugin_id(self) -> str:
        return self.model_provider.provider_plugin_id

    @property
    def selected_model_id(self) -> str:
        return self.binding.payload["selected_model_id"]

    @property
    def execution_profile(self) -> str:
        return self.binding.payload["execution_profile"]


def prepare_agent_run_binding(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    caller_plugin_id: str,
    agent_provider_id: str | None,
    model_provider_id: str | None,
    model_id: str | None,
    execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
) -> PreparedAgentRunBinding:
    """Derive a plugin-delegated agent/model binding from one runtime snapshot."""
    return _prepare_agent_run_binding(
        runtime_snapshot=runtime_snapshot,
        initiator=AgentRunInitiator.for_plugin(caller_plugin_id),
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        execution_profile=execution_profile,
    )


def prepare_agent_run_surface_binding(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    command_origin: str,
    agent_provider_id: str | None,
    model_provider_id: str | None,
    model_id: str | None,
    execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
) -> PreparedAgentRunBinding:
    """Derive a direct local-operator binding from one runtime snapshot."""
    return _prepare_agent_run_binding(
        runtime_snapshot=runtime_snapshot,
        initiator=AgentRunInitiator.for_local_operator(command_origin=command_origin),
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        execution_profile=execution_profile,
    )


def prepare_managed_agent_run_binding(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    origin: ManagedAgentRunOrigin,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
) -> PreparedAgentRunBinding:
    """Derive exact registered contracts; enrollment and policy remain separate gates."""
    origin.require_operation(operation_id=origin.operation_id, execution_profile=execution_profile)
    return _prepare_agent_run_binding(
        runtime_snapshot=runtime_snapshot,
        initiator=AgentRunInitiator.for_managed_origin(origin),
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        execution_profile=execution_profile,
    )


def _prepare_agent_run_binding(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    initiator: AgentRunInitiator,
    agent_provider_id: str | None,
    model_provider_id: str | None,
    model_id: str | None,
    execution_profile: str,
) -> PreparedAgentRunBinding:
    """Derive one exact composed agent/model binding from one runtime snapshot."""
    if not isinstance(runtime_snapshot, PluginRuntimeLoadingResult):
        raise AgentRunBindingError("runtime_snapshot must be a PluginRuntimeLoadingResult.")
    if not isinstance(initiator, AgentRunInitiator):
        raise AgentRunBindingError("initiator must be an AgentRunInitiator.")
    if execution_profile not in AGENT_RUN_LIVE_SINGLE_MOVE_EXECUTION_PROFILES:
        raise AgentRunBindingError(EXECUTION_PROFILE_LIVE_BINDING_REASON)

    agent_provider_id = _required_selection("agent_provider_id", agent_provider_id)
    model_provider_id = _required_selection("model_provider_id", model_provider_id)
    model_id = _required_selection("model_id", model_id)

    runtime_unavailable_reason = runtime_admission_unavailable_reason(
        runtime_snapshot,
        caller_plugin_id=initiator.caller_plugin_id,
    )
    if runtime_unavailable_reason is not None:
        raise AgentRunBindingError(runtime_unavailable_reason)

    registry = runtime_snapshot.active_capabilities
    if initiator.caller_plugin_id is not None:
        if not registry.has_plugin(initiator.caller_plugin_id):
            raise AgentRunBindingError(CALLER_INACTIVE_REASON)
        if not registry.plugin_requires(initiator.caller_plugin_id, AGENT_RUN_CAPABILITY_NAME):
            raise AgentRunBindingError(CALLER_CAPABILITY_MISSING_REASON)

    agent_provider = _selected_provider(
        runtime_snapshot=runtime_snapshot,
        capability_name=AGENT_RUN_CAPABILITY_NAME,
        provider_id=agent_provider_id,
        unavailable_reason=AGENT_PROVIDER_UNAVAILABLE_REASON,
        ambiguous_reason=AGENT_PROVIDER_AMBIGUOUS_REASON,
    )
    if agent_provider.risk_class is not RiskClass.HIGH:
        raise AgentRunBindingError(AGENT_PROVIDER_RISK_REASON)
    if not registry.plugin_requires(
        agent_provider.provider_plugin_id,
        MODEL_INFER_CAPABILITY_NAME,
    ):
        raise AgentRunBindingError(AGENT_PROVIDER_DEPENDENCY_REASON)
    agent_handler = _exact_handler(
        runtime_snapshot=runtime_snapshot,
        provider=agent_provider,
        missing_reason=AGENT_HANDLER_MISSING_REASON,
        stale_reason=AGENT_HANDLER_STALE_REASON,
        context_required=True,
    )
    runtime_requirement = _exact_runtime_requirement(
        runtime_snapshot=runtime_snapshot,
        agent_provider=agent_provider,
        execution_profile=execution_profile,
    )

    model_provider = _selected_provider(
        runtime_snapshot=runtime_snapshot,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        provider_id=model_provider_id,
        unavailable_reason=MODEL_PROVIDER_UNAVAILABLE_REASON,
        ambiguous_reason=MODEL_PROVIDER_AMBIGUOUS_REASON,
    )
    if model_provider.risk_class is not RiskClass.HIGH:
        raise AgentRunBindingError(MODEL_PROVIDER_RISK_REASON)
    if model_provider.provider_plugin_id == agent_provider.provider_plugin_id:
        raise AgentRunBindingError(SAME_PLUGIN_PROVIDER_REASON)
    model_handler = _exact_handler(
        runtime_snapshot=runtime_snapshot,
        provider=model_provider,
        missing_reason=MODEL_HANDLER_MISSING_REASON,
        stale_reason=MODEL_HANDLER_STALE_REASON,
        context_required=False,
    )
    model_authority = _exact_model_authority(
        runtime_snapshot=runtime_snapshot,
        model_provider=model_provider,
    )
    if agent_run_execution_profile_is_contextual(execution_profile):
        contextual_sidecars = tuple(
            sidecar
            for sidecar in runtime_snapshot.provider_contract_sidecars
            if sidecar.provider_id == model_provider.provider_id
            and sidecar.provider_plugin_id == model_provider.provider_plugin_id
            and sidecar.capability_name == MODEL_INFER_CAPABILITY_NAME
            and sidecar.steward_plugin_id == MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID
            and sidecar.contract_id == MODEL_INFER_CONTEXTUAL_CONTRACT_ID
            and sidecar.contract_digest == MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST
        )
        if len(contextual_sidecars) != 1:
            raise AgentRunBindingError(MODEL_CONTEXTUAL_CONTRACT_REASON)
    if any(
        getattr(requirement, "provider_id", None) == model_provider.provider_id
        for requirement in runtime_snapshot.model_inference_downstream_requirements
    ):
        raise AgentRunBindingError(MODEL_DOWNSTREAM_REQUIREMENT_REASON)
    if (
        model_authority.provider_class == PROVIDER_CLASS_COMPOSITE_MODEL
        or model_authority.data_egress_class == DATA_EGRESS_CLASS_DELEGATED
    ):
        raise AgentRunBindingError(MODEL_PROVIDER_TERMINAL_REASON)

    agent_manifest_digest = _exact_manifest_digest(
        runtime_snapshot=runtime_snapshot,
        plugin_id=agent_provider.provider_plugin_id,
    )
    model_manifest_digest = _exact_manifest_digest(
        runtime_snapshot=runtime_snapshot,
        plugin_id=model_provider.provider_plugin_id,
    )

    try:
        model_authority_scope = ModelInferenceAuthorityScope.from_parts(
            provider_id=model_provider.provider_id,
            provider_plugin_id=model_provider.provider_plugin_id,
            provider_class=model_authority.provider_class,
            model_id=model_id,
            data_egress_class=model_authority.data_egress_class,
            connection_type_id=model_authority.connection_type_id,
        )
        binding = AgentRunBinding.from_parts(
            agent_provider_id=agent_provider.provider_id,
            agent_provider_plugin_id=agent_provider.provider_plugin_id,
            agent_activated_manifest_digest=agent_manifest_digest,
            model_provider_id=model_provider.provider_id,
            model_provider_plugin_id=model_provider.provider_plugin_id,
            model_activated_manifest_digest=model_manifest_digest,
            model_provider_class=model_authority.provider_class,
            model_data_egress_class=model_authority.data_egress_class,
            model_connection_type_id=model_authority.connection_type_id,
            selected_model_id=model_id,
            model_authority_scope_digest=model_authority_scope.digest,
            runtime_requirement_digest=runtime_requirement.digest,
            execution_profile=execution_profile,
        )
        authority_scope = AgentRunAuthorityScope.from_parts(
            agent_provider_id=agent_provider.provider_id,
            agent_provider_plugin_id=agent_provider.provider_plugin_id,
            model_authority_scope=model_authority_scope,
            binding=binding,
            execution_profile=execution_profile,
        )
    except (AgentRunContractValidationError, ModelInferenceAuthorityValidationError) as exc:
        raise AgentRunBindingError(str(exc)) from exc

    return PreparedAgentRunBinding(
        initiator=initiator,
        agent_provider=agent_provider,
        agent_handler=agent_handler,
        runtime_requirement=runtime_requirement,
        model_provider=model_provider,
        model_handler=model_handler,
        model_authority=model_authority,
        model_authority_scope=model_authority_scope,
        binding=binding,
        authority_scope=authority_scope,
    )


def rederive_prepared_agent_run_binding(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    prepared: PreparedAgentRunBinding,
) -> PreparedAgentRunBinding:
    if not isinstance(prepared, PreparedAgentRunBinding):
        raise AgentRunBindingError("prepared must be a PreparedAgentRunBinding.")
    return _prepare_agent_run_binding(
        runtime_snapshot=runtime_snapshot,
        initiator=prepared.initiator,
        agent_provider_id=prepared.agent_provider_id,
        model_provider_id=prepared.model_provider_id,
        model_id=prepared.selected_model_id,
        execution_profile=prepared.execution_profile,
    )


def prepared_agent_run_binding_matches(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    prepared: PreparedAgentRunBinding,
) -> bool:
    try:
        current = rederive_prepared_agent_run_binding(
            runtime_snapshot=runtime_snapshot,
            prepared=prepared,
        )
    except AgentRunBindingError:
        return False
    return current == prepared


def revalidate_prepared_agent_run_binding(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    prepared: PreparedAgentRunBinding,
) -> PreparedAgentRunBinding:
    current = rederive_prepared_agent_run_binding(
        runtime_snapshot=runtime_snapshot,
        prepared=prepared,
    )
    if current != prepared:
        raise AgentRunBindingError(REVALIDATION_DRIFT_REASON)
    return current


def _selected_provider(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    capability_name: str,
    provider_id: str,
    unavailable_reason: str,
    ambiguous_reason: str,
) -> ActiveCapabilityProviderDescriptor:
    matches = tuple(
        descriptor
        for descriptor in runtime_snapshot.active_capabilities.descriptors_for(capability_name)
        if descriptor.provider_id == provider_id
    )
    if not matches:
        raise AgentRunBindingError(unavailable_reason)
    if len(matches) != 1:
        raise AgentRunBindingError(ambiguous_reason)
    return matches[0]


def _exact_handler(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    provider: ActiveCapabilityProviderDescriptor,
    missing_reason: str,
    stale_reason: str,
    context_required: bool,
) -> ProviderHandlerReference:
    matches = tuple(
        handler
        for handler in runtime_snapshot.provider_handlers
        if getattr(handler, "provider_id", None) == provider.provider_id
    )
    if len(matches) != 1:
        raise AgentRunHandlerMissingError(missing_reason)
    handler = matches[0]
    if not isinstance(handler, ProviderHandlerReference):
        raise AgentRunBindingError(stale_reason)
    try:
        exact = ProviderHandlerReference(
            provider_id=provider.provider_id,
            provider_plugin_id=provider.provider_plugin_id,
            capability_name=provider.capability_name,
            handler=handler.handler,
            model_request_preparer=handler.model_request_preparer,
        )
    except (TypeError, ValueError) as exc:
        raise AgentRunBindingError(stale_reason) from exc
    if handler != exact:
        raise AgentRunBindingError(stale_reason)
    if context_required and not exact.accepts_context:
        raise AgentRunBindingError(AGENT_HANDLER_CONTEXT_REASON)
    return exact


def _exact_runtime_requirement(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    agent_provider: ActiveCapabilityProviderDescriptor,
    execution_profile: str,
) -> AgentRunModelRequirementDescriptor:
    matches = tuple(
        requirement
        for requirement in runtime_snapshot.agent_run_model_requirements
        if getattr(requirement, "provider_id", None) == agent_provider.provider_id
        and getattr(requirement, "execution_profile", None) == execution_profile
    )
    if len(matches) != 1:
        raise AgentRunBindingError(RUNTIME_REQUIREMENT_MISSING_REASON)
    requirement = matches[0]
    if not isinstance(requirement, AgentRunModelRequirementDescriptor):
        raise AgentRunBindingError(RUNTIME_REQUIREMENT_STALE_REASON)
    try:
        exact = AgentRunModelRequirementDescriptor(
            provider_id=agent_provider.provider_id,
            provider_plugin_id=agent_provider.provider_plugin_id,
            execution_profile=execution_profile,
        )
    except (TypeError, ValueError) as exc:
        raise AgentRunBindingError(RUNTIME_REQUIREMENT_STALE_REASON) from exc
    if (
        requirement != exact
        or requirement.payload != exact.payload
        or requirement.digest != exact.digest
    ):
        raise AgentRunBindingError(RUNTIME_REQUIREMENT_STALE_REASON)
    return exact


def _exact_model_authority(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    model_provider: ActiveCapabilityProviderDescriptor,
) -> ModelInferenceProviderAuthorityDescriptor:
    matches = tuple(
        authority
        for authority in runtime_snapshot.model_inference_authorities
        if getattr(authority, "provider_id", None) == model_provider.provider_id
    )
    if len(matches) != 1:
        raise AgentRunBindingError(MODEL_AUTHORITY_MISSING_REASON)
    authority = matches[0]
    if not isinstance(authority, ModelInferenceProviderAuthorityDescriptor):
        raise AgentRunBindingError(MODEL_AUTHORITY_STALE_REASON)
    try:
        exact = ModelInferenceProviderAuthorityDescriptor(
            provider_id=model_provider.provider_id,
            provider_plugin_id=model_provider.provider_plugin_id,
            provider_class=authority.provider_class,
            data_egress_class=authority.data_egress_class,
            connection_type_id=authority.connection_type_id,
        )
    except (TypeError, ValueError) as exc:
        raise AgentRunBindingError(MODEL_AUTHORITY_STALE_REASON) from exc
    if authority != exact:
        raise AgentRunBindingError(MODEL_AUTHORITY_STALE_REASON)
    return exact


def _exact_manifest_digest(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    plugin_id: str,
) -> str:
    matches = tuple(
        manifest
        for manifest in runtime_snapshot.activated_manifest_digests
        if getattr(manifest, "plugin_id", None) == plugin_id
    )
    if len(matches) != 1:
        raise AgentRunBindingError(MANIFEST_DIGEST_MISSING_REASON)
    manifest = matches[0]
    if not isinstance(manifest, ActivatedPluginManifestDigest) or manifest.plugin_id != plugin_id:
        raise AgentRunBindingError(MANIFEST_DIGEST_STALE_REASON)
    return manifest.manifest_digest


def _required_selection(field_name: str, value: str | None) -> str:
    if not isinstance(value, str):
        raise AgentRunBindingError(f"{field_name} must be selected explicitly.")
    if not value or value != value.strip():
        raise AgentRunBindingError(f"{field_name} must be a non-empty unpadded string.")
    return value

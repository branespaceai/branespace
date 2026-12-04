from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from branespace.surfaces.http.features.agents.agent_debugger.contracts import (
    AgentDebuggerEndpoint,
)
from branespace.surfaces.http.features.agents.agent_run_composition_presets.contracts import (
    AgentRunCompositionPresetEndpoint,
)
from branespace.surfaces.http.features.agents.agent_runs.function_tools.contracts import (
    FunctionToolInspectionEndpoint,
)
from branespace.surfaces.http.features.agents.agent_runs.model_profiles.contracts import (
    AgentRunCommand,
    AgentRunModelAuthorityEndpoint,
    MemoryAwareAgentRunCommand,
)
from branespace.surfaces.http.features.agents.agent_runs.sequential.contracts import (
    SequentialAgentRunsHttpEndpoint,
)
from branespace.surfaces.http.features.agents.agent_sessions.contracts import (
    AgentSessionEndpoint,
    PendingInputEndpoint,
)
from branespace.surfaces.http.features.agents.agent_sessions.function_tool_contracts import (
    FunctionToolWebEndpoint,
)
from branespace.surfaces.http.features.agents.agent_sessions.routing_contracts import (
    RoutingSubmissionEndpoint,
)
from branespace.surfaces.http.features.agents.response_construction_selection.contracts import (
    ResponseConstructionSelectionEndpoint,
)
from branespace.surfaces.http.features.agents.routing_profiles.contracts import (
    RoutingProfilesEndpoint,
)
from branespace.surfaces.http.features.agents.scheduling.contracts import SchedulerEndpoint
from branespace.surfaces.http.features.agents.sequential_presets.contracts import (
    SequentialAgentRunCompositionPresetEndpoint,
)
from branespace.surfaces.http.features.agents.sequential_presets.function_tool_contracts import (
    FunctionToolPresetEndpoint,
)
from branespace.surfaces.http.features.artifacts.contracts import ArtifactImportEndpoint
from branespace.surfaces.http.features.computer_executions.contracts import (
    ComputerExecutionEndpoint,
)
from branespace.surfaces.http.features.extensions.domain_record_authorities.contracts import (
    DomainRecordAuthorityEndpoint,
)
from branespace.surfaces.http.features.extensions.domain_records.contracts import (
    DomainRecordEndpoint,
)
from branespace.surfaces.http.features.extensions.plugin_management.contracts import (
    ActivatedPluginContractReader,
    PluginContractCatalogReader,
    PluginLifecycleCommand,
    PluginListReader,
    PluginPreflightReader,
    PluginPreparationStatusReader,
    PluginSettingsEndpoint,
    PluginSettingsSchemaCatalogReader,
)
from branespace.surfaces.http.features.extensions.plugin_management.skills_contracts import (
    SkillManagementEndpoint,
)
from branespace.surfaces.http.features.extensions.plugin_registry_sources.contracts import (
    PluginRegistrySourceEndpoint,
)
from branespace.surfaces.http.features.extensions.plugin_runtime.contracts import (
    PluginRuntimeInspectionReader,
)
from branespace.surfaces.http.features.extensions.plugin_views.contracts import PluginViewEndpoint
from branespace.surfaces.http.features.extensions.update_setup.contracts import UpdateSetupEndpoint
from branespace.surfaces.http.features.feedback.contracts import FeedbackEndpoint
from branespace.surfaces.http.features.governance.agent_run_policy.contracts import (
    AgentRunPolicyEndpoint,
)
from branespace.surfaces.http.features.governance.capabilities.contracts import (
    CapabilityCatalogReader,
    CapabilityInvocationCommand,
    CapabilityInvocationPreflightReader,
    CapabilityInvocationTraceReader,
)
from branespace.surfaces.http.features.governance.channel_setup.contracts import (
    ChannelSetupEndpoint,
)
from branespace.surfaces.http.features.governance.computer_delegation_policy.contracts import (
    ComputerDelegationPolicyEndpoint,
)
from branespace.surfaces.http.features.governance.connections.contracts import (
    ConnectionCommand,
    ConnectionReader,
)
from branespace.surfaces.http.features.governance.connections.oauth_contracts import (
    OAuthCallbackEndpoint,
)
from branespace.surfaces.http.features.governance.connections.remote_tool_contracts import (
    RemoteToolEndpoint,
)
from branespace.surfaces.http.features.governance.local_access.contracts import (
    BrowserBindingEndpoint,
    LocalHttpCommandAuthorityVerifier,
    LocalIdentityReader,
    RuntimeRestartCommand,
    ShellAuthorityHandoffCommand,
    ShellSessionReattachmentCommand,
    WebShellPresenterBootstrapCommand,
)
from branespace.surfaces.http.features.governance.managed_contexts.contracts import (
    ManagedContextEndpoint,
)
from branespace.surfaces.http.features.governance.managed_conversations.contracts import (
    LocalManagedConversationEndpoint,
)
from branespace.surfaces.http.features.governance.managed_queue.contracts import (
    LocalManagedQueueEndpoint,
)
from branespace.surfaces.http.features.governance.permissions.contracts import (
    PermissionDecisionReader,
    PermissionGrantAuditReader,
    PermissionGrantReader,
    PermissionPromptabilityReader,
    PermissionRecoveryCommand,
)
from branespace.surfaces.http.features.governance.secrets.contracts import SecretCommand
from branespace.surfaces.http.features.memory.contracts import MemoryRevectorizationEndpoint
from branespace.surfaces.http.features.memory.manager_contracts import MemoryManagerEndpoint
from branespace.surfaces.http.features.model_embedding_target_presets.contracts import (
    ModelEmbeddingTargetPresetEndpoint,
)
from branespace.surfaces.http.features.models.contracts import (
    ModelProviderAccountCatalogReader,
    ModelProviderOptionsReader,
    ModelTokenUsageReader,
)
from branespace.surfaces.http.features.notifications.contracts import NotificationCenterEndpoint
from branespace.surfaces.http.features.onboarding.contracts import (
    OnboardingCommand,
    OnboardingReader,
)
from branespace.surfaces.http.features.operational.contracts import OperationalEndpoint
from branespace.surfaces.http.features.relevance.relevance_federation.contracts import (
    RelevanceFederationEndpoint,
)
from branespace.surfaces.http.features.relevance.spatial_semantic_neighborhoods.contracts import (
    SpatialSemanticNeighborhoodEndpoint,
)
from branespace.surfaces.http.features.relevance.spatial_semantic_record_neighborhoods.contracts import (
    SpatialSemanticRecordNeighborhoodEndpoint,
)
from branespace.surfaces.http.features.substrate_inspection.contracts import (
    BraneRegistryReader,
    CoreStorageReader,
    EventLedgerReader,
    ObjectStoreReader,
    RelationRegistryReader,
    RuntimeJobReader,
    RuntimeMoveReader,
    RuntimeRunReader,
    SettingRegistryReader,
    StatusReader,
)


class LifespanStartupService(Protocol):
    async def start(self) -> object: ...

    async def stop(self) -> object: ...


class HttpRequestDrainSignal(Protocol):
    def is_set(self) -> bool: ...

    async def wait(self) -> bool: ...


@dataclass(frozen=True)
class HttpServices:
    status_service: StatusReader
    lifespan_startup_service: LifespanStartupService | None = None
    request_drain_signal: HttpRequestDrainSignal | None = None
    request_runtime_rollover: Callable[[], bool] | None = None
    request_record_preparation: Callable[[], bool] | None = None
    runtime_restart_command: RuntimeRestartCommand | None = None
    local_http_command_authority_verifier: LocalHttpCommandAuthorityVerifier | None = None
    local_identity_reader: LocalIdentityReader | None = None
    core_storage_reader: CoreStorageReader | None = None
    managed_context_endpoint: ManagedContextEndpoint | None = None
    managed_conversation_endpoint: LocalManagedConversationEndpoint | None = None
    managed_queue_endpoint: LocalManagedQueueEndpoint | None = None
    activated_plugin_contract_reader: ActivatedPluginContractReader | None = None
    agent_run_command: AgentRunCommand | None = None
    agent_run_policy_endpoint: AgentRunPolicyEndpoint | None = None
    computer_delegation_policy_endpoint: ComputerDelegationPolicyEndpoint | None = None
    response_construction_selection_endpoint: ResponseConstructionSelectionEndpoint | None = None
    agent_run_model_authority_endpoint: AgentRunModelAuthorityEndpoint | None = None
    agent_run_composition_preset_endpoint: AgentRunCompositionPresetEndpoint | None = None
    agent_session_endpoint: AgentSessionEndpoint | None = None
    pending_input_endpoint: PendingInputEndpoint | None = None
    scheduler_endpoint: SchedulerEndpoint | None = None
    agent_debugger_endpoint: AgentDebuggerEndpoint | None = None
    function_tool_web_endpoint: FunctionToolWebEndpoint | None = None
    routing_submission_endpoint: RoutingSubmissionEndpoint | None = None
    update_setup_endpoint: UpdateSetupEndpoint | None = None
    routing_profiles_endpoint: RoutingProfilesEndpoint | None = None
    function_tool_inspection_endpoint: FunctionToolInspectionEndpoint | None = None
    artifact_import_endpoint: ArtifactImportEndpoint | None = None
    brane_registry_reader: BraneRegistryReader | None = None
    capability_catalog_reader: CapabilityCatalogReader | None = None
    capability_invocation_command: CapabilityInvocationCommand | None = None
    capability_invocation_preflight_reader: CapabilityInvocationPreflightReader | None = None
    local_http_capability_invocation_preflight_reader: (
        CapabilityInvocationPreflightReader | None
    ) = None
    capability_invocation_trace_reader: CapabilityInvocationTraceReader | None = None
    connection_command: ConnectionCommand | None = None
    connection_reader: ConnectionReader | None = None
    computer_execution_endpoint: ComputerExecutionEndpoint | None = None
    channel_setup_endpoint: ChannelSetupEndpoint | None = None
    domain_record_authority_endpoint: DomainRecordAuthorityEndpoint | None = None
    domain_record_endpoint: DomainRecordEndpoint | None = None
    event_ledger_reader: EventLedgerReader | None = None
    memory_aware_agent_run_command: MemoryAwareAgentRunCommand | None = None
    memory_manager_endpoint: MemoryManagerEndpoint | None = None
    memory_revectorization_endpoint: MemoryRevectorizationEndpoint | None = None
    model_embedding_target_preset_endpoint: ModelEmbeddingTargetPresetEndpoint | None = None
    model_provider_options_reader: ModelProviderOptionsReader | None = None
    model_token_usage_reader: ModelTokenUsageReader | None = None
    model_provider_account_catalog_reader: ModelProviderAccountCatalogReader | None = None
    object_store_reader: ObjectStoreReader | None = None
    onboarding_reader: OnboardingReader | None = None
    onboarding_command: OnboardingCommand | None = None
    operational_endpoint: OperationalEndpoint | None = None
    notification_center_endpoint: NotificationCenterEndpoint | None = None
    permission_decision_reader: PermissionDecisionReader | None = None
    permission_promptability_reader: PermissionPromptabilityReader | None = None
    permission_recovery_command: PermissionRecoveryCommand | None = None
    permission_grant_audit_reader: PermissionGrantAuditReader | None = None
    permission_grant_reader: PermissionGrantReader | None = None
    plugin_contract_catalog_reader: PluginContractCatalogReader | None = None
    plugin_lifecycle_command: PluginLifecycleCommand | None = None
    preparation_status_reader: PluginPreparationStatusReader | None = None
    skill_management_endpoint: SkillManagementEndpoint | None = None
    plugin_settings_service: PluginSettingsEndpoint | None = None
    plugin_settings_schema_catalog_reader: PluginSettingsSchemaCatalogReader | None = None
    plugin_list_reader: PluginListReader | None = None
    plugin_preflight_reader: PluginPreflightReader | None = None
    plugin_registry_source_endpoint: PluginRegistrySourceEndpoint | None = None
    plugin_runtime_inspection_reader: PluginRuntimeInspectionReader | None = None
    plugin_view_endpoint: PluginViewEndpoint | None = None
    relevance_federation_endpoint: RelevanceFederationEndpoint | None = None
    relation_registry_reader: RelationRegistryReader | None = None
    runtime_job_reader: RuntimeJobReader | None = None
    runtime_move_reader: RuntimeMoveReader | None = None
    runtime_run_reader: RuntimeRunReader | None = None
    secret_command: SecretCommand | None = None
    sequential_agent_run_composition_preset_endpoint: (
        SequentialAgentRunCompositionPresetEndpoint | None
    ) = None
    function_tool_preset_endpoint: FunctionToolPresetEndpoint | None = None
    remote_tool_endpoint: RemoteToolEndpoint | None = None
    oauth_callback_endpoint: OAuthCallbackEndpoint | None = None
    sequential_agent_runs_http_endpoint: SequentialAgentRunsHttpEndpoint | None = None
    setting_registry_reader: SettingRegistryReader | None = None
    spatial_semantic_neighborhood_endpoint: SpatialSemanticNeighborhoodEndpoint | None = None
    feedback_endpoint: FeedbackEndpoint | None = None
    spatial_semantic_record_neighborhood_endpoint: (
        SpatialSemanticRecordNeighborhoodEndpoint | None
    ) = None
    shell_authority_handoff_command: ShellAuthorityHandoffCommand | None = None
    shell_session_reattachment_command: ShellSessionReattachmentCommand | None = None
    web_shell_presenter_bootstrap_command: WebShellPresenterBootstrapCommand | None = None
    browser_binding_endpoint: BrowserBindingEndpoint | None = None
    installed_package_version: str | None = None

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from branespace.surfaces.http.features.agent_run_composition_presets.contracts import (
    AgentRunCompositionPresetEndpoint,
)
from branespace.surfaces.http.features.agent_runs.contracts import (
    AgentRunCommand,
    MemoryAwareAgentRunCommand,
)
from branespace.surfaces.http.features.agent_runs.sequential_contracts import (
    SequentialAgentRunsHttpEndpoint,
)
from branespace.surfaces.http.features.capabilities.contracts import (
    CapabilityCatalogReader,
    CapabilityInvocationCommand,
    CapabilityInvocationPreflightReader,
    CapabilityInvocationTraceReader,
)
from branespace.surfaces.http.features.computer_executions.contracts import (
    ComputerExecutionEndpoint,
)
from branespace.surfaces.http.features.connections.contracts import ConnectionCommand
from branespace.surfaces.http.features.local_access.contracts import (
    LocalHttpCommandAuthorityVerifier,
    ShellAuthorityHandoffCommand,
    WebShellPresenterBootstrapCommand,
)
from branespace.surfaces.http.features.memory.contracts import MemoryRevectorizationEndpoint
from branespace.surfaces.http.features.models.contracts import ModelProviderOptionsReader
from branespace.surfaces.http.features.onboarding.contracts import OnboardingReader
from branespace.surfaces.http.features.permissions.contracts import (
    PermissionDecisionReader,
    PermissionGrantAuditReader,
    PermissionGrantReader,
    PermissionPromptabilityReader,
    PermissionRecoveryCommand,
)
from branespace.surfaces.http.features.plugin_management.contracts import (
    ActivatedPluginContractReader,
    PluginContractCatalogReader,
    PluginLifecycleCommand,
    PluginListReader,
    PluginPreflightReader,
    PluginSettingsEndpoint,
    PluginSettingsSchemaCatalogReader,
)
from branespace.surfaces.http.features.plugin_runtime.contracts import PluginRuntimeInspectionReader
from branespace.surfaces.http.features.secrets.contracts import SecretCommand
from branespace.surfaces.http.features.substrate_inspection.contracts import (
    BraneRegistryReader,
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


@dataclass(frozen=True)
class HttpServices:
    status_service: StatusReader
    lifespan_startup_service: LifespanStartupService | None = None
    local_http_command_authority_verifier: LocalHttpCommandAuthorityVerifier | None = None
    activated_plugin_contract_reader: ActivatedPluginContractReader | None = None
    agent_run_command: AgentRunCommand | None = None
    agent_run_composition_preset_endpoint: AgentRunCompositionPresetEndpoint | None = None
    brane_registry_reader: BraneRegistryReader | None = None
    capability_catalog_reader: CapabilityCatalogReader | None = None
    capability_invocation_command: CapabilityInvocationCommand | None = None
    capability_invocation_preflight_reader: CapabilityInvocationPreflightReader | None = None
    local_http_capability_invocation_preflight_reader: (
        CapabilityInvocationPreflightReader | None
    ) = None
    capability_invocation_trace_reader: CapabilityInvocationTraceReader | None = None
    connection_command: ConnectionCommand | None = None
    computer_execution_endpoint: ComputerExecutionEndpoint | None = None
    event_ledger_reader: EventLedgerReader | None = None
    memory_aware_agent_run_command: MemoryAwareAgentRunCommand | None = None
    memory_revectorization_endpoint: MemoryRevectorizationEndpoint | None = None
    model_provider_options_reader: ModelProviderOptionsReader | None = None
    object_store_reader: ObjectStoreReader | None = None
    onboarding_reader: OnboardingReader | None = None
    permission_decision_reader: PermissionDecisionReader | None = None
    permission_promptability_reader: PermissionPromptabilityReader | None = None
    permission_recovery_command: PermissionRecoveryCommand | None = None
    permission_grant_audit_reader: PermissionGrantAuditReader | None = None
    permission_grant_reader: PermissionGrantReader | None = None
    plugin_contract_catalog_reader: PluginContractCatalogReader | None = None
    plugin_lifecycle_command: PluginLifecycleCommand | None = None
    plugin_settings_service: PluginSettingsEndpoint | None = None
    plugin_settings_schema_catalog_reader: PluginSettingsSchemaCatalogReader | None = None
    plugin_list_reader: PluginListReader | None = None
    plugin_preflight_reader: PluginPreflightReader | None = None
    plugin_runtime_inspection_reader: PluginRuntimeInspectionReader | None = None
    relation_registry_reader: RelationRegistryReader | None = None
    runtime_job_reader: RuntimeJobReader | None = None
    runtime_move_reader: RuntimeMoveReader | None = None
    runtime_run_reader: RuntimeRunReader | None = None
    secret_command: SecretCommand | None = None
    sequential_agent_runs_http_endpoint: SequentialAgentRunsHttpEndpoint | None = None
    setting_registry_reader: SettingRegistryReader | None = None
    shell_authority_handoff_command: ShellAuthorityHandoffCommand | None = None
    web_shell_presenter_bootstrap_command: WebShellPresenterBootstrapCommand | None = None

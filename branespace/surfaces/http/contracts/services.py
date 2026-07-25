from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from branespace.kernel.domain.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.status import KernelStatus
from branespace.surfaces.http.contracts.activated_plugin_contracts import (
    ActivatedPluginContractReader,
)
from branespace.surfaces.http.contracts.agent_runs import AgentRunCommand
from branespace.surfaces.http.contracts.branes import BraneRegistryReader
from branespace.surfaces.http.contracts.capabilities import CapabilityCatalogReader
from branespace.surfaces.http.contracts.capability_invocation_preflights import (
    CapabilityInvocationPreflightReader,
)
from branespace.surfaces.http.contracts.capability_invocation_traces import (
    CapabilityInvocationTraceReader,
)
from branespace.surfaces.http.contracts.capability_invocations import (
    CapabilityInvocationCommand,
)
from branespace.surfaces.http.contracts.computer_executions import (
    ComputerExecutionEndpoint,
)
from branespace.surfaces.http.contracts.connections import ConnectionCommand
from branespace.surfaces.http.contracts.events import EventLedgerReader
from branespace.surfaces.http.contracts.memory_aware_agent_runs import (
    MemoryAwareAgentRunCommand,
)
from branespace.surfaces.http.contracts.memory_revectorizations import (
    MemoryRevectorizationEndpoint,
)
from branespace.surfaces.http.contracts.model_provider_options import (
    ModelProviderOptionsReader,
)
from branespace.surfaces.http.contracts.objects import ObjectStoreReader
from branespace.surfaces.http.contracts.permissions import (
    PermissionDecisionReader,
    PermissionGrantAuditReader,
    PermissionGrantReader,
    PermissionPromptabilityReader,
    PermissionRecoveryCommand,
)
from branespace.surfaces.http.contracts.plugin_contracts import PluginContractCatalogReader
from branespace.surfaces.http.contracts.plugin_settings import PluginSettingsEndpoint
from branespace.surfaces.http.contracts.plugin_settings_schemas import (
    PluginSettingsSchemaCatalogReader,
)
from branespace.surfaces.http.contracts.plugins import (
    PluginListReader,
    PluginPreflightReader,
    PluginRuntimeInspectionReader,
)
from branespace.surfaces.http.contracts.relations import RelationRegistryReader
from branespace.surfaces.http.contracts.runtime import (
    RuntimeJobReader,
    RuntimeMoveReader,
    RuntimeRunReader,
)
from branespace.surfaces.http.contracts.secrets import SecretCommand
from branespace.surfaces.http.contracts.settings import SettingRegistryReader
from branespace.surfaces.http.contracts.shell_authority_handoff import (
    ShellAuthorityHandoffCommand,
)


class StatusReader(Protocol):
    def status(self) -> KernelStatus: ...


class LifespanStartupService(Protocol):
    async def start(self) -> object: ...

    async def stop(self) -> object: ...


class LocalHttpCommandAuthorityVerifier(Protocol):
    @property
    def authority_scope(self) -> str: ...

    def verify(
        self,
        *,
        authorization_header: str | None,
    ) -> LocalHttpCommandAuthorityDecision: ...

    def idempotency_key_collides_with_authority(
        self,
        *,
        idempotency_key: str,
    ) -> bool: ...


@dataclass(frozen=True)
class HttpServices:
    status_service: StatusReader
    lifespan_startup_service: LifespanStartupService | None = None
    local_http_command_authority_verifier: LocalHttpCommandAuthorityVerifier | None = None
    activated_plugin_contract_reader: ActivatedPluginContractReader | None = None
    agent_run_command: AgentRunCommand | None = None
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
    permission_decision_reader: PermissionDecisionReader | None = None
    permission_promptability_reader: PermissionPromptabilityReader | None = None
    permission_recovery_command: PermissionRecoveryCommand | None = None
    permission_grant_audit_reader: PermissionGrantAuditReader | None = None
    permission_grant_reader: PermissionGrantReader | None = None
    plugin_contract_catalog_reader: PluginContractCatalogReader | None = None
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
    setting_registry_reader: SettingRegistryReader | None = None
    shell_authority_handoff_command: ShellAuthorityHandoffCommand | None = None

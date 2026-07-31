from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractPackage,
    CapabilityContractReference,
    parse_capability_contract_packages,
    parse_capability_contract_references,
)
from branespace.kernel.domain.capabilities.contract_manifests import (
    capability_contract_digest,
    capability_contract_package_manifest_value,
    capability_contract_reference_manifest_value,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.memory.memory_active_generation_pins import (
    MemoryActiveGenerationPinDatabaseBinding,
    MemoryRevectorizationActiveGenerationPinDatabaseBinding,
    MemoryRevectorizationActiveGenerationPinReadPurpose,
    seal_memory_active_generation_pin_database_binding,
    seal_memory_revectorization_active_generation_pin_database_binding,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_REVECTORIZE_CAPABILITY_NAME,
    MemoryProviderDatabaseMigration,
)
from branespace.kernel.services.plugins.source_catalog import (
    SourcePluginDiscovery,
    SourcePluginRecord,
)


@dataclass(frozen=True, slots=True, repr=False)
class _CurrentMemoryProviderDatabaseEvidence:
    """Current provider, contract, artifact, activation, and migration identity."""

    provider_id: str
    provider_plugin_id: str
    capability_name: str
    contract_steward_plugin_id: str
    contract_id: str
    contract_digest: str
    plugin_version: str
    activated_manifest_digest: str
    runtime_artifact_revision: str
    activation_event_id: str
    migrations: tuple[MemoryProviderDatabaseMigration, ...]

    def __repr__(self) -> str:
        return "<current memory provider database evidence>"


def _seal_memory_active_generation_pin_database_binding_from_current_evidence(
    *,
    evidence: _CurrentMemoryProviderDatabaseEvidence,
    caller_plugin_id: str,
    caller_activated_manifest_digest: str,
    participant_ordinal: int,
    participant_required: bool,
    memory_scope_digest: str,
    recipient_digest: str,
    downstream_flow_digest: str,
    policy_digest: str,
    limits_digest: str,
    operation_nonce: str,
) -> MemoryActiveGenerationPinDatabaseBinding:
    """Seal one preflight-purpose binding from current provider DB evidence."""

    if type(evidence) is not _CurrentMemoryProviderDatabaseEvidence:
        raise ValueError
    return seal_memory_active_generation_pin_database_binding(
        caller_plugin_id=caller_plugin_id,
        caller_activated_manifest_digest=caller_activated_manifest_digest,
        provider_id=evidence.provider_id,
        provider_plugin_id=evidence.provider_plugin_id,
        capability_name=evidence.capability_name,
        contract_steward_plugin_id=evidence.contract_steward_plugin_id,
        contract_id=evidence.contract_id,
        contract_digest=evidence.contract_digest,
        plugin_version=evidence.plugin_version,
        provider_activated_manifest_digest=evidence.activated_manifest_digest,
        provider_runtime_artifact_revision=evidence.runtime_artifact_revision,
        activation_event_id=evidence.activation_event_id,
        participant_ordinal=participant_ordinal,
        participant_required=participant_required,
        memory_scope_digest=memory_scope_digest,
        recipient_digest=recipient_digest,
        downstream_flow_digest=downstream_flow_digest,
        policy_digest=policy_digest,
        limits_digest=limits_digest,
        operation_nonce=operation_nonce,
        migrations=evidence.migrations,
    )


def _seal_memory_revectorization_active_generation_pin_database_binding_from_current_evidence(
    *,
    evidence: _CurrentMemoryProviderDatabaseEvidence,
    memory_scope_digest: str,
    operation_nonce: str,
    read_purpose: MemoryRevectorizationActiveGenerationPinReadPurpose,
) -> MemoryRevectorizationActiveGenerationPinDatabaseBinding:
    """Seal one revectorization pin-read binding from current DB evidence."""

    if (
        type(evidence) is not _CurrentMemoryProviderDatabaseEvidence
        or evidence.capability_name != MEMORY_REVECTORIZE_CAPABILITY_NAME
    ):
        raise ValueError
    return seal_memory_revectorization_active_generation_pin_database_binding(
        provider_id=evidence.provider_id,
        provider_plugin_id=evidence.provider_plugin_id,
        capability_name=evidence.capability_name,
        contract_steward_plugin_id=evidence.contract_steward_plugin_id,
        contract_id=evidence.contract_id,
        contract_digest=evidence.contract_digest,
        plugin_version=evidence.plugin_version,
        provider_activated_manifest_digest=evidence.activated_manifest_digest,
        provider_runtime_artifact_revision=evidence.runtime_artifact_revision,
        activation_event_id=evidence.activation_event_id,
        memory_scope_digest=memory_scope_digest,
        operation_nonce=operation_nonce,
        read_purpose=read_purpose,
        migrations=evidence.migrations,
    )


def _require_current_memory_contract_package_and_reference(
    *,
    provider_manifest: Any,
    steward_manifest: Any,
    provider_capability_name: str,
    steward_plugin_id: str,
    contract_id: str,
    contract_digest: str,
) -> None:
    package_matches = tuple(
        package
        for package in steward_manifest.capabilities.contracts
        if package.contract_id == contract_id
        and package.capability_name == provider_capability_name
    )
    if len(package_matches) != 1:
        raise ValueError
    package = package_matches[0]
    if type(package) is not CapabilityContractPackage:
        raise ValueError
    reconstructed_packages = parse_capability_contract_packages(
        (capability_contract_package_manifest_value(package),)
    )
    if reconstructed_packages != (package,):
        raise ValueError
    current_contract_digest = capability_contract_digest(
        steward_plugin_id=steward_plugin_id,
        package=reconstructed_packages[0],
    )
    if current_contract_digest != contract_digest:
        raise ValueError

    provided_matches = tuple(
        provided
        for provided in provider_manifest.capabilities.provides
        if provided.name == provider_capability_name
    )
    if len(provided_matches) != 1 or provided_matches[0].risk_class is not RiskClass.HIGH:
        raise ValueError
    reference_matches = tuple(
        reference
        for reference in provided_matches[0].contract_references
        if reference.steward_plugin_id == steward_plugin_id and reference.contract_id == contract_id
    )
    if len(reference_matches) != 1:
        raise ValueError
    reference = reference_matches[0]
    if type(reference) is not CapabilityContractReference:
        raise ValueError
    reconstructed_references = parse_capability_contract_references(
        (capability_contract_reference_manifest_value(reference),),
        field_name="Memory provider contract reference",
    )
    if (
        reconstructed_references != (reference,)
        or reference.contract_digest != current_contract_digest
    ):
        raise ValueError


def _current_source_contract_steward_manifest(
    *,
    discovery: SourcePluginDiscovery,
    steward_plugin_id: str,
) -> PluginManifest:
    """Resolve one exact inert contract steward without inventing lifecycle authority."""

    if type(discovery) is not SourcePluginDiscovery:
        raise ValueError
    matches = tuple(
        record
        for record in discovery.records
        if getattr(getattr(record, "manifest", None), "id", None) == steward_plugin_id
    )
    if len(matches) != 1 or type(matches[0]) is not SourcePluginRecord:
        raise ValueError
    manifest = matches[0].manifest
    if type(manifest) is not PluginManifest or manifest.id != steward_plugin_id:
        raise ValueError
    return manifest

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
from branespace.kernel.services.extensions.plugins.source_catalog import (
    SourcePluginDiscovery,
    SourcePluginRecord,
)


@dataclass(frozen=True, slots=True, repr=False)
class _CurrentMemoryProviderDatabaseEvidence:
    """Current provider, contract, artifact and activation identity."""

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


_PROFILE_DATABASE_RELEASE_GUARD = object()


class _MemoryProfileDatabaseRelease:
    """Preparation-private release facts; never a database or authority verdict."""

    __slots__ = (
        "currentness",
        "publication",
        "_identity_values",
    )

    def __init__(self, currentness, publication, evidence, *, _guard):
        if _guard is not _PROFILE_DATABASE_RELEASE_GUARD:
            raise TypeError("Memory database release is host-issued.")
        object.__setattr__(self, "currentness", currentness)
        object.__setattr__(self, "publication", publication)
        object.__setattr__(
            self,
            "_identity_values",
            (
                evidence.provider_id,
                evidence.provider_plugin_id,
                evidence.capability_name,
                evidence.contract_steward_plugin_id,
                evidence.contract_id,
                evidence.contract_digest,
                evidence.plugin_version,
                evidence.activated_manifest_digest,
                evidence.runtime_artifact_revision,
                evidence.activation_event_id,
            ),
        )

    @property
    def evidence(self):
        return _CurrentMemoryProviderDatabaseEvidence(*self._identity_values, migrations=())

    def __setattr__(self, _name, _value):
        raise TypeError("Memory database release is immutable.")

    def __copy__(self):
        raise TypeError("Memory database release cannot be copied.")

    def __deepcopy__(self, _memo):
        raise TypeError("Memory database release cannot be copied.")

    def __reduce_ex__(self, _protocol):
        raise TypeError("Memory database release cannot be serialized.")

    def __repr__(self):
        return "<prepared Memory database release>"


def _retain_memory_profile_database_release(
    *, currentness: Any, evidence: _CurrentMemoryProviderDatabaseEvidence
) -> _MemoryProfileDatabaseRelease | None:
    # The caller has just validated this exact route and its full DB evidence.
    # Legacy preparations never acquire reuse eligibility later.
    if currentness._published is None:
        return None
    if type(evidence) is not _CurrentMemoryProviderDatabaseEvidence:
        raise ValueError
    records = tuple(
        record
        for record in currentness._published[1].records
        if record.manifest.id == evidence.provider_plugin_id
    )
    if len(records) != 1 or type(records[0]) is not SourcePluginRecord:
        raise ValueError
    record = records[0]
    if (
        type(record.manifest) is not PluginManifest
        or record.manifest.migrations
        or evidence.migrations
    ):
        raise ValueError
    return _MemoryProfileDatabaseRelease(
        currentness,
        currentness._published,
        evidence,
        _guard=_PROFILE_DATABASE_RELEASE_GUARD,
    )


def _current_memory_profile_database_release_evidence(
    *, release: _MemoryProfileDatabaseRelease, currentness: Any, identity: Any
) -> _CurrentMemoryProviderDatabaseEvidence:
    # Exact host/route/handler and sticky publication checks must precede this
    # call at every boundary. No mutable source DTO is retained or returned.
    if (
        type(release) is not _MemoryProfileDatabaseRelease
        or release.currentness is not currentness
        or release.publication is not currentness._published
    ):
        raise ValueError
    evidence = release.evidence
    if (
        evidence.provider_id,
        evidence.provider_plugin_id,
        evidence.capability_name,
        evidence.contract_steward_plugin_id,
        evidence.contract_id,
        evidence.contract_digest,
        evidence.activated_manifest_digest,
        evidence.runtime_artifact_revision,
    ) != (
        identity.provider_id,
        identity.provider_owner_plugin_id,
        identity.capability_name,
        identity.contract_steward_plugin_id,
        identity.contract_id,
        identity.contract_digest,
        identity.activated_manifest_digest,
        identity.runtime_artifact_revision,
    ):
        raise ValueError
    # Schema custody belongs to the selected storage adapter. This exact
    # publication retained only a provider with no feature-owned migrations.
    return evidence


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


def _memory_database_configuration_facts(
    *, app_home, plugin_source_roots, mounted_runtime, runtime, provider,
    storage_session, observation,
):
    """Acquire exact configuration, or consume this immediate host observation."""
    from branespace.app.runtime.plugins.sources import discover_source_plugins
    from branespace.app.services.extensions.management.lifecycle.queries import (
        configuration_facts_for_session,
    )
    from branespace.app.services.governance.permissions.storage import permission_read_session

    if observation is not None:
        from branespace.app.services.memory.operation_coordination.plans.participant_facts import (
            _MemoryParticipantObservation,
        )

        if storage_session is not None or type(observation) is not _MemoryParticipantObservation:
            raise ValueError
        return observation.database_configuration(
            home=app_home, roots=plugin_source_roots, mounted_runtime=mounted_runtime,
            runtime=runtime, provider=provider,
        )
    publication = runtime._publication_metadata
    storage_provider = None if publication is None else publication.storage_provider
    if storage_session is None:
        if (publication is None or publication.home != app_home
                or publication.history is None or storage_provider is None):
            raise ValueError
        # Release the selected read before inert source discovery.
        with permission_read_session(
            app_home, storage_provider, expected_history=publication.history,
        ) as selected_session:
            records, statuses = configuration_facts_for_session(
                selected_session, plugin_ids=(provider.provider_plugin_id,),
            )
        if (mounted_runtime.loading_result is not runtime
                or runtime._publication_metadata is not publication):
            raise ValueError
    else:
        if (publication is None or publication.history is None
                or storage_session.admitted_history != publication.history):
            raise ValueError
        storage_session.require_coherent_read()
        records, statuses = configuration_facts_for_session(
            storage_session, plugin_ids=(provider.provider_plugin_id,),
        )
    return records, statuses, discover_source_plugins(plugin_source_roots)

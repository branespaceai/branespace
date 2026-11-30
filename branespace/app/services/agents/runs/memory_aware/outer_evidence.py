from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from branespace.app.runtime.plugins.artifacts import verify_plugin_runtime_artifact_stage
from branespace.app.runtime.plugins.declared_contract_catalog import declared_contract_catalog
from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.agents.runs.memory_aware.outer_evidence_values import (
    _AgentRunMemoryAwareAgentRoleEvidence,
    _AgentRunMemoryAwareModelRoleEvidence,
    _AgentRunMemoryAwareOuterEvidence,
    _AgentRunMemoryAwareSourceEvidence,
    _canonical_source_roots,
    _required_identifier,
    _snapshot_activation,
    _snapshot_load_result,
    _snapshot_memory_aware_requirement,
    _snapshot_model_authority,
    _snapshot_provider,
    _snapshot_sidecar,
    _unavailable,
)
from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    ModelInferenceProviderAuthorityDescriptor,
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    ProviderContractSidecarResult,
    ProviderHandlerReference,
    runtime_admission_unavailable_reason,
)
from branespace.app.services.extensions.runtime.loading.provider_registration_views import (
    rematerialize_provider_handler_reference,
)
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _PublishedRuntimeParticipant,
    _retain_published_runtime_participant,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.memory_aware.memory_aware_requirements import (
    AgentRunMemoryAwareRuntimeRequirementDescriptor,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_CAPABILITY_NAME,
)
from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractReference,
    RequiredCapabilityContractRequirement,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractReferenceDirection,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.model_context.contracts import (
    CONTEXT_COMPACT_CAPABILITY,
    CONTEXT_COMPACT_CONTRACT,
    CONTEXT_COMPACT_DIGEST,
    CONTEXT_COMPACT_STEWARD,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_CONTRACT_DIGEST,
    MODEL_INFER_CONTRACT_ID,
    MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_DELEGATED,
    PROVIDER_CLASS_COMPOSITE_MODEL,
    ModelInferenceAuthorityScope,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
    DeclaredCapabilityContractPackage,
    DeclaredCapabilityContractReference,
)
from branespace.kernel.services.extensions.plugins.source_catalog import (
    SourceManifestConflict,
    SourceManifestError,
    SourcePluginDiscovery,
    SourcePluginRecord,
)

__all__: tuple[str, ...] = ()

_COMPACTION_REQUIREMENT = RequiredCapabilityContractRequirement(
    CONTEXT_COMPACT_CAPABILITY,
    (
        CapabilityContractReference(
            CONTEXT_COMPACT_STEWARD, CONTEXT_COMPACT_CONTRACT, CONTEXT_COMPACT_DIGEST
        ),
    ),
)


@dataclass(frozen=True, slots=True, repr=False)
class _PreparedMemoryOuterSource:
    publication: _PublishedRuntimeParticipant
    source: _AgentRunMemoryAwareSourceEvidence
    selected_runtime_plugin_ids: tuple[str, ...]
    source_plugin_ids: tuple[str, ...]


def _prepared_outer_source(
    *,
    app_home: Path,
    source_roots: tuple[Path, ...],
    runtime: PluginRuntimeLoadingResult,
    selected_runtime_plugin_ids: tuple[str, ...],
    source_plugin_ids: tuple[str, ...],
    prepared: _PreparedMemoryOuterSource | None,
    mounted_runtime: MountedPluginRuntime | None = None,
    runtime_observation=None,
    host_observations=None,
) -> tuple[_AgentRunMemoryAwareSourceEvidence, _PreparedMemoryOuterSource | None]:
    """Retain only one outer owner's loaded declarations, never its authority."""
    if prepared is not None:
        if (
            type(prepared) is not _PreparedMemoryOuterSource
            or type(prepared.publication) is not _PublishedRuntimeParticipant
            or type(prepared.source) is not _AgentRunMemoryAwareSourceEvidence
            or prepared.source.app_home != app_home
            or prepared.source.source_roots != source_roots
            or prepared.selected_runtime_plugin_ids != selected_runtime_plugin_ids
            or prepared.source_plugin_ids != source_plugin_ids
        ):
            raise _unavailable()
        if runtime_observation is None and host_observations is not None:
            with host_observations.host_runtime((prepared.publication,)) as observed:
                observed.require_current(
                    prepared.publication,
                    runtime_snapshot=runtime,
                    home=app_home,
                    plugin_source_roots=source_roots,
                )
        elif runtime_observation is None:
            prepared.publication._require_current(
                runtime_snapshot=runtime, home=app_home, plugin_source_roots=source_roots
            )
        else:
            runtime_observation.require_current(
                prepared.publication,
                runtime_snapshot=runtime,
                home=app_home,
                plugin_source_roots=source_roots,
            )
        return prepared.source, prepared
    publication = _retain_published_runtime_participant(
        mounted_runtime=mounted_runtime,
        home=app_home,
        plugin_source_roots=source_roots,
        runtime_snapshot=runtime,
        selected_plugin_ids=selected_runtime_plugin_ids,
    )
    source = _source_evidence(
        app_home=app_home,
        source_roots=source_roots,
        selected_plugin_ids=source_plugin_ids,
        _source_discovery=(
            None
            if publication is None
            else publication._source_discovery(plugin_ids=source_plugin_ids)
        ),
    )
    if publication is not None:
        selectors = dict(runtime_snapshot=runtime, home=app_home, plugin_source_roots=source_roots)
        if runtime_observation is not None:
            runtime_observation.require_current(publication, **selectors)
        elif host_observations is not None:
            with host_observations.host_runtime((publication,)) as observed:
                observed.require_current(publication, **selectors)
        else:
            publication._require_current(**selectors)
        prepared = _PreparedMemoryOuterSource(
            publication, source, selected_runtime_plugin_ids, source_plugin_ids
        )
    return source, prepared


def _resolve_outer_evidence(
    *,
    app_home: Path,
    source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
) -> _AgentRunMemoryAwareOuterEvidence:
    if type(mounted_runtime) is not MountedPluginRuntime:
        raise _unavailable()
    loading_result = mounted_runtime.loading_result_for_host(
        app_home=app_home,
        source_roots=source_roots,
    )
    if (
        type(loading_result) is not PluginRuntimeLoadingResult
        or loading_result is not mounted_runtime.loading_result
    ):
        raise _unavailable()
    if runtime_admission_unavailable_reason(loading_result, caller_plugin_id=None) is not None:
        raise _unavailable()
    registry = loading_result.active_capabilities
    if type(registry) is not ActiveCapabilityRegistry or not registry.sealed:
        raise _unavailable()

    agent_provider = _exact_provider(
        runtime=loading_result,
        capability_name=AGENT_RUN_CAPABILITY_NAME,
        provider_id=agent_provider_id,
    )
    model_provider = _exact_provider(
        runtime=loading_result,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        provider_id=model_provider_id,
    )
    if agent_provider.provider_plugin_id == model_provider.provider_plugin_id:
        raise _unavailable()

    source = _source_evidence(
        app_home=app_home,
        source_roots=source_roots,
        selected_plugin_ids=(
            MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
            agent_provider.provider_plugin_id,
            model_provider.provider_plugin_id,
        ),
    )
    _require_exact_model_contract_package(source.catalog)

    agent = _resolve_agent_role(
        runtime=loading_result,
        source=source,
        provider_id=agent_provider_id,
    )
    model = _resolve_model_role(
        runtime=loading_result,
        source=source,
        provider_id=model_provider_id,
        model_id=model_id,
    )
    return _AgentRunMemoryAwareOuterEvidence(
        app_home=app_home,
        source_roots=source_roots,
        mounted_runtime=mounted_runtime,
        loading_result=loading_result,
        agent=agent,
        model=model,
    )


def _resolve_agent_role(
    *,
    runtime: PluginRuntimeLoadingResult,
    source: _AgentRunMemoryAwareSourceEvidence,
    provider_id: str,
) -> _AgentRunMemoryAwareAgentRoleEvidence:
    provider = _exact_provider(
        runtime=runtime,
        capability_name=AGENT_RUN_CAPABILITY_NAME,
        provider_id=provider_id,
    )
    plugin_id = provider.provider_plugin_id
    if runtime_admission_unavailable_reason(runtime, caller_plugin_id=plugin_id) is not None:
        raise _unavailable()
    activation = _exact_activation(runtime, plugin_id=plugin_id, require_artifact=True)
    record = _require_source_activation(source=source, activation=activation)
    capabilities = record.manifest.capabilities
    registered = runtime.active_capabilities.required_by_plugin(plugin_id)
    # One plugin can also serve a Profile with separately authorized compaction.
    # This Memory-aware role still binds only the terminal model and Memory lanes.
    if registered != tuple(sorted(capabilities.requires)) or registered not in (
        (MODEL_INFER_CAPABILITY_NAME,),
        (CONTEXT_COMPACT_CAPABILITY, MODEL_INFER_CAPABILITY_NAME),
    ):
        raise _unavailable()
    if (
        CONTEXT_COMPACT_CAPABILITY in registered
        and _COMPACTION_REQUIREMENT not in capabilities.contract_requirements
    ):
        raise _unavailable()
    _require_exact_model_contract_reference(
        catalog=source.catalog,
        declaring_plugin_id=plugin_id,
        direction=CapabilityContractReferenceDirection.REQUIRES,
    )

    handler = _exact_handler(runtime=runtime, provider=provider)
    if not handler.accepts_context:
        raise _unavailable()
    requirement = _exact_memory_aware_requirement(runtime=runtime, provider=provider)
    if any(
        getattr(candidate, "provider_id", None) == provider.provider_id
        for candidate in runtime.agent_run_model_requirements
    ):
        raise _unavailable()
    load_result = _exact_loaded_result(runtime=runtime, provider=provider)
    return _AgentRunMemoryAwareAgentRoleEvidence(
        provider=provider,
        provider_snapshot=_snapshot_provider(provider),
        handler=handler,
        handler_callable=handler.handler,
        activation=activation,
        activation_snapshot=_snapshot_activation(activation),
        load_result=load_result,
        load_result_snapshot=_snapshot_load_result(load_result),
        runtime_requirement=requirement,
        runtime_requirement_snapshot=_snapshot_memory_aware_requirement(requirement),
    )


def _resolve_model_role(
    *,
    runtime: PluginRuntimeLoadingResult,
    source: _AgentRunMemoryAwareSourceEvidence,
    provider_id: str,
    model_id: str,
    model_contract_id: str = MODEL_INFER_CONTRACT_ID,
    model_contract_digest: str = MODEL_INFER_CONTRACT_DIGEST,
    _source_preparation: _PreparedMemoryOuterSource | None = None,
) -> _AgentRunMemoryAwareModelRoleEvidence:
    provider = _exact_provider(
        runtime=runtime,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        provider_id=provider_id,
    )
    plugin_id = provider.provider_plugin_id
    if runtime_admission_unavailable_reason(runtime, caller_plugin_id=plugin_id) is not None:
        raise _unavailable()
    handler = _exact_handler(runtime=runtime, provider=provider)
    activation = _exact_activation(runtime, plugin_id=plugin_id, require_artifact=True)
    _require_source_activation(source=source, activation=activation, prepared=_source_preparation)
    sidecar = _exact_model_contract_sidecar(
        runtime=runtime,
        provider=provider,
        activation=activation,
        contract_id=model_contract_id,
        contract_digest=model_contract_digest,
    )
    _require_exact_model_contract_reference(
        catalog=source.catalog,
        declaring_plugin_id=plugin_id,
        direction=CapabilityContractReferenceDirection.PROVIDES,
        contract_id=model_contract_id,
        contract_digest=model_contract_digest,
    )
    load_result = _exact_loaded_result(runtime=runtime, provider=provider, sidecar=sidecar)
    authority = _exact_model_authority(runtime=runtime, provider=provider)
    if authority.connection_type_id is not None:
        _required_identifier("model connection_type_id", authority.connection_type_id)
    if (
        authority.provider_class == PROVIDER_CLASS_COMPOSITE_MODEL
        or authority.data_egress_class == DATA_EGRESS_CLASS_DELEGATED
        or any(
            getattr(requirement, "provider_id", None) == provider.provider_id
            for requirement in runtime.model_inference_downstream_requirements
        )
    ):
        raise _unavailable()
    ModelInferenceAuthorityScope.from_parts(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        provider_class=authority.provider_class,
        model_id=model_id,
        data_egress_class=authority.data_egress_class,
        connection_type_id=authority.connection_type_id,
    )
    return _AgentRunMemoryAwareModelRoleEvidence(
        provider=provider,
        provider_snapshot=_snapshot_provider(provider),
        handler=handler,
        handler_callable=handler.handler,
        activation=activation,
        activation_snapshot=_snapshot_activation(activation),
        load_result=load_result,
        load_result_snapshot=_snapshot_load_result(load_result),
        authority=authority,
        authority_snapshot=_snapshot_model_authority(authority),
        contract_sidecar=sidecar,
        contract_sidecar_snapshot=_snapshot_sidecar(sidecar),
        model_id=model_id,
    )


def _require_current_outer_evidence(evidence: _AgentRunMemoryAwareOuterEvidence) -> None:
    current = _resolve_outer_evidence(
        app_home=evidence.app_home,
        source_roots=evidence.source_roots,
        mounted_runtime=evidence.mounted_runtime,
        agent_provider_id=evidence.agent.provider_snapshot.provider_id,
        model_provider_id=evidence.model.provider_snapshot.provider_id,
        model_id=evidence.model.model_id,
    )
    _require_same_outer_evidence(current=current, expected=evidence)


def _require_exact_outer_mounted_runtime(
    *,
    evidence: _AgentRunMemoryAwareOuterEvidence,
    mounted_runtime: MountedPluginRuntime,
    app_home: Path,
    source_roots: tuple[Path, ...],
) -> None:
    if type(source_roots) is not tuple:
        raise _unavailable()
    canonical_home = resolve_home(app_home)
    canonical_source_roots = _canonical_source_roots(source_roots)
    if (
        type(mounted_runtime) is not MountedPluginRuntime
        or mounted_runtime is not evidence.mounted_runtime
        or canonical_home != evidence.app_home
        or canonical_source_roots != evidence.source_roots
    ):
        raise _unavailable()
    loading_result = mounted_runtime.loading_result_for_host(
        app_home=canonical_home,
        source_roots=canonical_source_roots,
    )
    if (
        loading_result is not evidence.loading_result
        or mounted_runtime.loading_result is not evidence.loading_result
    ):
        raise _unavailable()


def _require_same_outer_evidence(
    *,
    current: _AgentRunMemoryAwareOuterEvidence,
    expected: _AgentRunMemoryAwareOuterEvidence,
) -> None:
    if (
        current.mounted_runtime is not expected.mounted_runtime
        or current.loading_result is not expected.loading_result
        or current.app_home != expected.app_home
        or current.source_roots != expected.source_roots
    ):
        raise _unavailable()
    _require_same_agent_role(current=current.agent, expected=expected.agent)
    _require_same_model_role(current=current.model, expected=expected.model)


def _require_same_agent_role(
    *,
    current: _AgentRunMemoryAwareAgentRoleEvidence,
    expected: _AgentRunMemoryAwareAgentRoleEvidence,
) -> None:
    if (
        current.provider is not expected.provider
        or current.provider_snapshot != expected.provider_snapshot
        or current.handler is not expected.handler
        or current.handler_callable is not expected.handler_callable
        or current.activation is not expected.activation
        or current.activation_snapshot != expected.activation_snapshot
        or current.load_result is not expected.load_result
        or current.load_result_snapshot != expected.load_result_snapshot
        or current.runtime_requirement is not expected.runtime_requirement
        or current.runtime_requirement_snapshot != expected.runtime_requirement_snapshot
    ):
        raise _unavailable()


def _require_same_model_role(
    *,
    current: _AgentRunMemoryAwareModelRoleEvidence,
    expected: _AgentRunMemoryAwareModelRoleEvidence,
) -> None:
    if (
        current.provider is not expected.provider
        or current.provider_snapshot != expected.provider_snapshot
        or current.handler is not expected.handler
        or current.handler_callable is not expected.handler_callable
        or current.activation is not expected.activation
        or current.activation_snapshot != expected.activation_snapshot
        or current.load_result is not expected.load_result
        or current.load_result_snapshot != expected.load_result_snapshot
        or current.authority is not expected.authority
        or current.authority_snapshot != expected.authority_snapshot
        or current.contract_sidecar is not expected.contract_sidecar
        or current.contract_sidecar_snapshot != expected.contract_sidecar_snapshot
        or current.model_id != expected.model_id
    ):
        raise _unavailable()


def _exact_provider(
    *,
    runtime: PluginRuntimeLoadingResult,
    capability_name: str,
    provider_id: str,
) -> ActiveCapabilityProviderDescriptor:
    matches = tuple(
        candidate
        for candidate in runtime.active_capabilities.descriptors_for(capability_name)
        if getattr(candidate, "provider_id", None) == provider_id
    )
    if len(matches) != 1 or type(matches[0]) is not ActiveCapabilityProviderDescriptor:
        raise _unavailable()
    provider = matches[0]
    exact = ActiveCapabilityProviderDescriptor(
        provider_id=provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=capability_name,
        risk_class=RiskClass.HIGH,
    )
    if provider != exact:
        raise _unavailable()
    return provider


def _exact_handler(
    *,
    runtime: PluginRuntimeLoadingResult,
    provider: ActiveCapabilityProviderDescriptor,
) -> ProviderHandlerReference:
    matches = tuple(
        candidate
        for candidate in runtime.provider_handlers
        if (
            getattr(candidate, "provider_id", None),
            getattr(candidate, "provider_plugin_id", None),
            getattr(candidate, "capability_name", None),
        )
        == (
            provider.provider_id,
            provider.provider_plugin_id,
            provider.capability_name,
        )
    )
    if len(matches) != 1 or type(matches[0]) is not ProviderHandlerReference:
        raise _unavailable()
    handler = matches[0]
    exact = rematerialize_provider_handler_reference(handler, provider=provider)
    if handler != exact or handler.handler is not exact.handler:
        raise _unavailable()
    return handler


def _exact_activation(
    runtime: PluginRuntimeLoadingResult,
    *,
    plugin_id: str,
    require_artifact: bool,
) -> ActivatedPluginManifestDigest:
    matches = tuple(
        candidate
        for candidate in runtime.activated_manifest_digests
        if getattr(candidate, "plugin_id", None) == plugin_id
    )
    if len(matches) != 1 or type(matches[0]) is not ActivatedPluginManifestDigest:
        raise _unavailable()
    activation = matches[0]
    exact = _snapshot_activation(activation)
    if activation != exact or (require_artifact and exact.runtime_artifact_revision is None):
        raise _unavailable()
    return activation


def _exact_loaded_result(
    *,
    runtime: PluginRuntimeLoadingResult,
    provider: ActiveCapabilityProviderDescriptor,
    sidecar: ProviderContractSidecarResult | None = None,
) -> PluginRuntimeLoadResult:
    matches = tuple(
        result
        for result in runtime.plugin_results
        if getattr(result, "plugin_id", None) == provider.provider_plugin_id
    )
    if len(matches) != 1 or type(matches[0]) is not PluginRuntimeLoadResult:
        raise _unavailable()
    result = matches[0]
    if (
        result.state is not PluginRuntimeLoadState.LOADED
        or type(result.provider_ids) is not tuple
        or type(result.provider_handler_ids) is not tuple
        or type(result.provider_contract_sidecars) is not tuple
        or result.provider_ids.count(provider.provider_id) != 1
        or result.provider_handler_ids.count(provider.provider_id) != 1
        or (sidecar is not None and result.provider_contract_sidecars.count(sidecar) != 1)
    ):
        raise _unavailable()
    _snapshot_load_result(result)
    return result


def _exact_memory_aware_requirement(
    *,
    runtime: PluginRuntimeLoadingResult,
    provider: ActiveCapabilityProviderDescriptor,
) -> AgentRunMemoryAwareRuntimeRequirementDescriptor:
    matches = tuple(
        candidate
        for candidate in runtime.agent_run_memory_aware_requirements
        if getattr(candidate, "provider_id", None) == provider.provider_id
    )
    if len(matches) != 1 or type(matches[0]) is not AgentRunMemoryAwareRuntimeRequirementDescriptor:
        raise _unavailable()
    requirement = matches[0]
    exact = _snapshot_memory_aware_requirement(requirement)
    if (
        requirement != exact
        or requirement.payload != exact.payload
        or requirement.digest != exact.digest
        or requirement.provider_plugin_id != provider.provider_plugin_id
    ):
        raise _unavailable()
    return requirement


def _exact_model_authority(
    *,
    runtime: PluginRuntimeLoadingResult,
    provider: ActiveCapabilityProviderDescriptor,
) -> ModelInferenceProviderAuthorityDescriptor:
    matches = tuple(
        candidate
        for candidate in runtime.model_inference_authorities
        if (
            getattr(candidate, "provider_id", None),
            getattr(candidate, "provider_plugin_id", None),
        )
        == (provider.provider_id, provider.provider_plugin_id)
    )
    if len(matches) != 1 or type(matches[0]) is not ModelInferenceProviderAuthorityDescriptor:
        raise _unavailable()
    authority = matches[0]
    exact = _snapshot_model_authority(authority)
    if authority != exact:
        raise _unavailable()
    return authority


def _exact_model_contract_sidecar(
    *,
    runtime: PluginRuntimeLoadingResult,
    provider: ActiveCapabilityProviderDescriptor,
    activation: ActivatedPluginManifestDigest,
    contract_id: str = MODEL_INFER_CONTRACT_ID,
    contract_digest: str = MODEL_INFER_CONTRACT_DIGEST,
) -> ProviderContractSidecarResult:
    matches = tuple(
        candidate
        for candidate in runtime.provider_contract_sidecars
        if (
            getattr(candidate, "provider_id", None),
            getattr(candidate, "provider_plugin_id", None),
            getattr(candidate, "capability_name", None),
            getattr(candidate, "steward_plugin_id", None),
            getattr(candidate, "contract_id", None),
            getattr(candidate, "contract_digest", None),
        )
        == (
            provider.provider_id,
            provider.provider_plugin_id,
            provider.capability_name,
            MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
            contract_id,
            contract_digest,
        )
    )
    if len(matches) != 1 or type(matches[0]) is not ProviderContractSidecarResult:
        raise _unavailable()
    sidecar = matches[0]
    exact = ProviderContractSidecarResult(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        activated_manifest_digest=activation.manifest_digest,
        runtime_artifact_revision=activation.runtime_artifact_revision or "",
        steward_plugin_id=MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=contract_id,
        contract_digest=contract_digest,
    )
    if sidecar != exact:
        raise _unavailable()
    return sidecar


def _source_evidence(
    *,
    app_home: Path,
    source_roots: tuple[Path, ...],
    selected_plugin_ids: tuple[str, ...],
    _source_discovery: SourcePluginDiscovery | None = None,
) -> _AgentRunMemoryAwareSourceEvidence:
    # A supplied observation belongs only to this caller's callback-free join;
    # standalone inspections always rediscover current source.
    if _source_discovery is None:
        discovery = discover_source_plugins(source_roots)
    else:
        if type(_source_discovery) is not SourcePluginDiscovery or any(
            type(values) is not tuple or any(type(value) is not expected for value in values)
            for values, expected in (
                (_source_discovery.records, SourcePluginRecord),
                (_source_discovery.errors, SourceManifestError),
                (_source_discovery.conflicts, SourceManifestConflict),
            )
        ):
            raise _unavailable()
        discovery = _source_discovery
    if discovery.errors or discovery.conflicts:
        raise _unavailable()
    records_by_id: dict[str, SourcePluginRecord] = {}
    for plugin_id in dict.fromkeys(selected_plugin_ids):
        matches = tuple(record for record in discovery.records if record.manifest.id == plugin_id)
        if len(matches) != 1 or type(matches[0]) is not SourcePluginRecord:
            raise _unavailable()
        records_by_id[plugin_id] = matches[0]
    records = tuple(records_by_id.values())
    catalog = declared_contract_catalog(records)
    return _AgentRunMemoryAwareSourceEvidence(
        app_home=app_home,
        source_roots=source_roots,
        records=records,
        catalog=catalog,
    )


def _require_source_activation(
    *,
    source: _AgentRunMemoryAwareSourceEvidence,
    activation: ActivatedPluginManifestDigest,
    prepared: _PreparedMemoryOuterSource | None = None,
) -> SourcePluginRecord:
    matches = tuple(
        record for record in source.records if record.manifest.id == activation.plugin_id
    )
    if len(matches) != 1 or type(matches[0]) is not SourcePluginRecord:
        raise _unavailable()
    record = matches[0]
    if manifest_contract_digest(record.manifest) != activation.manifest_digest:
        raise _unavailable()
    artifact_revision = activation.runtime_artifact_revision
    if artifact_revision is None or not record.manifest.runtime_artifacts:
        raise _unavailable()
    if prepared is not None:
        # _prepared_outer_source already observed this exact publication afresh.
        # ADR-016/159 makes its loaded release authoritative for preparation;
        # executable loading and worker launch still verify staged bytes.
        if (
            type(prepared) is not _PreparedMemoryOuterSource
            or prepared.source is not source
            or type(prepared.publication) is not _PublishedRuntimeParticipant
            or activation.plugin_id not in prepared.selected_runtime_plugin_ids
        ):
            raise _unavailable()
        runtime = prepared.publication._state.runtime
        if not any(item is activation for item in runtime.activated_manifest_digests):
            raise _unavailable()
        prepared.publication._require_local_identity(
            runtime_snapshot=runtime,
            home=source.app_home,
            plugin_source_roots=source.source_roots,
        )
        return record
    stage = verify_plugin_runtime_artifact_stage(
        app_home=source.app_home,
        plugin_id=activation.plugin_id,
        runtime_artifact_revision=artifact_revision,
    )
    if tuple(artifact.path for artifact in stage.artifacts) != record.manifest.runtime_artifacts:
        raise _unavailable()
    return record


def _require_exact_model_contract_package(
    catalog: DeclaredCapabilityContractCatalog,
    *,
    contract_id: str = MODEL_INFER_CONTRACT_ID,
    contract_digest: str = MODEL_INFER_CONTRACT_DIGEST,
) -> DeclaredCapabilityContractPackage:
    matches = tuple(
        package
        for package in catalog.packages()
        if (
            package.declared_steward_plugin_id,
            package.contract_id,
            package.contract_digest,
            package.capability_name,
        )
        == (
            MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
            contract_id,
            contract_digest,
            MODEL_INFER_CAPABILITY_NAME,
        )
    )
    if len(matches) != 1 or type(matches[0]) is not DeclaredCapabilityContractPackage:
        raise _unavailable()
    return matches[0]


def _require_exact_model_contract_reference(
    *,
    catalog: DeclaredCapabilityContractCatalog,
    declaring_plugin_id: str,
    direction: CapabilityContractReferenceDirection,
    contract_id: str = MODEL_INFER_CONTRACT_ID,
    contract_digest: str = MODEL_INFER_CONTRACT_DIGEST,
) -> DeclaredCapabilityContractReference:
    matches = tuple(
        reference
        for reference in catalog.references()
        if (
            reference.declaring_plugin_id,
            reference.direction,
            reference.capability_name,
            reference.declared_steward_plugin_id,
            reference.contract_id,
            reference.declared_contract_digest,
        )
        == (
            declaring_plugin_id,
            direction,
            MODEL_INFER_CAPABILITY_NAME,
            MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
            contract_id,
            contract_digest,
        )
    )
    if len(matches) != 1 or type(matches[0]) is not DeclaredCapabilityContractReference:
        raise _unavailable()
    reference = matches[0]
    if (
        not reference.reference_resolved
        or reference.failure_codes != ()
        or reference.available_contract_digest != contract_digest
    ):
        raise _unavailable()
    return reference

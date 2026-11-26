from __future__ import annotations

from collections.abc import Iterable
from contextlib import nullcontext
from dataclasses import (
    dataclass,
    field,
    replace,
)
from pathlib import Path

from branespace.app.runtime.plugins.declared_contract_catalog import declared_contract_catalog
from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    ModelInferenceProviderAuthorityDescriptor,
    PluginRuntimeLoadingResult,
    PluginRuntimeLoadResult,
    ProviderContractSidecarResult,
    ProviderHandlerReference,
    handler_ready_active_capabilities,
)
from branespace.app.services.extensions.runtime.loading.queries import (
    _ExactProviderRuntimeRouteSeal,
    _require_exact_provider_runtime_route_identity,
    _require_exact_provider_runtime_route_values,
    _revalidate_exact_provider_runtime_route,
    _seal_exact_provider_runtime_route,
)
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _PublishedRuntimeParticipant,
    _retain_published_runtime_participant,
)
from branespace.app.services.governance.permissions.storage import permission_read_session
from branespace.app.services.memory.operation_contracts.bindings import (
    MemoryDependencyProfile,
    MemoryDocumentEmbeddingDependency,
    MemoryQueryEmbeddingDependency,
    MemoryRetentionInferenceDependency,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    MemoryOperationPlanError,
    _plan_unavailable,
)
from branespace.app.services.memory.operation_coordination.plans.runtime_evidence import (
    _compose_memory_runtime_evidence,
    _exact_activation,
    _exact_handler,
    _exact_loaded_result,
    _exact_model_inference_authority,
    _exact_provider,
    _exact_sidecar,
    _MemoryProviderRuntimeEvidence,
    _MemoryProviderRuntimeIdentity,
    _MemoryRuntimeEvidence,
    _MemorySourceEvidence,
    _require_current_activation_identity,
    _require_exact_contract_package,
    _require_exact_contract_reference,
    _require_source_activation,
    _source_roots,
    _static_profile_identity,
    _validate_memory_provider_runtime_evidence,
)
from branespace.app.services.models.embedding.bindings import (
    ModelEmbeddingBindingError,
    ModelEmbeddingOperationBindingContext,
    _resolve_compatible_model_embedding_operation_binding,
    resolve_model_embedding_operation_binding,
)
from branespace.app.services.models.inference.bindings import (
    model_inference_provider_binding_context_from_plan,
    plan_model_inference_provider_bindings,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractReferenceDirection,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_DELEGATED,
    PROVIDER_CLASS_COMPOSITE_MODEL,
    ModelInferenceAuthorityScope,
)
from branespace.kernel.domain.models.model_inference_composites import (
    ModelInferenceDownstreamProviderRequirementDescriptor,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from branespace.kernel.services.extensions.plugins.source_catalog import (
    SourcePluginDiscovery,
    SourcePluginRecord,
)

from .settings import _revalidate_desired_embedding_settings


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _MemoryProviderRuntimeCurrentness:
    """Opaque Memory-specific source and exact runtime-route currentness."""

    _app_home: Path = field(repr=False)
    _source_roots: tuple[Path, ...] = field(repr=False)
    _source_identities: tuple[tuple[str, str, str, str], ...] = field(repr=False)
    _identity: _MemoryProviderRuntimeIdentity = field(repr=False)
    _evidence: _MemoryProviderRuntimeEvidence = field(repr=False)
    _handler_callable: object = field(repr=False, compare=False)
    _runtime_route: _ExactProviderRuntimeRouteSeal = field(repr=False)
    _published: (
        tuple[_PublishedRuntimeParticipant, _MemorySourceEvidence, SourcePluginDiscovery] | None
    ) = field(default=None, repr=False)

    def __repr__(self) -> str:
        return "<Memory provider runtime currentness>"


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _MemoryRetentionInferenceCurrentness:
    """Opaque exact model.infer child route for one retention dependency."""

    _dependency: MemoryRetentionInferenceDependency = field(repr=False)
    _runtime_route: _ExactProviderRuntimeRouteSeal = field(repr=False)
    _authority: ModelInferenceProviderAuthorityDescriptor = field(repr=False)
    _authority_snapshot: ModelInferenceProviderAuthorityDescriptor = field(repr=False)

    def __repr__(self) -> str:
        return "<Memory retention-inference currentness>"


def _capture_memory_provider_runtime_currentness(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    source: _MemorySourceEvidence,
    evidence: _MemoryProviderRuntimeEvidence,
    mounted_runtime=None,
    host_observations=None,
) -> _MemoryProviderRuntimeCurrentness:
    if type(source) is not _MemorySourceEvidence:
        raise _plan_unavailable()
    _validate_memory_provider_runtime_evidence(evidence)
    app_home = resolve_home(home)
    roots = _source_roots(plugin_source_roots)
    if source.app_home != app_home:
        raise _plan_unavailable()
    identity = _memory_provider_runtime_identity(evidence)
    contract_identity = (
        identity.contract_steward_plugin_id,
        identity.contract_id,
        identity.contract_digest,
    )
    _require_source_activation(source=source, activation=evidence.provider_activation)
    _require_exact_contract_package(source=source, contract_identity=contract_identity)
    _require_exact_contract_reference(
        source=source,
        declaring_plugin_id=identity.provider_owner_plugin_id,
        direction=CapabilityContractReferenceDirection.PROVIDES,
        capability_name=identity.capability_name,
        contract_identity=contract_identity,
    )
    source_plugin_ids = tuple(record.manifest.id for record in source.records)
    if len(source_plugin_ids) != len(set(source_plugin_ids)):
        raise _plan_unavailable()
    source_identities = tuple(
        (
            record.manifest.id,
            record.source_root,
            record.manifest_path,
            manifest_contract_digest(record.manifest),
        )
        for record in source.records
    )
    try:
        route = _seal_exact_provider_runtime_route(
            runtime_snapshot=runtime_snapshot,
            provider_id=identity.provider_id,
            provider_plugin_id=identity.provider_owner_plugin_id,
            capability_name=identity.capability_name,
            risk_class=identity.risk_class,
            contract_steward_plugin_id=identity.contract_steward_plugin_id,
            contract_id=identity.contract_id,
            contract_digest=identity.contract_digest,
            require_context=True,
        )
    except Exception:
        raise _plan_unavailable() from None
    currentness = _MemoryProviderRuntimeCurrentness(
        _app_home=app_home,
        _source_roots=roots,
        _source_identities=source_identities,
        _identity=identity,
        _evidence=_snapshot_memory_provider_runtime_evidence(evidence),
        _handler_callable=object.__getattribute__(evidence.handler, "handler"),
        _runtime_route=route,
    )
    published = _retain_published_runtime_participant(
        mounted_runtime=mounted_runtime,
        home=app_home,
        plugin_source_roots=roots,
        runtime_snapshot=runtime_snapshot,
        selected_plugin_ids=tuple(
            dict.fromkeys(
                item.provider_plugin_id
                for item in runtime_snapshot.active_capabilities.descriptors()
                if item.provider_plugin_id in source_plugin_ids
            )
        ),
    )
    if published is not None:
        discovery = published._source_discovery()
        prepared_source = _memory_provider_source_evidence_from_currentness(
            currentness, _source_discovery=discovery
        )
        currentness = replace(currentness, _published=(published, prepared_source, discovery))
    with (
        nullcontext(None)
        if host_observations is None
        else host_observations.host_runtime((published,))
    ) as observed:
        _revalidate_memory_provider_runtime_currentness(
            runtime_snapshot=runtime_snapshot,
            currentness=currentness,
            runtime_observation=observed,
        )
    return currentness


def _revalidate_memory_provider_runtime_currentness(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    currentness: _MemoryProviderRuntimeCurrentness,
    _source_discovery: SourcePluginDiscovery | None = None,
    storage_session=None,
    runtime_observation=None,
) -> _MemoryProviderRuntimeIdentity:
    identity, _, _ = _inspect_memory_provider_runtime_currentness(
        runtime_snapshot=runtime_snapshot,
        currentness=currentness,
        _source_discovery=_source_discovery,
        storage_session=storage_session,
        runtime_observation=runtime_observation,
    )
    return identity


def _inspect_memory_provider_runtime_currentness(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    currentness: _MemoryProviderRuntimeCurrentness,
    _source_discovery: SourcePluginDiscovery | None = None,
    storage_session=None,
    runtime_observation=None,
) -> tuple[_MemoryProviderRuntimeIdentity, _MemorySourceEvidence, SourcePluginDiscovery]:
    """Return current inert evidence for subordinate checks in this callback-free call."""
    if (
        type(runtime_snapshot) is not PluginRuntimeLoadingResult
        or type(currentness) is not _MemoryProviderRuntimeCurrentness
        or type(currentness._identity) is not _MemoryProviderRuntimeIdentity
        or type(currentness._runtime_route) is not _ExactProviderRuntimeRouteSeal
    ):
        raise _plan_unavailable()
    identity = currentness._identity
    try:
        _require_exact_provider_runtime_route_identity(
            seal=currentness._runtime_route,
            provider_id=identity.provider_id,
            provider_plugin_id=identity.provider_owner_plugin_id,
            capability_name=identity.capability_name,
            risk_class=identity.risk_class,
            contract_steward_plugin_id=identity.contract_steward_plugin_id,
            contract_id=identity.contract_id,
            contract_digest=identity.contract_digest,
            require_context=True,
        )
        _revalidate_exact_provider_runtime_route(
            runtime_snapshot=runtime_snapshot,
            seal=currentness._runtime_route,
        )
        if currentness._published is not None:
            published = currentness._published
            if (
                type(published) is not tuple
                or len(published) != 3
                or tuple(map(type, published))
                != (_PublishedRuntimeParticipant, _MemorySourceEvidence, SourcePluginDiscovery)
            ):
                raise _plan_unavailable()
            published[0]._require_current(
                runtime_snapshot=runtime_snapshot,
                home=currentness._app_home,
                plugin_source_roots=currentness._source_roots,
                storage_session=storage_session,
                runtime_observation=runtime_observation,
            )
    except Exception:
        raise _plan_unavailable() from None
    evidence = currentness._evidence
    _validate_memory_provider_runtime_evidence(evidence)
    if (
        _memory_provider_runtime_identity(evidence) != currentness._identity
        or object.__getattribute__(evidence.handler, "handler") is not currentness._handler_callable
    ):
        raise _plan_unavailable()
    if currentness._published is not None:
        _, source, discovery = currentness._published
        # Detached release declarations were admitted once. Exact runtime route
        # and handler checks above remain live; this proves no grant or lane.
        return identity, source, discovery
    discovery = (
        discover_source_plugins(currentness._source_roots)
        if _source_discovery is None
        else _source_discovery
    )
    source = _memory_provider_source_evidence_from_currentness(
        currentness, _source_discovery=discovery
    )
    contract_identity = (
        currentness._identity.contract_steward_plugin_id,
        currentness._identity.contract_id,
        currentness._identity.contract_digest,
    )
    _require_source_activation(source=source, activation=evidence.provider_activation)
    _require_exact_contract_package(source=source, contract_identity=contract_identity)
    _require_exact_contract_reference(
        source=source,
        declaring_plugin_id=currentness._identity.provider_owner_plugin_id,
        direction=CapabilityContractReferenceDirection.PROVIDES,
        capability_name=currentness._identity.capability_name,
        contract_identity=contract_identity,
    )
    return currentness._identity, source, discovery


def _capture_memory_retention_inference_currentness(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    provider_currentness: _MemoryProviderRuntimeCurrentness,
    owner_activation: ActivatedPluginManifestDigest,
    dependency: MemoryRetentionInferenceDependency,
    runtime_observation=None,
) -> _MemoryRetentionInferenceCurrentness:
    if type(dependency) is not MemoryRetentionInferenceDependency:
        raise _plan_unavailable()
    try:
        dependency.__post_init__()
        route = _seal_exact_provider_runtime_route(
            runtime_snapshot=runtime_snapshot,
            provider_id=dependency.provider.provider_id,
            provider_plugin_id=dependency.provider.provider_plugin_id,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
            contract_steward_plugin_id=dependency.provider_contract.steward_plugin_id,
            contract_id=dependency.provider_contract.contract_id,
            contract_digest=dependency.provider_contract.contract_digest,
            require_context=False,
        )
        _require_exact_provider_runtime_route_values(
            seal=route,
            provider=dependency.provider,
            activation=dependency.provider_activation,
            sidecar=dependency.provider_contract,
        )
        authority = _exact_profile_retention_authority_reference(
            runtime_snapshot=runtime_snapshot,
            dependency=dependency,
        )
        currentness = _MemoryRetentionInferenceCurrentness(
            _dependency=dependency,
            _runtime_route=route,
            _authority=authority,
            _authority_snapshot=replace(authority),
        )
        _revalidate_memory_retention_inference_currentness(
            runtime_snapshot=runtime_snapshot,
            provider_currentness=provider_currentness,
            owner_activation=owner_activation,
            dependency=dependency,
            currentness=currentness,
            runtime_observation=runtime_observation,
        )
        return currentness
    except MemoryOperationPlanError:
        raise
    except Exception:
        raise _plan_unavailable() from None


def _revalidate_memory_retention_inference_currentness(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    provider_currentness: _MemoryProviderRuntimeCurrentness,
    owner_activation: ActivatedPluginManifestDigest,
    dependency: MemoryRetentionInferenceDependency,
    currentness: _MemoryRetentionInferenceCurrentness,
    _dependency_token: object | None = None,
    _source_discovery: SourcePluginDiscovery | None = None,
    storage_session=None,
    runtime_observation=None,
) -> None:
    if (
        type(runtime_snapshot) is not PluginRuntimeLoadingResult
        or type(currentness) is not _MemoryRetentionInferenceCurrentness
        or (dependency if _dependency_token is None else _dependency_token)
        is not currentness._dependency
        or dependency.caller_activation != owner_activation
    ):
        raise _plan_unavailable()
    _, source, _ = _inspect_memory_provider_runtime_currentness(
        runtime_snapshot=runtime_snapshot,
        currentness=provider_currentness,
        _source_discovery=_source_discovery,
        storage_session=storage_session,
        runtime_observation=runtime_observation,
    )
    try:
        dependency.__post_init__()
        _require_exact_provider_runtime_route_identity(
            seal=currentness._runtime_route,
            provider_id=dependency.provider.provider_id,
            provider_plugin_id=dependency.provider.provider_plugin_id,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
            contract_steward_plugin_id=dependency.provider_contract.steward_plugin_id,
            contract_id=dependency.provider_contract.contract_id,
            contract_digest=dependency.provider_contract.contract_digest,
            require_context=False,
        )
        _require_exact_provider_runtime_route_values(
            seal=currentness._runtime_route,
            provider=dependency.provider,
            activation=dependency.provider_activation,
            sidecar=dependency.provider_contract,
        )
        _revalidate_exact_provider_runtime_route(
            runtime_snapshot=runtime_snapshot,
            seal=currentness._runtime_route,
        )
    except Exception:
        raise _plan_unavailable() from None
    authority = _exact_profile_retention_authority_reference(
        runtime_snapshot=runtime_snapshot,
        dependency=dependency,
    )
    authority_snapshot = replace(authority)
    if (
        authority is not currentness._authority
        or authority_snapshot != currentness._authority_snapshot
    ):
        raise _plan_unavailable()
    _revalidate_retention_inference(
        runtime_snapshot=_profile_retention_validation_runtime_snapshot(
            runtime_snapshot,
            selected_provider_id=dependency.provider.provider_id,
        ),
        source=source,
        owner_activation=owner_activation,
        dependency=dependency,
    )


def _profile_retention_validation_runtime_snapshot(
    runtime_snapshot: PluginRuntimeLoadingResult,
    *,
    selected_provider_id: str,
) -> PluginRuntimeLoadingResult:
    """Remove unrelated wrong-type noise before generic semantic validation."""

    if type(selected_provider_id) is not str or not selected_provider_id:
        raise _plan_unavailable()
    for value in runtime_snapshot.model_inference_downstream_requirements:
        if type(value) is ModelInferenceDownstreamProviderRequirementDescriptor:
            continue
        if _static_profile_identity(value, ("provider_id",)) == (selected_provider_id,):
            raise _plan_unavailable()
    return replace(
        runtime_snapshot,
        activated_manifest_digests=tuple(
            value
            for value in runtime_snapshot.activated_manifest_digests
            if type(value) is ActivatedPluginManifestDigest
        ),
        provider_contract_sidecars=tuple(
            value
            for value in runtime_snapshot.provider_contract_sidecars
            if type(value) is ProviderContractSidecarResult
        ),
        provider_handlers=tuple(
            value
            for value in runtime_snapshot.provider_handlers
            if type(value) is ProviderHandlerReference
        ),
        plugin_results=tuple(
            replace(
                value,
                provider_ids=tuple(
                    provider_id for provider_id in value.provider_ids if type(provider_id) is str
                ),
                provider_handler_ids=tuple(
                    provider_id
                    for provider_id in value.provider_handler_ids
                    if type(provider_id) is str
                ),
                provider_contract_sidecars=tuple(
                    sidecar
                    for sidecar in value.provider_contract_sidecars
                    if type(sidecar) is ProviderContractSidecarResult
                ),
            )
            for value in runtime_snapshot.plugin_results
            if type(value) is PluginRuntimeLoadResult
        ),
        model_inference_authorities=tuple(
            value
            for value in runtime_snapshot.model_inference_authorities
            if type(value) is ModelInferenceProviderAuthorityDescriptor
        ),
        model_inference_downstream_requirements=tuple(
            value
            for value in runtime_snapshot.model_inference_downstream_requirements
            if type(value) is ModelInferenceDownstreamProviderRequirementDescriptor
        ),
    )


def _exact_profile_retention_authority_reference(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    dependency: MemoryRetentionInferenceDependency,
) -> ModelInferenceProviderAuthorityDescriptor:
    selected_identity = (
        dependency.provider.provider_id,
        dependency.provider.provider_plugin_id,
    )
    matches: list[ModelInferenceProviderAuthorityDescriptor] = []
    for candidate in runtime_snapshot.model_inference_authorities:
        if type(candidate) is ModelInferenceProviderAuthorityDescriptor:
            if (candidate.provider_id, candidate.provider_plugin_id) == selected_identity:
                matches.append(candidate)
            continue
        if _static_profile_identity(candidate, ("provider_id", "provider_plugin_id")) == (
            selected_identity
        ):
            raise _plan_unavailable()
    if len(matches) != 1:
        raise _plan_unavailable()
    return matches[0]


def _inspect_memory_provider_runtime_currentness_for_host(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    currentness: _MemoryProviderRuntimeCurrentness,
    storage_session=None,
    runtime_observation=None,
) -> tuple[_MemoryProviderRuntimeIdentity, _MemorySourceEvidence, SourcePluginDiscovery]:
    """Join a Memory route seal to its exact host before revalidation."""

    if (
        type(currentness) is not _MemoryProviderRuntimeCurrentness
        or resolve_home(home) != currentness._app_home
        or _source_roots(plugin_source_roots) != currentness._source_roots
    ):
        raise _plan_unavailable()
    return _inspect_memory_provider_runtime_currentness(
        runtime_snapshot=runtime_snapshot,
        currentness=currentness,
        storage_session=storage_session,
        runtime_observation=runtime_observation,
    )


def _memory_provider_runtime_evidence_from_currentness(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    currentness: _MemoryProviderRuntimeCurrentness,
    _source_discovery: SourcePluginDiscovery | None = None,
    storage_session=None,
    runtime_observation=None,
) -> _MemoryProviderRuntimeEvidence:
    _revalidate_memory_provider_runtime_currentness(
        runtime_snapshot=runtime_snapshot,
        currentness=currentness,
        _source_discovery=_source_discovery,
        storage_session=storage_session,
        runtime_observation=runtime_observation,
    )
    return _snapshot_memory_provider_runtime_evidence(currentness._evidence)


def _discover_memory_provider_sources(
    currentness: _MemoryProviderRuntimeCurrentness,
) -> SourcePluginDiscovery:
    """Use the loaded declaration graph; callers still inspect live currentness."""
    if type(currentness) is not _MemoryProviderRuntimeCurrentness:
        raise _plan_unavailable()
    return (
        currentness._published[2]
        if currentness._published is not None
        else discover_source_plugins(currentness._source_roots)
    )


def _memory_provider_source_evidence_from_currentness(
    currentness: _MemoryProviderRuntimeCurrentness,
    *,
    _source_discovery: SourcePluginDiscovery | None = None,
) -> _MemorySourceEvidence:
    if type(currentness) is not _MemoryProviderRuntimeCurrentness:
        raise _plan_unavailable()
    discovery = (
        discover_source_plugins(currentness._source_roots)
        if _source_discovery is None
        else _source_discovery
    )
    if type(discovery) is not SourcePluginDiscovery or discovery.errors or discovery.conflicts:
        raise _plan_unavailable()
    records: list[SourcePluginRecord] = []
    for plugin_id, _root, _path, _digest in currentness._source_identities:
        matches = tuple(record for record in discovery.records if record.manifest.id == plugin_id)
        if len(matches) != 1 or type(matches[0]) is not SourcePluginRecord:
            raise _plan_unavailable()
        records.append(matches[0])
    source_identities = tuple(
        (
            record.manifest.id,
            record.source_root,
            record.manifest_path,
            manifest_contract_digest(record.manifest),
        )
        for record in records
    )
    if source_identities != currentness._source_identities:
        raise _plan_unavailable()
    exact_records = tuple(records)
    return _MemorySourceEvidence(
        app_home=currentness._app_home,
        records=exact_records,
        catalog=declared_contract_catalog(exact_records),
    )


def _memory_provider_runtime_identity(
    evidence: _MemoryProviderRuntimeEvidence,
) -> _MemoryProviderRuntimeIdentity:
    _validate_memory_provider_runtime_evidence(evidence)
    activation_revision = evidence.provider_activation.runtime_artifact_revision
    if activation_revision is None:
        raise _plan_unavailable()
    return _MemoryProviderRuntimeIdentity(
        provider_id=evidence.provider.provider_id,
        provider_owner_plugin_id=evidence.provider.provider_plugin_id,
        capability_name=evidence.provider.capability_name,
        risk_class=evidence.provider.risk_class,
        activated_manifest_digest=evidence.provider_activation.manifest_digest,
        runtime_artifact_revision=activation_revision,
        contract_steward_plugin_id=evidence.provider_contract.steward_plugin_id,
        contract_id=evidence.provider_contract.contract_id,
        contract_digest=evidence.provider_contract.contract_digest,
    )


def _snapshot_memory_provider_runtime_evidence(
    evidence: _MemoryProviderRuntimeEvidence,
) -> _MemoryProviderRuntimeEvidence:
    _validate_memory_provider_runtime_evidence(evidence)
    provider = evidence.provider
    sidecar = evidence.provider_contract
    load_result = evidence.provider_load_result
    handler = evidence.handler
    return _MemoryProviderRuntimeEvidence(
        provider=replace(provider),
        provider_activation=replace(evidence.provider_activation),
        provider_contract=replace(sidecar),
        provider_load_result=PluginRuntimeLoadResult(
            plugin_id=load_result.plugin_id,
            state=load_result.state,
            detail=load_result.detail,
            provider_ids=(provider.provider_id,),
            provider_handler_ids=(provider.provider_id,),
            provider_contract_sidecars=(replace(sidecar),),
        ),
        handler=replace(handler, _runtime_artifact_snapshot=None),
    )


def _profile_memory_runtime_evidence(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    caller_activation: ActivatedPluginManifestDigest,
    provider_currentness: _MemoryProviderRuntimeCurrentness,
    _source_discovery: SourcePluginDiscovery | None = None,
    storage_session=None,
    runtime_observation=None,
) -> _MemoryRuntimeEvidence:
    _require_current_activation_identity(
        runtime_snapshot=runtime_snapshot,
        activation=caller_activation,
    )
    provider_evidence = _memory_provider_runtime_evidence_from_currentness(
        runtime_snapshot=runtime_snapshot,
        currentness=provider_currentness,
        _source_discovery=_source_discovery,
        storage_session=storage_session,
        runtime_observation=runtime_observation,
    )
    return _compose_memory_runtime_evidence(
        caller_activation=caller_activation,
        provider_evidence=provider_evidence,
    )


def _revalidate_profile_dependencies(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    provider_currentness: _MemoryProviderRuntimeCurrentness,
    retention_currentness: _MemoryRetentionInferenceCurrentness | None,
    owner_activation: ActivatedPluginManifestDigest,
    dependency: MemoryDependencyProfile,
    sealed_embedding_binding: ModelEmbeddingOperationBindingContext | None,
    dependency_token: tuple | None = None,
    _source_discovery: SourcePluginDiscovery | None = None,
    storage_session=None,
    runtime_observation=None,
    settings_observation=None,
) -> None:
    if dependency_token is not None and (
        type(dependency_token) is not tuple or len(dependency_token) != 3
    ):
        raise _plan_unavailable()
    if (
        type(provider_currentness) is not _MemoryProviderRuntimeCurrentness
        or resolve_home(home) != provider_currentness._app_home
        or _source_roots(plugin_source_roots) != provider_currentness._source_roots
        or dependency.owner_activation != owner_activation
    ):
        raise _plan_unavailable()
    if dependency.retention_inference is None:
        if retention_currentness is not None:
            raise _plan_unavailable()
    else:
        _revalidate_memory_retention_inference_currentness(
            runtime_snapshot=runtime_snapshot,
            provider_currentness=provider_currentness,
            owner_activation=owner_activation,
            dependency=dependency.retention_inference,
            currentness=retention_currentness,
            _dependency_token=None if dependency_token is None else dependency_token[1],
            _source_discovery=_source_discovery,
            storage_session=storage_session if runtime_observation is None else None,
            runtime_observation=runtime_observation,
        )
    if dependency.desired_embedding_settings_revision is not None:
        _revalidate_desired_embedding_settings(
            home=home,
            plugin_source_roots=plugin_source_roots,
            runtime_snapshot=runtime_snapshot,
            owner_activation=owner_activation,
            dependency=dependency,
            storage_session=storage_session,
            settings_observation=settings_observation,
        )
    children = tuple(
        child
        for child in (dependency.query_embedding, dependency.document_embedding)
        if child is not None
    )
    if sealed_embedding_binding is None:
        if children:
            raise _plan_unavailable()
        return
    if (
        type(sealed_embedding_binding) is not ModelEmbeddingOperationBindingContext
        or len(children) != 1
        or (children[0].binding if dependency_token is None else dependency_token[2])
        is not sealed_embedding_binding
        or children[0].binding != sealed_embedding_binding
        or sealed_embedding_binding.caller_plugin_id != owner_activation.plugin_id
        or sealed_embedding_binding.caller_activated_manifest_digest
        != owner_activation.manifest_digest
    ):
        raise _plan_unavailable()


def _revalidate_dependencies(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    source: _MemorySourceEvidence,
    dependency: MemoryDependencyProfile,
    owner_activation: ActivatedPluginManifestDigest,
    _before_current_facts=None,
    _read_current_facts=None,
) -> None:
    if dependency.owner_activation != owner_activation:
        raise _plan_unavailable()
    if dependency.retention_inference is not None:
        _revalidate_retention_inference(
            runtime_snapshot=runtime_snapshot,
            source=source,
            owner_activation=owner_activation,
            dependency=dependency.retention_inference,
        )

    def before_read(session):
        if _before_current_facts is not None:
            _before_current_facts(session)
        if dependency.desired_embedding_settings_revision is not None:
            _revalidate_desired_embedding_settings(
                home=home,
                plugin_source_roots=plugin_source_roots,
                runtime_snapshot=runtime_snapshot,
                owner_activation=owner_activation,
                dependency=dependency,
                storage_session=session,
            )

    has_embedding = False
    for child in (dependency.query_embedding, dependency.document_embedding):
        if child is not None:
            has_embedding = True
            _revalidate_embedding(
                home=home,
                plugin_source_roots=plugin_source_roots,
                runtime_snapshot=runtime_snapshot,
                owner_activation=owner_activation,
                dependency=child,
                _before_current_read=before_read,
                _after_current_read=_read_current_facts,
            )

    if not has_embedding:
        if dependency.desired_embedding_settings_revision is not None:
            raise _plan_unavailable()
        if _before_current_facts is not None or _read_current_facts is not None:
            publication = runtime_snapshot._publication_metadata
            if publication is None or publication.history is None:
                raise _plan_unavailable()
            with permission_read_session(
                home, publication.storage_provider, expected_history=publication.history
            ) as session:
                before_read(session)
                if _read_current_facts is not None:
                    _read_current_facts(session)


def _revalidate_embedding(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    owner_activation: ActivatedPluginManifestDigest,
    dependency: MemoryQueryEmbeddingDependency | MemoryDocumentEmbeddingDependency,
    _before_current_read=None,
    _after_current_read=None,
) -> None:
    binding = dependency.binding
    if (
        binding.caller_plugin_id != owner_activation.plugin_id
        or binding.caller_activated_manifest_digest != owner_activation.manifest_digest
    ):
        raise _plan_unavailable()
    current = resolve_model_embedding_operation_binding(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        caller_plugin_id=owner_activation.plugin_id,
        provider_id=binding.provider_id,
        model_id=binding.model_id,
        _before_current_read=_before_current_read,
        _after_current_read=_after_current_read,
    )
    if current.vector_space_digest != binding.vector_space_digest:
        try:
            current = _resolve_compatible_model_embedding_operation_binding(
                home=home,
                runtime_snapshot=runtime_snapshot,
                binding=current,
                expected_vector_space_digest=binding.vector_space_digest,
            )
        except ModelEmbeddingBindingError:
            raise _plan_unavailable() from None
    if current != binding:
        raise _plan_unavailable()


def _revalidate_retention_inference(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    source: _MemorySourceEvidence,
    owner_activation: ActivatedPluginManifestDigest,
    dependency: MemoryRetentionInferenceDependency,
) -> None:
    if dependency.caller_activation != owner_activation:
        raise _plan_unavailable()
    registry = runtime_snapshot.active_capabilities
    if not registry.has_plugin(owner_activation.plugin_id) or not registry.plugin_requires(
        owner_activation.plugin_id, MODEL_INFER_CAPABILITY_NAME
    ):
        raise _plan_unavailable()
    provider = _exact_provider(
        runtime_snapshot=runtime_snapshot,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        provider_id=dependency.provider.provider_id,
    )
    if provider != dependency.provider:
        raise _plan_unavailable()
    handler = _exact_handler(runtime_snapshot=runtime_snapshot, provider=provider)
    provider_activation = _exact_activation(
        runtime_snapshot,
        plugin_id=provider.provider_plugin_id,
    )
    if provider_activation != dependency.provider_activation:
        raise _plan_unavailable()
    sidecar = _exact_sidecar(
        runtime_snapshot=runtime_snapshot,
        provider=provider,
        provider_activation=provider_activation,
        contract_identity=(
            dependency.provider_contract.steward_plugin_id,
            dependency.provider_contract.contract_id,
            dependency.provider_contract.contract_digest,
        ),
    )
    if sidecar != dependency.provider_contract:
        raise _plan_unavailable()
    _exact_loaded_result(
        runtime_snapshot=runtime_snapshot,
        provider=provider,
        sidecar=sidecar,
    )
    authority = _exact_model_inference_authority(
        runtime_snapshot=runtime_snapshot,
        provider=provider,
    )
    if (
        authority.provider_class == PROVIDER_CLASS_COMPOSITE_MODEL
        or authority.data_egress_class == DATA_EGRESS_CLASS_DELEGATED
    ):
        raise _plan_unavailable()
    if handler.accepts_context and any(
        requirement.provider_id == provider.provider_id
        for requirement in runtime_snapshot.model_inference_downstream_requirements
    ):
        raise _plan_unavailable()
    plan = plan_model_inference_provider_bindings(
        active_capabilities=handler_ready_active_capabilities(
            runtime_snapshot,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
        ),
        primary_provider_id=provider.provider_id,
        downstream_provider_id=None,
        downstream_requirements=runtime_snapshot.model_inference_downstream_requirements,
    )
    binding_context = model_inference_provider_binding_context_from_plan(plan)
    if binding_context != dependency.binding_context:
        raise _plan_unavailable()
    model_id = dependency.authority_scope.payload["model"]["model_id"]
    current_scope = ModelInferenceAuthorityScope.from_parts(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        provider_class=authority.provider_class,
        model_id=model_id,
        data_egress_class=authority.data_egress_class,
        connection_type_id=authority.connection_type_id,
    )
    if current_scope != dependency.authority_scope:
        raise _plan_unavailable()
    contract_identity = (
        sidecar.steward_plugin_id,
        sidecar.contract_id,
        sidecar.contract_digest,
    )
    _require_source_activation(source=source, activation=owner_activation)
    _require_source_activation(source=source, activation=provider_activation)
    _require_exact_contract_package(source=source, contract_identity=contract_identity)
    _require_exact_contract_reference(
        source=source,
        declaring_plugin_id=owner_activation.plugin_id,
        direction=CapabilityContractReferenceDirection.REQUIRES,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        contract_identity=contract_identity,
    )
    _require_exact_contract_reference(
        source=source,
        declaring_plugin_id=provider.provider_plugin_id,
        direction=CapabilityContractReferenceDirection.PROVIDES,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        contract_identity=contract_identity,
    )

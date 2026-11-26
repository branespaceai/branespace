from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.extensions.management.settings import (
    PluginSettingsInspectResult,
    PluginSettingsSnapshotResult,
)
from branespace.app.services.extensions.management.settings.queries import (
    plugin_settings_snapshot_result,
)
from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    ModelInferenceProviderAuthorityDescriptor,
    PluginRuntimeLoadingResult,
    ProviderContractSidecarResult,
    handler_ready_active_capabilities,
)
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _retain_published_runtime_participant,
)
from branespace.app.services.memory.operation_contracts.bindings import (
    MemoryRetentionInferenceDependency,
)
from branespace.app.services.models.inference.bindings import (
    model_inference_provider_binding_context_from_plan,
    plan_model_inference_provider_bindings,
)
from branespace.app.services.models.provider_options import (
    MODEL_PROVIDER_OPTION_INSPECTION_REJECTED,
    inspect_model_provider_option,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.extensions.plugin_settings import (
    PluginSettingsModelSelector,
    PluginSettingsSchemaArtifact,
    PluginSettingsValidationError,
    validate_plugin_settings_document,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_CONTRACT_DIGEST,
    MODEL_INFER_CONTRACT_ID,
    MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_INFER_STRUCTURED_CONTRACT_DIGEST,
    MODEL_INFER_STRUCTURED_CONTRACT_ID,
)
from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_DELEGATED,
    PROVIDER_CLASS_COMPOSITE_MODEL,
    ModelInferenceAuthorityScope,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest

__all__: tuple[str, ...] = ()

_UNAVAILABLE_REASON = "Memory retention dependency unavailable."


class _MemoryRetentionDependencyUnavailable(RuntimeError):
    """Fixed host-only failure for unavailable retention-model evidence."""


def _resolve_memory_retention_dependency_from_settings(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    memory_observe_provider_id: str,
    host_observations=None,
) -> MemoryRetentionInferenceDependency | None:
    """Resolve one exact terminal retention model from the Memory owner's settings."""

    try:
        if type(runtime_snapshot) is not PluginRuntimeLoadingResult:
            raise _unavailable()
        if isinstance(plugin_source_roots, str | bytes | Path):
            raise _unavailable()
        source_roots = tuple(Path(root).expanduser() for root in plugin_source_roots)
        canonical_source_roots = tuple(root.resolve() for root in source_roots)
        if (
            not source_roots
            or len(canonical_source_roots) != len(set(canonical_source_roots))
            or any(not root.is_dir() for root in source_roots)
        ):
            raise _unavailable()
        memory_provider = _exact_provider(
            runtime_snapshot,
            capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
            provider_id=memory_observe_provider_id,
        )
        memory_activation = _exact_activation(
            runtime_snapshot,
            memory_provider.provider_plugin_id,
        )
        if not runtime_snapshot.active_capabilities.plugin_requires(
            memory_provider.provider_plugin_id,
            MODEL_INFER_CAPABILITY_NAME,
        ):
            return None

        selector = _memory_model_selector(
            home=home,
            source_roots=source_roots,
            memory_activation=memory_activation,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            runtime_snapshot=runtime_snapshot,
            host_observations=host_observations,
        )
        model_provider = _exact_provider(
            runtime_snapshot,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            provider_id=selector.provider_id,
        )
        model_activation = _exact_activation(
            runtime_snapshot,
            model_provider.provider_plugin_id,
        )
        publication = _retain_published_runtime_participant(
            home=resolve_home(home),
            plugin_source_roots=source_roots,
            runtime_snapshot=runtime_snapshot,
            selected_plugin_ids=tuple(
                dict.fromkeys(
                    (
                        memory_activation.plugin_id,
                        model_activation.plugin_id,
                    )
                )
            ),
        )

        from branespace.app.services.models.provider_options.storage import (
            _PublishedModelCurrentness,
        )

        require_current = _PublishedModelCurrentness(
            publication,
            runtime_snapshot,
            resolve_home(home),
            source_roots,
        )

        accepted = _accepted_retention_contracts(runtime_snapshot, memory_activation, source_roots)
        model_contract = _exact_sidecar(runtime_snapshot, model_provider.provider_id, accepted)
        model_authority = _exact_model_authority(
            runtime_snapshot,
            model_provider.provider_id,
        )
        if (
            model_provider.risk_class is not RiskClass.HIGH
            or model_authority.provider_class == PROVIDER_CLASS_COMPOSITE_MODEL
            or model_authority.data_egress_class == DATA_EGRESS_CLASS_DELEGATED
        ):
            raise _unavailable()
        discovery, candidates = (
            publication._connection_inputs(model_authority.connection_type_id)
            if publication is not None
            else (None, None)
        )
        option_inspection = inspect_model_provider_option(
            home=home,
            plugin_source_roots=source_roots,
            runtime_snapshot=runtime_snapshot,
            provider_id=model_provider.provider_id,
            model_id=selector.model_id,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            _source_discovery=discovery,
            _activation_candidates=candidates,
            _revalidate=require_current,
        )
        if option_inspection.state == MODEL_PROVIDER_OPTION_INSPECTION_REJECTED:
            raise _unavailable()
        plan = plan_model_inference_provider_bindings(
            active_capabilities=handler_ready_active_capabilities(
                runtime_snapshot,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
            ),
            primary_provider_id=model_provider.provider_id,
            downstream_provider_id=None,
            downstream_requirements=(runtime_snapshot.model_inference_downstream_requirements),
        )
        binding_context = model_inference_provider_binding_context_from_plan(plan)
        if binding_context is None or binding_context.downstream_required:
            raise _unavailable()
        authority_scope = ModelInferenceAuthorityScope.from_parts(
            provider_id=model_provider.provider_id,
            provider_plugin_id=model_provider.provider_plugin_id,
            provider_class=model_authority.provider_class,
            model_id=selector.model_id,
            data_egress_class=model_authority.data_egress_class,
            connection_type_id=model_authority.connection_type_id,
        )
        if host_observations is None:
            require_current()
        else:
            # Provider callbacks above keep their fresh guards. Constructing
            # the returned dependency is only host preparation metadata.
            with host_observations.host_runtime((publication,)) as observed:
                observed.require_current(
                    publication,
                    runtime_snapshot=runtime_snapshot,
                    home=resolve_home(home),
                    plugin_source_roots=source_roots,
                )
        return MemoryRetentionInferenceDependency(
            caller_activation=memory_activation,
            provider=model_provider,
            provider_activation=model_activation,
            provider_contract=model_contract,
            authority_scope=authority_scope,
            binding_context=binding_context,
        )
    except _MemoryRetentionDependencyUnavailable:
        raise
    except Exception:
        raise _unavailable() from None


def _memory_model_selector(
    *,
    home: Path | None,
    source_roots: tuple[Path, ...],
    memory_activation: ActivatedPluginManifestDigest,
    capability_name: str,
    runtime_snapshot: PluginRuntimeLoadingResult,
    host_observations=None,
) -> PluginSettingsModelSelector:
    published = runtime_snapshot._publication_metadata
    if published is None:
        raise _unavailable()
    if host_observations is not None:
        with host_observations.stage(host_only=True) as stage:
            stage.runtime_namespace(published)
            return _memory_model_selector_in_storage(
                home=home,
                source_roots=source_roots,
                memory_activation=memory_activation,
                capability_name=capability_name,
                runtime_snapshot=runtime_snapshot,
                session=stage.session,
            )
    with (
        published.storage_provider.phase_session(
            readonly=True, expected_history=published.history
        ) as owner,
        owner.admitted_read() as (session, _),
    ):
        return _memory_model_selector_in_storage(
            home=home,
            source_roots=source_roots,
            memory_activation=memory_activation,
            capability_name=capability_name,
            runtime_snapshot=runtime_snapshot,
            session=session,
        )


def _memory_model_selector_in_storage(
    *,
    home,
    source_roots,
    memory_activation,
    capability_name,
    runtime_snapshot,
    session,
):
    return _memory_model_selection_in_storage(
        home=home,
        source_roots=source_roots,
        memory_activation=memory_activation,
        capability_name=capability_name,
        runtime_snapshot=runtime_snapshot,
        session=session,
    )[0]


def _memory_model_selection_in_storage(
    *,
    home,
    source_roots,
    memory_activation,
    capability_name,
    runtime_snapshot,
    session,
):
    publication = _retain_published_runtime_participant(
        home=resolve_home(home),
        plugin_source_roots=source_roots,
        runtime_snapshot=runtime_snapshot,
        selected_plugin_ids=(memory_activation.plugin_id,),
    )
    if publication is None:
        raise _unavailable()
    records = tuple(
        record
        for record in publication._source_discovery(
            plugin_ids=(memory_activation.plugin_id,)
        ).records
        if record.manifest.id == memory_activation.plugin_id
    )
    if (
        len(records) != 1
        or manifest_contract_digest(records[0].manifest) != memory_activation.manifest_digest
    ):
        raise _unavailable()
    manifest = records[0].manifest
    artifact = PluginSettingsSchemaArtifact(
        plugin_id=manifest.id,
        plugin_version=manifest.version,
        manifest_digest=memory_activation.manifest_digest,
        schema=manifest.settings_schema,
    )
    current = session.settings.get(plugin_id=memory_activation.plugin_id)
    if current is None:
        raise _unavailable()
    inspection = PluginSettingsInspectResult(
        app_home=resolve_home(home), snapshot=plugin_settings_snapshot_result(current)
    )
    if (
        type(artifact) is not PluginSettingsSchemaArtifact
        or type(inspection) is not PluginSettingsInspectResult
        or type(inspection.snapshot) is not PluginSettingsSnapshotResult
    ):
        raise _unavailable()
    snapshot = inspection.snapshot
    if (
        artifact.plugin_id != memory_activation.plugin_id
        or artifact.manifest_digest != memory_activation.manifest_digest
        or snapshot.plugin_id != artifact.plugin_id
        or snapshot.plugin_version != artifact.plugin_version
        or snapshot.manifest_digest != artifact.manifest_digest
    ):
        raise _unavailable()
    try:
        document = validate_plugin_settings_document(snapshot.settings, artifact.schema)
    except PluginSettingsValidationError:
        raise _unavailable() from None
    selectors = tuple(
        selector
        for selector in document.model_selectors
        if selector.capability_name == capability_name
    )
    if len(selectors) != 1 or type(selectors[0]) is not PluginSettingsModelSelector:
        raise _unavailable()
    if publication is not None:
        publication._require_current(
            runtime_snapshot=runtime_snapshot,
            home=resolve_home(home),
            plugin_source_roots=source_roots,
            storage_session=session,
        )
    return selectors[0], snapshot.revision


def _exact_provider(
    runtime: PluginRuntimeLoadingResult,
    *,
    capability_name: str,
    provider_id: str,
) -> ActiveCapabilityProviderDescriptor:
    matches = tuple(
        provider
        for provider in handler_ready_active_capabilities(
            runtime,
            capability_name=capability_name,
        ).descriptors_for(capability_name)
        if provider.provider_id == provider_id
    )
    if len(matches) != 1 or type(matches[0]) is not ActiveCapabilityProviderDescriptor:
        raise _unavailable()
    return matches[0]


def _exact_activation(
    runtime: PluginRuntimeLoadingResult,
    plugin_id: str,
) -> ActivatedPluginManifestDigest:
    matches = tuple(
        activation
        for activation in runtime.activated_manifest_digests
        if activation.plugin_id == plugin_id
    )
    if (
        len(matches) != 1
        or type(matches[0]) is not ActivatedPluginManifestDigest
        or matches[0].runtime_artifact_revision is None
    ):
        raise _unavailable()
    return matches[0]


def _exact_sidecar(
    runtime: PluginRuntimeLoadingResult,
    provider_id: str,
    accepted: frozenset[tuple[str, str, str]],
) -> ProviderContractSidecarResult:
    matches = tuple(
        sidecar
        for sidecar in runtime.provider_contract_sidecars
        if (
            sidecar.provider_id == provider_id
            and sidecar.capability_name == MODEL_INFER_CAPABILITY_NAME
            and sidecar.steward_plugin_id == MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID
            and (sidecar.steward_plugin_id, sidecar.contract_id, sidecar.contract_digest)
            in accepted
        )
    )
    if len(matches) != 1 or type(matches[0]) is not ProviderContractSidecarResult:
        raise _unavailable()
    return matches[0]


def _accepted_retention_contracts(
    runtime: PluginRuntimeLoadingResult,
    memory_activation: ActivatedPluginManifestDigest,
    source_roots: tuple[Path, ...],
) -> frozenset[tuple[str, str, str]]:
    discovery = runtime._published_source_discovery
    if discovery is None:
        discovery = discover_source_plugins(source_roots)
    records = tuple(
        record for record in discovery.records if record.manifest.id == memory_activation.plugin_id
    )
    if (
        len(records) != 1
        or manifest_contract_digest(records[0].manifest) != memory_activation.manifest_digest
    ):
        raise _unavailable()
    supported = {
        (
            MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
            MODEL_INFER_CONTRACT_ID,
            MODEL_INFER_CONTRACT_DIGEST,
        ),
        (
            MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
            MODEL_INFER_STRUCTURED_CONTRACT_ID,
            MODEL_INFER_STRUCTURED_CONTRACT_DIGEST,
        ),
    }
    accepted = frozenset(
        (reference.steward_plugin_id, reference.contract_id, reference.contract_digest)
        for requirement in records[0].manifest.capabilities.contract_requirements
        if requirement.name == MODEL_INFER_CAPABILITY_NAME
        for reference in requirement.accepts
    )
    if not accepted.intersection(supported):
        raise _unavailable()
    return accepted.intersection(supported)


def _exact_model_authority(
    runtime: PluginRuntimeLoadingResult,
    provider_id: str,
) -> ModelInferenceProviderAuthorityDescriptor:
    matches = tuple(
        authority
        for authority in runtime.model_inference_authorities
        if authority.provider_id == provider_id
    )
    if len(matches) != 1 or type(matches[0]) is not ModelInferenceProviderAuthorityDescriptor:
        raise _unavailable()
    return matches[0]


def _unavailable() -> _MemoryRetentionDependencyUnavailable:
    return _MemoryRetentionDependencyUnavailable(_UNAVAILABLE_REASON)

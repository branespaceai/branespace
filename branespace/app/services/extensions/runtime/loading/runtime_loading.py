from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import replace
from pathlib import Path

from branespace.app.runtime.plugins.artifacts import (
    PluginRuntimeArtifactError,
    PluginRuntimeArtifactSnapshot,
    snapshot_plugin_runtime_artifact_stage,
    verify_plugin_runtime_artifact_stage,
)
from branespace.app.runtime.plugins.snapshot_imports import (
    RuntimeArtifactImportProvenance as _RuntimeArtifactImportProvenance,
)
from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.runtime.storage.selection import close_selected_storage, select_core_storage
from branespace.app.services.operational_failures.fallback import (
    capture_runtime_failure,
    report_runtime_loading,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AgentRunMemoryAwareContractValidationError,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_requirements import (
    AgentRunMemoryAwareRuntimeRequirementDescriptor,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunModelRequirementDescriptor,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AgentRunContractValidationError,
)
from branespace.kernel.domain.extensions.runtime_artifacts import (
    validate_runtime_artifact_plugin_id,
)
from branespace.kernel.domain.models.model_inference_composites import (
    ModelInferenceCompositeValidationError,
    ModelInferenceDownstreamProviderRequirementDescriptor,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.extensions.runtime_storage import PluginRuntimeStorageProvider
from branespace.kernel.ports.memory.native_vector_layouts import MemoryNativeVectorLayoutProvisioner
from branespace.kernel.ports.substrate.native_stats import NativeStatsRepository
from branespace.kernel.services.capabilities.provider_contracts import (
    ProviderContractSidecarValidationError,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActivePluginDescriptor,
    CapabilityRegistrationError,
)
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
    currently_activated_plugin_manifests,
)
from branespace.kernel.services.extensions.plugins.source_catalog import (
    SourcePluginDiscovery,
    SourcePluginRecord,
)

from ..facets.computer_facets import ComputerProviderRuntimeFacet
from ..facets.model_embedding_artifact_facets import (
    ModelEmbeddingProviderRuntimeArtifactFacet,
)
from ..facets.relevance_provider_facets import RelevanceProviderRuntimeFacet
from ..mounted.lifecycle import AppLifecycleHookHandlerReference
from ..mounted.publication_metadata import capture_runtime_publication_metadata
from .commands import (
    RuntimeEntrypointExecutionError,
    RuntimeEntrypointImportError,
    RuntimeProviderValidationError,
    RuntimeRegistrationValidationError,
    run_runtime_entrypoint,
)
from .contribution_materialization import materialize_runtime_contribution
from .contribution_publication import RuntimeContribution as RuntimeContribution
from .contribution_publication import publish_runtime_contributions as publish_runtime_contributions
from .dtos import (
    ActivatedPluginManifestDigest,
    AppLifecycleHookDescriptor,
    MemoryActiveGenerationPinResolverReference,
    ModelEmbeddingProviderAuthorityDescriptor,
    ModelInferenceProviderAuthorityDescriptor,
    ModelProviderOptionsResolverReference,
    PluginRuntimeInspectionResult,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    ProviderHandlerReference,
)
from .queries import PluginRuntimeLoadingResult as PluginRuntimeLoadingResult
from .queries import (
    runtime_inspection_from_loading_result as runtime_inspection_from_loading_result,
)
from .registration import RuntimeRegistrationContext as RuntimeRegistrationContext


def active_plugin_descriptor_from_activated_manifest(
    activated: ActivatedPluginManifest,
) -> ActivePluginDescriptor:
    return ActivePluginDescriptor(
        plugin_id=activated.plugin_id,
        required_capabilities=activated.manifest.capabilities.requires,
    )


def inspect_plugin_runtime_loading(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    storage_provider: PluginRuntimeStorageProvider | None = None,
) -> PluginRuntimeInspectionResult:
    source_roots = tuple(plugin_source_roots)
    with load_plugin_runtime_providers(
        home=home,
        plugin_source_roots=source_roots,
        storage_provider=storage_provider,
    ) as runtime:
        return runtime_inspection_from_loading_result(runtime, source_roots=source_roots)


_ReviewSelection = Callable[
    [
        SourcePluginDiscovery,
        tuple[ActivatedPluginManifest, ...],
        Path,
        PluginRuntimeStorageProvider,
        CoreHistoryAdmission,
    ],
    None,
]


def load_plugin_runtime_providers(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    included_plugin_ids: Iterable[str] | None = None,
    review_selection: _ReviewSelection | None = None,
    storage_provider: PluginRuntimeStorageProvider | None = None,
    expected_history: CoreHistoryAdmission | None = None,
    native_stats_repository: NativeStatsRepository | None = None,
    memory_native_vector_layouts: MemoryNativeVectorLayoutProvisioner | None = None,
) -> PluginRuntimeLoadingResult:
    """Retain fallback selection until the loading result's explicit close."""
    app_home = resolve_home(home)
    owned = None
    try:
        if storage_provider is None:
            owned = select_core_storage(app_home)
            storage_provider = owned.conversation_storage()
            if memory_native_vector_layouts is None:
                memory_native_vector_layouts = owned.memory_native_vector_layouts()
            if native_stats_repository is None:
                native_stats_repository = owned.native_statistics_repository()
        loaded = _load_plugin_runtime_providers(
            home=app_home,
            plugin_source_roots=plugin_source_roots,
            included_plugin_ids=included_plugin_ids,
            review_selection=review_selection,
            storage_provider=storage_provider,
            expected_history=expected_history,
            native_stats_repository=native_stats_repository,
            memory_native_vector_layouts=memory_native_vector_layouts,
        )
        return replace(loaded, _owned_storage=owned)
    except BaseException as error:
        if owned is not None:
            close_selected_storage(owned, error=error)
        raise


def _load_plugin_runtime_providers(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    included_plugin_ids: Iterable[str] | None = None,
    review_selection: _ReviewSelection | None = None,
    storage_provider: PluginRuntimeStorageProvider | None = None,
    expected_history: CoreHistoryAdmission | None = None,
    native_stats_repository: NativeStatsRepository | None = None,
    memory_native_vector_layouts: MemoryNativeVectorLayoutProvisioner | None = None,
) -> PluginRuntimeLoadingResult:
    """Load one generation using the supplied exact storage facets."""
    app_home = resolve_home(home)
    source_roots = tuple(plugin_source_roots)
    included = _included_plugin_ids(included_plugin_ids)
    from .storage import require_prepared_record_schemas, selected_runtime_facts

    publication_cursor, lifecycle_records, activation_statuses, publication_history = (
        selected_runtime_facts(storage_provider, expected_history=expected_history)
    )
    lifecycle_error = activation_error = None
    discovery = discover_source_plugins(source_roots)
    activation_candidates = discover_activation_manifest_candidates(discovery)

    if lifecycle_error is None and activation_error is None:
        activated_plugins = currently_activated_plugin_manifests(
            lifecycle_records=lifecycle_records,
            activation_candidates=activation_candidates,
            activation_statuses=activation_statuses,
        )
    else:
        activated_plugins = ()
    activation_namespace = activated_plugins
    if included is not None:
        activated_plugins = tuple(
            activated for activated in activated_plugins if activated.plugin_id in included
        )
    if review_selection is not None:
        review_selection(
            discovery, activated_plugins, app_home, storage_provider, publication_history
        )
    require_prepared_record_schemas(
        storage_provider, activated_plugins, expected_history=publication_history
    )
    publication_metadata = (
        capture_runtime_publication_metadata(
            publication_cursor,
            discovery,
            activated_plugins,
            activation_namespace=activation_namespace,
            activation_candidates=activation_candidates,
            activation_statuses=activation_statuses,
            storage_provider=storage_provider,
            native_stats_repository=native_stats_repository,
            memory_native_vector_layouts=memory_native_vector_layouts,
            history=publication_history,
            home=app_home,
        )
        if publication_cursor is not None
        else None
    )

    active_plugins = tuple(
        active_plugin_descriptor_from_activated_manifest(activated)
        for activated in activated_plugins
    )
    activated_by_plugin_id = {record.plugin_id: record for record in activated_plugins}
    plugin_results: list[PluginRuntimeLoadResult] = []
    contributions: list[RuntimeContribution] = []
    previous_failures = {}

    for source_record in discovery.records:
        if included is not None and source_record.manifest.id not in included:
            continue
        activated = activated_by_plugin_id.get(source_record.manifest.id)
        if activated is None:
            plugin_results.append(
                PluginRuntimeLoadResult(
                    plugin_id=source_record.manifest.id,
                    state=PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED,
                    detail="plugin is not currently activated",
                )
            )
            continue

        previous_failures[activated.plugin_id] = capture_runtime_failure(
            activated.plugin_id,
            storage_provider=storage_provider,
            expected_history=publication_history,
        )
        (
            plugin_result,
            active_plugin,
            provider_descriptors,
            provider_handlers,
            model_inference_authorities,
            model_inference_downstream_requirements,
            app_lifecycle_hook_descriptors,
            app_lifecycle_hook_handlers,
            agent_run_model_requirements,
            model_embedding_authorities,
            model_provider_option_resolvers,
            memory_active_generation_pin_resolvers,
            agent_run_memory_aware_requirements,
            computer_provider_runtime_facets,
            model_embedding_runtime_artifact_facets,
            relevance_provider_runtime_facets,
        ) = load_runtime_contribution(
            activated,
            app_home=app_home,
            source_records=discovery.records,
        )
        plugin_results.append(plugin_result)
        if active_plugin is not None:
            contributions.append(
                RuntimeContribution(
                    plugin_result=plugin_result,
                    active_plugin=active_plugin,
                    provider_descriptors=provider_descriptors,
                    provider_handlers=provider_handlers,
                    provider_contract_sidecars=plugin_result.provider_contract_sidecars,
                    model_inference_authorities=model_inference_authorities,
                    model_inference_downstream_requirements=(
                        model_inference_downstream_requirements
                    ),
                    app_lifecycle_hook_descriptors=app_lifecycle_hook_descriptors,
                    app_lifecycle_hook_handlers=app_lifecycle_hook_handlers,
                    agent_run_model_requirements=agent_run_model_requirements,
                    model_embedding_authorities=model_embedding_authorities,
                    model_provider_option_resolvers=model_provider_option_resolvers,
                    model_provider_account_catalog_resolvers=(
                        plugin_result.model_provider_account_catalog_resolvers
                    ),
                    memory_active_generation_pin_resolvers=(memory_active_generation_pin_resolvers),
                    agent_run_memory_aware_requirements=(agent_run_memory_aware_requirements),
                    computer_provider_runtime_facets=computer_provider_runtime_facets,
                    model_embedding_runtime_artifact_facets=(
                        model_embedding_runtime_artifact_facets
                    ),
                    relevance_provider_runtime_facets=(relevance_provider_runtime_facets),
                    relevance_host_projection_planner_runtime_facets=(
                        plugin_result.relevance_host_projection_planner_runtime_facets
                    ),
                    relevance_projection_worker_runtime_facets=(
                        plugin_result.relevance_projection_worker_runtime_facets
                    ),
                    relevance_authority_local_readiness_runtime_facets=(
                        plugin_result.relevance_authority_local_readiness_runtime_facets
                    ),
                    agent_run_sequential_worker_facets=(
                        plugin_result.agent_run_sequential_worker_facets
                    ),
                )
            )

    (
        plugin_results,
        active_capabilities,
        provider_handlers,
        model_inference_authorities,
        model_inference_downstream_requirements,
        app_lifecycle_hooks,
        app_lifecycle_hook_handlers,
        agent_run_model_requirements,
        provider_contract_sidecars,
        model_embedding_authorities,
        model_provider_option_resolvers,
        memory_active_generation_pin_resolvers,
        agent_run_memory_aware_requirements,
        computer_provider_runtime_facets,
        model_embedding_runtime_artifact_facets,
        relevance_provider_runtime_facets,
    ) = publish_runtime_contributions(
        plugin_results=plugin_results,
        active_plugins=active_plugins,
        contributions=contributions,
    )
    report_runtime_loading(
        app_home,
        plugin_results,
        activated_by_plugin_id,
        previous_failures,
        storage_provider=storage_provider,
        expected_history=publication_history,
    )
    loaded_plugin_ids = {
        result.plugin_id
        for result in plugin_results
        if result.state == PluginRuntimeLoadState.LOADED
    }
    model_provider_account_catalog_resolvers = tuple(
        resolver
        for contribution in contributions
        if contribution.plugin_result.plugin_id in loaded_plugin_ids
        for resolver in contribution.model_provider_account_catalog_resolvers
    )
    agent_tool_authorities = tuple(
        authority
        for result in plugin_results
        if result.plugin_id in loaded_plugin_ids
        for authority in result.agent_tool_authorities
    )
    agent_tool_provider_option_resolvers = tuple(
        resolver
        for result in plugin_results
        if result.plugin_id in loaded_plugin_ids
        for resolver in result.agent_tool_provider_option_resolvers
    )
    domain_record_external_authorities = tuple(
        authority
        for result in plugin_results
        if result.plugin_id in loaded_plugin_ids
        for authority in result.domain_record_external_authorities
    )

    return PluginRuntimeLoadingResult(
        _publication_metadata=publication_metadata,
        plugin_results=tuple(plugin_results),
        active_capabilities=active_capabilities,
        activated_manifest_digests=tuple(_release_identity(plugin) for plugin in activated_plugins),
        # Bounded loading selects executable participants. Inventory also needs
        # the exact activations whose manifests require no executable at all.
        _declarations_for_inspection=tuple(
            _release_identity(plugin)
            for plugin in activation_namespace
            if plugin.plugin_id not in activated_by_plugin_id
            and plugin.manifest.entrypoints.get("python") is None
        ),
        provider_handlers=provider_handlers,
        provider_contract_sidecars=provider_contract_sidecars,
        model_inference_authorities=model_inference_authorities,
        model_embedding_authorities=model_embedding_authorities,
        agent_tool_authorities=agent_tool_authorities,
        function_tool_contributions=tuple(
            item
            for result in plugin_results
            if result.plugin_id in loaded_plugin_ids
            for item in result._function_tool_contributions
        ),
        authorization_profiles=tuple(
            item
            for result in plugin_results
            if result.plugin_id in loaded_plugin_ids
            for item in result._authorization_profiles
        ),
        authorization_metadata_adapters=tuple(
            item
            for result in plugin_results
            if result.plugin_id in loaded_plugin_ids
            for item in result._authorization_metadata_adapters
        ),
        authorization_resources=tuple(
            item
            for result in plugin_results
            if result.plugin_id in loaded_plugin_ids
            for item in result._authorization_resources
        ),
        domain_record_external_authorities=domain_record_external_authorities,
        agent_tool_provider_option_resolvers=agent_tool_provider_option_resolvers,
        model_provider_option_resolvers=model_provider_option_resolvers,
        model_provider_account_catalog_resolvers=(model_provider_account_catalog_resolvers),
        model_inference_downstream_requirements=model_inference_downstream_requirements,
        agent_run_model_requirements=agent_run_model_requirements,
        app_lifecycle_hooks=app_lifecycle_hooks,
        app_lifecycle_hook_handlers=app_lifecycle_hook_handlers,
        source_error_count=len(discovery.errors),
        source_conflict_count=len(discovery.conflicts),
        lifecycle_error=lifecycle_error,
        activation_error=activation_error,
        memory_active_generation_pin_resolvers=(memory_active_generation_pin_resolvers),
        agent_run_memory_aware_requirements=agent_run_memory_aware_requirements,
        computer_provider_runtime_facets=computer_provider_runtime_facets,
        model_embedding_runtime_artifact_facets=(model_embedding_runtime_artifact_facets),
        relevance_provider_runtime_facets=relevance_provider_runtime_facets,
        relevance_host_projection_planner_runtime_facets=tuple(
            facet
            for result in plugin_results
            for facet in result.relevance_host_projection_planner_runtime_facets
        ),
        relevance_projection_worker_runtime_facets=tuple(
            facet
            for result in plugin_results
            for facet in result.relevance_projection_worker_runtime_facets
        ),
        relevance_authority_local_readiness_runtime_facets=tuple(
            facet
            for result in plugin_results
            for facet in result.relevance_authority_local_readiness_runtime_facets
        ),
        agent_run_sequential_worker_facets=tuple(
            facet
            for result in plugin_results
            for facet in result.agent_run_sequential_worker_facets
        ),
    )


def _release_identity(activated: ActivatedPluginManifest) -> ActivatedPluginManifestDigest:
    return ActivatedPluginManifestDigest(
        plugin_id=activated.plugin_id,
        manifest_digest=activated.manifest_digest,
        runtime_artifact_revision=activated.runtime_artifact_revision,
    )


def _included_plugin_ids(plugin_ids: Iterable[str] | None) -> frozenset[str] | None:
    if plugin_ids is None:
        return None
    if isinstance(plugin_ids, str | bytes):
        raise ValueError("included plugin ids are invalid.")
    values = tuple(plugin_ids)
    return frozenset(validate_runtime_artifact_plugin_id(plugin_id) for plugin_id in values)


def load_runtime_contribution(
    activated: ActivatedPluginManifest,
    *,
    app_home: Path | None = None,
    source_records: Iterable[SourcePluginRecord] = (),
) -> tuple[
    PluginRuntimeLoadResult,
    ActivePluginDescriptor | None,
    tuple[ActiveCapabilityProviderDescriptor, ...],
    tuple[ProviderHandlerReference, ...],
    tuple[ModelInferenceProviderAuthorityDescriptor, ...],
    tuple[ModelInferenceDownstreamProviderRequirementDescriptor, ...],
    tuple[AppLifecycleHookDescriptor, ...],
    tuple[AppLifecycleHookHandlerReference, ...],
    tuple[AgentRunModelRequirementDescriptor, ...],
    tuple[ModelEmbeddingProviderAuthorityDescriptor, ...],
    tuple[ModelProviderOptionsResolverReference, ...],
    tuple[MemoryActiveGenerationPinResolverReference, ...],
    tuple[AgentRunMemoryAwareRuntimeRequirementDescriptor, ...],
    tuple[ComputerProviderRuntimeFacet, ...],
    tuple[ModelEmbeddingProviderRuntimeArtifactFacet, ...],
    tuple[RelevanceProviderRuntimeFacet, ...],
]:
    entrypoint = activated.manifest.entrypoints.get("python")
    if entrypoint is None:
        return _empty_runtime_contribution(
            PluginRuntimeLoadResult.no_runtime_entrypoint(activated.plugin_id)
        )

    runtime_manifest_path = activated.manifest_path
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot | None = None
    if activated.runtime_artifact_revision is not None:
        try:
            if app_home is None:
                raise ValueError("runtime artifact loading requires an explicit app home.")
            staged = snapshot_plugin_runtime_artifact_stage(
                app_home=app_home,
                plugin_id=activated.plugin_id,
                runtime_artifact_revision=activated.runtime_artifact_revision,
            )
            runtime_artifact_snapshot = staged
            if tuple(artifact.path for artifact in staged.artifacts) != (
                activated.manifest.runtime_artifacts
            ):
                raise PluginRuntimeArtifactError(
                    "runtime artifact stage does not match the activated artifact set."
                )
        except (PluginRuntimeArtifactError, ValueError) as exc:
            return _empty_runtime_contribution(
                PluginRuntimeLoadResult(
                    plugin_id=activated.plugin_id,
                    state=PluginRuntimeLoadState.FAILED_IMPORT,
                    detail=str(exc),
                )
            )
        runtime_manifest_path = str(staged.root_path / "plugin.json")

    context = RuntimeRegistrationContext(plugin_id=activated.plugin_id)
    runtime_import_provenance: _RuntimeArtifactImportProvenance | None = None
    try:
        if runtime_artifact_snapshot is None:
            runtime_import_provenance = run_runtime_entrypoint(
                entrypoint,
                manifest_path=runtime_manifest_path,
                context=context,
            )
        else:
            runtime_import_provenance = run_runtime_entrypoint(
                entrypoint,
                manifest_path=runtime_manifest_path,
                context=context,
                runtime_artifact_snapshot=runtime_artifact_snapshot,
            )
    except RuntimeEntrypointImportError as exc:
        return _empty_runtime_contribution(
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_IMPORT,
                detail=str(exc),
            )
        )
    except RuntimeRegistrationValidationError:
        return _empty_runtime_contribution(
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                detail="python runtime registration failed validation.",
            )
        )
    except RuntimeEntrypointExecutionError:
        return _empty_runtime_contribution(
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_ENTRYPOINT,
                detail="python runtime entrypoint failed.",
            )
        )
    except RuntimeProviderValidationError as exc:
        return _empty_runtime_contribution(
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                detail=str(exc),
            )
        )
    except (
        AgentRunContractValidationError,
        AgentRunMemoryAwareContractValidationError,
        CapabilityRegistrationError,
        ModelInferenceCompositeValidationError,
        ProviderContractSidecarValidationError,
    ) as exc:
        return _empty_runtime_contribution(
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                detail=str(exc),
            )
        )
    except Exception:
        return _empty_runtime_contribution(
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_ENTRYPOINT,
                detail="python runtime entrypoint failed.",
            )
        )

    if activated.runtime_artifact_revision is not None:
        try:
            if app_home is None:
                raise PluginRuntimeArtifactError(
                    "runtime artifact loading requires an explicit app home."
                )
            verified_after_entrypoint = verify_plugin_runtime_artifact_stage(
                app_home=app_home,
                plugin_id=activated.plugin_id,
                runtime_artifact_revision=activated.runtime_artifact_revision,
            )
            if tuple(artifact.path for artifact in verified_after_entrypoint.artifacts) != (
                activated.manifest.runtime_artifacts
            ):
                raise PluginRuntimeArtifactError(
                    "runtime artifact stage does not match the activated artifact set."
                )
        except PluginRuntimeArtifactError as exc:
            return _empty_runtime_contribution(
                PluginRuntimeLoadResult(
                    plugin_id=activated.plugin_id,
                    state=PluginRuntimeLoadState.FAILED_IMPORT,
                    detail=str(exc),
                )
            )

    return materialize_runtime_contribution(
        activated,
        context=context,
        entrypoint=entrypoint,
        runtime_manifest_path=runtime_manifest_path,
        runtime_artifact_snapshot=runtime_artifact_snapshot,
        runtime_import_provenance=runtime_import_provenance,
        source_records=source_records,
    )


def _empty_runtime_contribution(
    result: PluginRuntimeLoadResult,
) -> tuple[
    PluginRuntimeLoadResult,
    None,
    tuple[()],
    tuple[()],
    tuple[()],
    tuple[()],
    tuple[()],
    tuple[()],
    tuple[()],
    tuple[()],
    tuple[()],
    tuple[()],
    tuple[()],
    tuple[()],
    tuple[()],
    tuple[()],
]:
    return (
        result,
        None,
        (),
        (),
        (),
        (),
        (),
        (),
        (),
        (),
        (),
        (),
        (),
        (),
        (),
        (),
    )

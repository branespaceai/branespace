from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.runtime.plugin_runtime_artifacts import (
    PluginRuntimeArtifactError,
    PluginRuntimeArtifactSnapshot,
    snapshot_plugin_runtime_artifact_stage,
    verify_plugin_runtime_artifact_stage,
)
from branespace.app.runtime.plugin_runtime_snapshot_imports import (
    RuntimeArtifactImportProvenance as _RuntimeArtifactImportProvenance,
)
from branespace.app.runtime.plugin_sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.services.plugin_management.lifecycle.queries import (
    activation_statuses_for_home,
    lifecycle_records_for_home,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.agent_run_contracts import (
    AgentRunModelRequirementDescriptor,
)
from branespace.kernel.domain.agents.agent_run_primitives import (
    AgentRunContractValidationError,
)
from branespace.kernel.domain.agents.memory_aware_primitives import (
    AgentRunMemoryAwareContractValidationError,
)
from branespace.kernel.domain.agents.memory_aware_requirements import (
    AgentRunMemoryAwareRuntimeRequirementDescriptor,
)
from branespace.kernel.domain.models.model_inference_composites import (
    ModelInferenceCompositeValidationError,
    ModelInferenceDownstreamProviderRequirementDescriptor,
)
from branespace.kernel.services.capabilities.provider_contracts import (
    ProviderContractSidecarValidationError,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActivePluginDescriptor,
    CapabilityRegistrationError,
)
from branespace.kernel.services.plugins.activated_contracts import (
    ActivatedPluginManifest,
    currently_activated_plugin_manifests,
)
from branespace.kernel.services.plugins.source_catalog import SourcePluginRecord

from .commands import (
    RuntimeEntrypointExecutionError,
    RuntimeEntrypointImportError,
    RuntimeProviderValidationError,
    RuntimeRegistrationValidationError,
    run_runtime_entrypoint,
)
from .computer_facets import ComputerProviderRuntimeFacet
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
from .lifecycle import AppLifecycleHookHandlerReference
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
) -> PluginRuntimeInspectionResult:
    source_roots = tuple(plugin_source_roots)
    return runtime_inspection_from_loading_result(
        load_plugin_runtime_providers(
            home=home,
            plugin_source_roots=source_roots,
        ),
        source_roots=source_roots,
    )


def load_plugin_runtime_providers(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
) -> PluginRuntimeLoadingResult:
    app_home = resolve_home(home)
    source_roots = tuple(plugin_source_roots)
    discovery = discover_source_plugins(source_roots)
    lifecycle_records, lifecycle_error = lifecycle_records_for_home(app_home)
    activation_statuses, activation_error = activation_statuses_for_home(app_home)
    activation_candidates = discover_activation_manifest_candidates(discovery)

    if lifecycle_error is None and activation_error is None:
        activated_plugins = currently_activated_plugin_manifests(
            lifecycle_records=lifecycle_records,
            activation_candidates=activation_candidates,
            activation_statuses=activation_statuses,
        )
    else:
        activated_plugins = ()

    active_plugins = tuple(
        active_plugin_descriptor_from_activated_manifest(activated)
        for activated in activated_plugins
    )
    activated_by_plugin_id = {record.plugin_id: record for record in activated_plugins}
    plugin_results: list[PluginRuntimeLoadResult] = []
    contributions: list[RuntimeContribution] = []

    for source_record in discovery.records:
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
                    memory_active_generation_pin_resolvers=(memory_active_generation_pin_resolvers),
                    agent_run_memory_aware_requirements=(agent_run_memory_aware_requirements),
                    computer_provider_runtime_facets=computer_provider_runtime_facets,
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
    ) = publish_runtime_contributions(
        plugin_results=plugin_results,
        active_plugins=active_plugins,
        contributions=contributions,
    )

    return PluginRuntimeLoadingResult(
        plugin_results=tuple(plugin_results),
        active_capabilities=active_capabilities,
        activated_manifest_digests=tuple(
            sorted(
                (
                    ActivatedPluginManifestDigest(
                        plugin_id=activated.plugin_id,
                        manifest_digest=activated.manifest_digest,
                        runtime_artifact_revision=activated.runtime_artifact_revision,
                    )
                    for activated in activated_plugins
                ),
                key=lambda identity: identity.plugin_id,
            )
        ),
        provider_handlers=provider_handlers,
        provider_contract_sidecars=provider_contract_sidecars,
        model_inference_authorities=model_inference_authorities,
        model_embedding_authorities=model_embedding_authorities,
        model_provider_option_resolvers=model_provider_option_resolvers,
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
    )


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
]:
    entrypoint = activated.manifest.entrypoints.get("python")
    if entrypoint is None:
        return (
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.SKIPPED_NO_RUNTIME_ENTRYPOINT,
                detail="activated plugin has no python runtime entrypoint",
            ),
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
            return (
                PluginRuntimeLoadResult(
                    plugin_id=activated.plugin_id,
                    state=PluginRuntimeLoadState.FAILED_IMPORT,
                    detail=str(exc),
                ),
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
        return (
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_IMPORT,
                detail=str(exc),
            ),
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
        )
    except RuntimeRegistrationValidationError:
        return (
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                detail="python runtime registration failed validation.",
            ),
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
        )
    except RuntimeEntrypointExecutionError:
        return (
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_ENTRYPOINT,
                detail="python runtime entrypoint failed.",
            ),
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
        )
    except RuntimeProviderValidationError as exc:
        return (
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                detail=str(exc),
            ),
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
        )
    except (
        AgentRunContractValidationError,
        AgentRunMemoryAwareContractValidationError,
        CapabilityRegistrationError,
        ModelInferenceCompositeValidationError,
        ProviderContractSidecarValidationError,
    ) as exc:
        return (
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                detail=str(exc),
            ),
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
        )
    except Exception:
        return (
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_ENTRYPOINT,
                detail="python runtime entrypoint failed.",
            ),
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
            return (
                PluginRuntimeLoadResult(
                    plugin_id=activated.plugin_id,
                    state=PluginRuntimeLoadState.FAILED_IMPORT,
                    detail=str(exc),
                ),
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

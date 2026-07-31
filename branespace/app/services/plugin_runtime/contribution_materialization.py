from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace

from branespace.app.runtime.plugin_runtime_artifacts import PluginRuntimeArtifactSnapshot
from branespace.app.runtime.plugin_runtime_snapshot_imports import (
    RuntimeArtifactImportProvenance as _RuntimeArtifactImportProvenance,
)
from branespace.kernel.domain.agents.agent_run_contracts import (
    AgentRunModelRequirementDescriptor,
)
from branespace.kernel.domain.agents.memory_aware_requirements import (
    AgentRunMemoryAwareRuntimeRequirementDescriptor,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_inference_composites import (
    ModelInferenceDownstreamProviderRequirementDescriptor,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActivePluginDescriptor,
)
from branespace.kernel.services.plugins.activated_contracts import ActivatedPluginManifest
from branespace.kernel.services.plugins.source_catalog import SourcePluginRecord

from .commands import (
    retained_computer_resource_resolver_with_runtime_import_scope,
    retained_handler_with_runtime_import_scope,
    retained_memory_active_generation_pin_resolver_with_runtime_import_scope,
    retained_model_provider_options_resolver_with_runtime_import_scope,
    runtime_handler_origin_error,
    typed_model_embedding_contributions_from_context,
    typed_model_inference_authorities_from_context,
    validate_model_inference_composite_authority_contract,
)
from .computer_facets import (
    ComputerProviderRuntimeFacet,
    ComputerProviderRuntimeFacetValidationError,
    ComputerResourceResolverReference,
    materialize_computer_provider_runtime_facets,
)
from .contribution_publication import (
    provider_contract_sidecars_for as provider_contract_sidecars_for,
)
from .contribution_publication import (
    validate_memory_active_generation_pin_runtime_contract as validate_memory_active_generation_pin_runtime_contract,
)
from .contribution_publication import (
    validate_model_embedding_runtime_contract as validate_model_embedding_runtime_contract,
)
from .contribution_publication import (
    validate_providers_against_activated_contracts as validate_providers_against_activated_contracts,
)
from .dtos import (
    AppLifecycleHookDescriptor,
    MemoryActiveGenerationPinResolverReference,
    ModelEmbeddingProviderAuthorityDescriptor,
    ModelInferenceProviderAuthorityDescriptor,
    ModelProviderOptionsResolverReference,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    ProviderHandlerReference,
)
from .facet_normalization import (
    typed_app_lifecycle_contributions_from_context,
    typed_computer_resource_resolvers_from_context,
    typed_memory_active_generation_pin_resolvers_from_context,
)
from .lifecycle import AppLifecycleHookHandlerReference
from .registration import RuntimeRegistrationContext as RuntimeRegistrationContext
from .registration import (
    typed_provider_contract_claims_from_context as typed_provider_contract_claims_from_context,
)
from .registration import (
    typed_provider_descriptors_from_context as typed_provider_descriptors_from_context,
)
from .registration import (
    typed_provider_handlers_from_context as typed_provider_handlers_from_context,
)
from .requirement_normalization import (
    typed_agent_run_memory_aware_requirements_from_context as typed_agent_run_memory_aware_requirements_from_context,
)
from .requirement_normalization import (
    typed_agent_run_model_requirements_from_context as typed_agent_run_model_requirements_from_context,
)
from .requirement_normalization import (
    typed_model_inference_downstream_requirements_from_context,
    validate_agent_run_model_requirements_against_activated_contract,
    validate_model_inference_downstream_requirements_against_activated_contract,
)


def materialize_runtime_contribution(
    activated: ActivatedPluginManifest,
    *,
    context: RuntimeRegistrationContext,
    entrypoint: str,
    runtime_manifest_path: str,
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot | None,
    runtime_import_provenance: _RuntimeArtifactImportProvenance | None,
    source_records: Iterable[SourcePluginRecord],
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
    provider_descriptors, staged_descriptor_error = typed_provider_descriptors_from_context(context)
    if staged_descriptor_error is not None:
        return (
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                detail=staged_descriptor_error,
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
    provider_handlers, staged_handler_error = typed_provider_handlers_from_context(context)
    if staged_handler_error is not None:
        return (
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                detail=staged_handler_error,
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

    computer_resource_resolvers, staged_computer_resolver_error = (
        typed_computer_resource_resolvers_from_context(
            context,
            providers=provider_descriptors,
        )
    )
    if staged_computer_resolver_error is not None:
        return (
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                detail=staged_computer_resolver_error,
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

    (
        memory_active_generation_pin_resolvers,
        staged_memory_pin_resolver_error,
    ) = typed_memory_active_generation_pin_resolvers_from_context(
        context,
        providers=provider_descriptors,
        handlers=provider_handlers,
    )
    if staged_memory_pin_resolver_error is not None:
        return (
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                detail=staged_memory_pin_resolver_error,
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

    (
        model_embedding_authorities,
        model_provider_option_resolvers,
        staged_model_embedding_error,
    ) = typed_model_embedding_contributions_from_context(
        context,
        providers=provider_descriptors,
        handlers=provider_handlers,
    )
    if staged_model_embedding_error is not None:
        return (
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                detail=staged_model_embedding_error,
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

    (
        app_lifecycle_hook_descriptors,
        app_lifecycle_hook_handlers,
        staged_lifecycle_error,
    ) = typed_app_lifecycle_contributions_from_context(
        context,
        plugin_id=activated.plugin_id,
    )
    if staged_lifecycle_error is not None:
        return (
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                detail=staged_lifecycle_error,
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
    handler_origin_error = None
    if activated.runtime_artifact_revision is not None:
        if runtime_import_provenance is None:
            handler_origin_error = "runtime handler provenance is unavailable."
        else:
            handler_origin_error = runtime_handler_origin_error(
                provider_handlers=provider_handlers,
                lifecycle_handlers=app_lifecycle_hook_handlers,
                model_provider_option_resolvers=model_provider_option_resolvers,
                memory_active_generation_pin_resolvers=(memory_active_generation_pin_resolvers),
                computer_resource_resolvers=computer_resource_resolvers,
                provenance=runtime_import_provenance,
            )
    if handler_origin_error is not None:
        return (
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                detail=handler_origin_error,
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

    entrypoint_module_name = entrypoint.partition(":")[0]
    computer_execution_handlers = tuple(
        handler
        for handler in provider_handlers
        if handler.capability_name == COMPUTER_EXECUTE_CAPABILITY_NAME
    )
    provider_handlers = tuple(
        replace(
            handler,
            handler=retained_handler_with_runtime_import_scope(
                handler.handler,
                module_name=entrypoint_module_name,
                manifest_path=runtime_manifest_path,
                runtime_artifact_snapshot=runtime_artifact_snapshot,
            ),
        )
        for handler in provider_handlers
        if handler.capability_name != COMPUTER_EXECUTE_CAPABILITY_NAME
    )
    app_lifecycle_hook_handlers = tuple(
        replace(
            handler,
            handler=retained_handler_with_runtime_import_scope(
                handler.handler,
                module_name=entrypoint_module_name,
                manifest_path=runtime_manifest_path,
                runtime_artifact_snapshot=runtime_artifact_snapshot,
            ),
        )
        for handler in app_lifecycle_hook_handlers
    )
    model_provider_option_resolvers = tuple(
        replace(
            resolver,
            resolver=retained_model_provider_options_resolver_with_runtime_import_scope(
                resolver.resolver,
                module_name=entrypoint_module_name,
                manifest_path=runtime_manifest_path,
                runtime_artifact_snapshot=runtime_artifact_snapshot,
            ),
        )
        for resolver in model_provider_option_resolvers
    )
    memory_active_generation_pin_resolvers = tuple(
        replace(
            resolver,
            resolver=retained_memory_active_generation_pin_resolver_with_runtime_import_scope(
                resolver.resolver,
                module_name=entrypoint_module_name,
                manifest_path=runtime_manifest_path,
                runtime_artifact_snapshot=runtime_artifact_snapshot,
            ),
        )
        for resolver in memory_active_generation_pin_resolvers
    )
    computer_resource_resolvers = tuple(
        ComputerResourceResolverReference(
            provider_id=resolver.provider_id,
            provider_plugin_id=resolver.provider_plugin_id,
            capability_name=resolver.capability_name,
            resolver=retained_computer_resource_resolver_with_runtime_import_scope(
                resolver.resolver,
                module_name=entrypoint_module_name,
                manifest_path=runtime_manifest_path,
                runtime_artifact_snapshot=runtime_artifact_snapshot,
            ),
        )
        for resolver in computer_resource_resolvers
    )

    provider_contract_claims, staged_contract_claim_error = (
        typed_provider_contract_claims_from_context(context)
    )
    if staged_contract_claim_error is not None:
        return (
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                detail=staged_contract_claim_error,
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

    agent_run_model_requirements, staged_agent_requirement_error = (
        typed_agent_run_model_requirements_from_context(
            context,
            providers=provider_descriptors,
            handlers=provider_handlers,
        )
    )
    if staged_agent_requirement_error is not None:
        return (
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                detail=staged_agent_requirement_error,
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

    (
        agent_run_memory_aware_requirements,
        staged_memory_aware_requirement_error,
    ) = typed_agent_run_memory_aware_requirements_from_context(
        context,
        providers=provider_descriptors,
        handlers=provider_handlers,
    )
    if staged_memory_aware_requirement_error is not None:
        return (
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                detail=staged_memory_aware_requirement_error,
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

    model_inference_authorities, staged_authority_error = (
        typed_model_inference_authorities_from_context(
            context,
            providers=provider_descriptors,
        )
    )
    if staged_authority_error is not None:
        return (
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                detail=staged_authority_error,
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

    (
        model_inference_downstream_requirements,
        staged_downstream_requirement_error,
    ) = typed_model_inference_downstream_requirements_from_context(
        context,
        providers=provider_descriptors,
        handlers=provider_handlers,
    )
    if staged_downstream_requirement_error is not None:
        return (
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                detail=staged_downstream_requirement_error,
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

    validation_error = validate_providers_against_activated_contracts(
        activated,
        provider_descriptors,
    )
    if validation_error is None:
        validation_error = validate_agent_run_model_requirements_against_activated_contract(
            activated,
            providers=provider_descriptors,
            handlers=provider_handlers,
            requirements=agent_run_model_requirements,
            memory_aware_requirements=agent_run_memory_aware_requirements,
        )
    if validation_error is None:
        validation_error = (
            validate_model_inference_downstream_requirements_against_activated_contract(
                activated,
                providers=provider_descriptors,
                requirements=model_inference_downstream_requirements,
            )
        )
    if validation_error is None:
        validation_error = validate_model_inference_composite_authority_contract(
            authorities=model_inference_authorities,
            requirements=model_inference_downstream_requirements,
        )
    if validation_error is not None:
        return (
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                detail=validation_error,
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

    provider_contract_sidecars, sidecar_error = provider_contract_sidecars_for(
        activated,
        claims=provider_contract_claims,
        providers=provider_descriptors,
        source_records=source_records,
    )
    if sidecar_error is not None:
        return (
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                detail=sidecar_error,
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

    model_embedding_contract_error = validate_model_embedding_runtime_contract(
        activated,
        providers=provider_descriptors,
        authorities=model_embedding_authorities,
        option_resolvers=model_provider_option_resolvers,
        sidecars=provider_contract_sidecars,
    )
    if model_embedding_contract_error is not None:
        return (
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                detail=model_embedding_contract_error,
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

    memory_pin_contract_error = validate_memory_active_generation_pin_runtime_contract(
        activated,
        providers=provider_descriptors,
        resolvers=memory_active_generation_pin_resolvers,
        sidecars=provider_contract_sidecars,
    )
    if memory_pin_contract_error is not None:
        return (
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                detail=memory_pin_contract_error,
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

    try:
        computer_provider_runtime_facets = materialize_computer_provider_runtime_facets(
            activated,
            providers=provider_descriptors,
            handlers=computer_execution_handlers,
            resolvers=computer_resource_resolvers,
            sidecars=provider_contract_sidecars,
            runtime_artifact_snapshot=runtime_artifact_snapshot,
            runtime_entrypoint=entrypoint,
        )
    except ComputerProviderRuntimeFacetValidationError as exc:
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

    active_plugin = ActivePluginDescriptor(
        plugin_id=activated.plugin_id,
        required_capabilities=activated.manifest.capabilities.requires,
    )
    return (
        PluginRuntimeLoadResult(
            plugin_id=activated.plugin_id,
            state=PluginRuntimeLoadState.LOADED,
            detail="runtime loaded",
            provider_ids=tuple(sorted(provider.provider_id for provider in provider_descriptors)),
            provider_handler_ids=tuple(
                sorted(
                    (
                        *(handler.provider_id for handler in provider_handlers),
                        *(
                            facet.handler_registration.provider_id
                            for facet in computer_provider_runtime_facets
                            if facet.handler_registration is not None
                        ),
                    )
                )
            ),
            provider_contract_sidecars=provider_contract_sidecars,
        ),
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
    )

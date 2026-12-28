from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import replace
from typing import Any

from branespace.app.runtime.plugins.artifacts import PluginRuntimeArtifactSnapshot
from branespace.app.runtime.plugins.snapshot_imports import (
    RuntimeArtifactImportProvenance as _RuntimeArtifactImportProvenance,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_requirements import (
    AgentRunMemoryAwareRuntimeRequirementDescriptor,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunModelRequirementDescriptor,
)
from branespace.kernel.domain.computer.resources.artifact_acquisition import (
    COMPUTER_ARTIFACT_ACQUISITION_CAPABILITY_NAME,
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
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)
from branespace.kernel.services.extensions.plugins.source_catalog import SourcePluginRecord

from ..facets.agent_tool_facets import (
    materialize_function_tool_contributions,
    typed_agent_tool_contributions_from_context,
    validate_agent_tool_runtime_facets,
)
from ..facets.authorization_metadata import materialize_authorization_metadata_adapters
from ..facets.authorization_profiles import materialize_authorization_profiles
from ..facets.authorization_resources import materialize_authorization_resources
from ..facets.computer_facets import (
    ComputerProviderRuntimeFacet,
    ComputerProviderRuntimeFacetValidationError,
    ComputerResourceResolverReference,
    materialize_computer_provider_runtime_facets,
)
from ..facets.domain_record_facets import (
    typed_domain_record_external_authorities_from_context,
    validate_domain_record_external_authority_runtime_contract,
)
from ..facets.model_embedding_artifact_facets import (
    ModelEmbeddingProviderRuntimeArtifactFacet,
    ModelEmbeddingProviderRuntimeArtifactFacetValidationError,
    materialize_model_embedding_provider_runtime_artifact_facets,
)
from ..facets.relevance_authority_local_readiness_facets import (
    RelevanceAuthorityLocalReadinessFacetValidationError,
    materialize_relevance_authority_local_readiness_runtime_facets,
    typed_relevance_authority_local_readiness_declarations_from_context,
)
from ..facets.relevance_projection_planner_facets import (
    RelevanceHostProjectionPlannerFacetValidationError,
    materialize_relevance_host_projection_planner_runtime_facets,
    typed_relevance_host_projection_planner_declarations_from_context,
)
from ..facets.relevance_projection_worker_facets import (
    RelevanceProjectionWorkerFacetValidationError,
    materialize_relevance_projection_worker_runtime_facets,
    typed_relevance_projection_worker_declarations_from_context,
)
from ..facets.relevance_provider_facets import (
    RelevanceProviderRuntimeFacet,
    RelevanceProviderRuntimeFacetValidationError,
    materialize_relevance_provider_runtime_facets,
    typed_relevance_provider_runtime_declarations_from_context,
)
from ..facets.requirement_normalization import (
    AgentRunSequentialWorkerFacetValidationError,
    materialize_agent_run_sequential_worker_facets,
    typed_agent_run_sequential_worker_declarations_from_context,
    typed_model_inference_downstream_requirements_from_context,
    validate_agent_run_model_requirements_against_activated_contract,
    validate_model_inference_downstream_requirements_against_activated_contract,
)
from ..facets.requirement_normalization import (
    typed_agent_run_memory_aware_requirements_from_context as typed_agent_run_memory_aware_requirements_from_context,
)
from ..facets.requirement_normalization import (
    typed_agent_run_model_requirements_from_context as typed_agent_run_model_requirements_from_context,
)
from ..mounted.lifecycle import AppLifecycleHookHandlerReference
from .commands import (
    retained_computer_resource_resolver_with_runtime_import_scope,
    retained_handler_with_runtime_import_scope,
    retained_memory_active_generation_pin_resolver_with_runtime_import_scope,
    retained_model_provider_account_catalog_resolver_with_runtime_import_scope,
    retained_model_provider_options_resolver_with_runtime_import_scope,
    runtime_handler_origin_error,
    typed_model_embedding_contributions_from_context,
    typed_model_inference_authorities_from_context,
    typed_model_provider_account_catalog_resolvers_from_context,
    validate_model_inference_composite_authority_contract,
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
from .provider_registration_views import (
    staged_construction_operator_validation_error,
)
from .provider_registration_views import (
    typed_provider_contract_claims_from_context as typed_provider_contract_claims_from_context,
)
from .provider_registration_views import (
    typed_provider_descriptors_from_context as typed_provider_descriptors_from_context,
)
from .provider_registration_views import (
    typed_provider_handlers_from_context as typed_provider_handlers_from_context,
)
from .registration import RuntimeRegistrationContext as RuntimeRegistrationContext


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
    tuple[ModelEmbeddingProviderRuntimeArtifactFacet, ...],
    tuple[RelevanceProviderRuntimeFacet, ...],
]:
    runtime_snapshot_error = _runtime_artifact_snapshot_validation_error(
        activated,
        runtime_artifact_snapshot=runtime_artifact_snapshot,
    )
    if runtime_snapshot_error is not None:
        return _failed_runtime_contribution(activated.plugin_id, runtime_snapshot_error)
    provider_descriptors, error = typed_provider_descriptors_from_context(context)
    if error is not None:
        return _failed_runtime_contribution(activated.plugin_id, error)
    provider_handlers, error = typed_provider_handlers_from_context(context)
    if error is not None:
        return _failed_runtime_contribution(activated.plugin_id, error)
    relevance_provider_runtime_declarations, error = (
        typed_relevance_provider_runtime_declarations_from_context(context)
    )
    if error is not None:
        return _failed_runtime_contribution(activated.plugin_id, error)
    relevance_projection_worker_declarations, error = (
        typed_relevance_projection_worker_declarations_from_context(
            context,
            relevance_declarations=relevance_provider_runtime_declarations,
        )
    )
    if error is not None:
        return _failed_runtime_contribution(activated.plugin_id, error)
    relevance_host_projection_planner_declarations, error = (
        typed_relevance_host_projection_planner_declarations_from_context(
            context,
            relevance_declarations=relevance_provider_runtime_declarations,
            worker_declarations=relevance_projection_worker_declarations,
        )
    )
    if error is not None:
        return _failed_runtime_contribution(activated.plugin_id, error)
    relevance_authority_local_readiness_declarations, error = (
        typed_relevance_authority_local_readiness_declarations_from_context(
            context,
            relevance_declarations=relevance_provider_runtime_declarations,
        )
    )
    if error is not None:
        return _failed_runtime_contribution(activated.plugin_id, error)
    domain_record_external_authorities, error = (
        typed_domain_record_external_authorities_from_context(context)
    )
    if error is not None:
        return _failed_runtime_contribution(activated.plugin_id, error)
    agent_tool_authorities, agent_tool_provider_option_resolvers, error = (
        typed_agent_tool_contributions_from_context(
            context,
            providers=provider_descriptors,
            handlers=provider_handlers,
        )
    )
    if error is not None:
        return _failed_runtime_contribution(activated.plugin_id, error)
    provider_contract_claims, error = typed_provider_contract_claims_from_context(context)
    if error is not None:
        return _failed_runtime_contribution(activated.plugin_id, error)
    construction_operator_error = staged_construction_operator_validation_error(
        plugin_id=activated.plugin_id,
        providers=provider_descriptors,
        handlers=provider_handlers,
        claims=provider_contract_claims,
    )
    if construction_operator_error is not None:
        return _failed_runtime_contribution(activated.plugin_id, construction_operator_error)

    computer_resource_resolvers, error = typed_computer_resource_resolvers_from_context(
        context,
        providers=provider_descriptors,
    )
    if error is not None:
        return _failed_runtime_contribution(activated.plugin_id, error)

    memory_active_generation_pin_resolvers, error = (
        typed_memory_active_generation_pin_resolvers_from_context(
            context,
            providers=provider_descriptors,
            handlers=provider_handlers,
        )
    )
    if error is not None:
        return _failed_runtime_contribution(activated.plugin_id, error)

    model_embedding_authorities, model_provider_option_resolvers, error = (
        typed_model_embedding_contributions_from_context(
            context,
            providers=provider_descriptors,
            handlers=provider_handlers,
        )
    )
    if error is not None:
        return _failed_runtime_contribution(activated.plugin_id, error)

    model_provider_account_catalog_resolvers, error = (
        typed_model_provider_account_catalog_resolvers_from_context(
            context,
            providers=provider_descriptors,
        )
    )
    if error is not None:
        return _failed_runtime_contribution(activated.plugin_id, error)

    app_lifecycle_hook_descriptors, app_lifecycle_hook_handlers, error = (
        typed_app_lifecycle_contributions_from_context(
            context,
            plugin_id=activated.plugin_id,
        )
    )
    if error is not None:
        return _failed_runtime_contribution(activated.plugin_id, error)
    handler_origin_error = None
    if activated.runtime_artifact_revision is not None:
        if runtime_import_provenance is None:
            handler_origin_error = "runtime handler provenance is unavailable."
        else:
            handler_origin_error = runtime_handler_origin_error(
                provider_handlers=provider_handlers,
                lifecycle_handlers=app_lifecycle_hook_handlers,
                model_provider_option_resolvers=model_provider_option_resolvers,
                agent_tool_provider_option_resolvers=(agent_tool_provider_option_resolvers),
                model_provider_account_catalog_resolvers=(model_provider_account_catalog_resolvers),
                memory_active_generation_pin_resolvers=(memory_active_generation_pin_resolvers),
                computer_resource_resolvers=computer_resource_resolvers,
                provenance=runtime_import_provenance,
            )
    if handler_origin_error is not None:
        return _failed_runtime_contribution(activated.plugin_id, handler_origin_error)

    model_embedding_artifact_handlers = provider_handlers
    model_embedding_artifact_option_resolvers = model_provider_option_resolvers
    relevance_artifact_handlers = provider_handlers

    entrypoint_module_name = entrypoint.partition(":")[0]

    def retain(handler: Callable[..., Any]) -> Callable[..., Any]:
        return retained_handler_with_runtime_import_scope(
            handler,
            module_name=entrypoint_module_name,
            manifest_path=runtime_manifest_path,
            runtime_artifact_snapshot=runtime_artifact_snapshot,
        )

    computer_execution_handlers = tuple(
        handler
        for handler in provider_handlers
        if handler.capability_name
        in {COMPUTER_EXECUTE_CAPABILITY_NAME, COMPUTER_ARTIFACT_ACQUISITION_CAPABILITY_NAME}
    )
    provider_handlers = tuple(
        replace(
            handler,
            handler=retain(handler.handler),
            model_request_preparer=(
                None
                if handler.model_request_preparer is None
                else retain(handler.model_request_preparer)
            ),
            _runtime_artifact_snapshot=runtime_artifact_snapshot,
        )
        for handler in provider_handlers
        if handler.capability_name
        not in {COMPUTER_EXECUTE_CAPABILITY_NAME, COMPUTER_ARTIFACT_ACQUISITION_CAPABILITY_NAME}
    )
    app_lifecycle_hook_handlers = tuple(
        replace(handler, handler=retain(handler.handler)) for handler in app_lifecycle_hook_handlers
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
    agent_tool_provider_option_resolvers = tuple(
        replace(
            resolver,
            resolver=retained_model_provider_options_resolver_with_runtime_import_scope(
                resolver.resolver,
                module_name=entrypoint_module_name,
                manifest_path=runtime_manifest_path,
                runtime_artifact_snapshot=runtime_artifact_snapshot,
            ),
        )
        for resolver in agent_tool_provider_option_resolvers
    )
    model_provider_account_catalog_resolvers = tuple(
        replace(
            resolver,
            resolver=retained_model_provider_account_catalog_resolver_with_runtime_import_scope(
                resolver.resolver,
                module_name=entrypoint_module_name,
                manifest_path=runtime_manifest_path,
                runtime_artifact_snapshot=runtime_artifact_snapshot,
            ),
        )
        for resolver in model_provider_account_catalog_resolvers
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

    agent_run_model_requirements, error = typed_agent_run_model_requirements_from_context(
        context,
        providers=provider_descriptors,
        handlers=provider_handlers,
    )
    if error is not None:
        return _failed_runtime_contribution(activated.plugin_id, error)

    agent_run_memory_aware_requirements, error = (
        typed_agent_run_memory_aware_requirements_from_context(
            context,
            providers=provider_descriptors,
            handlers=provider_handlers,
        )
    )
    if error is not None:
        return _failed_runtime_contribution(activated.plugin_id, error)

    sequential_worker_declarations, error = (
        typed_agent_run_sequential_worker_declarations_from_context(
            context,
            providers=provider_descriptors,
            handlers=provider_handlers,
        )
    )
    if error is not None:
        return _failed_runtime_contribution(activated.plugin_id, error)
    try:
        agent_run_sequential_worker_facets = materialize_agent_run_sequential_worker_facets(
            activated,
            providers=provider_descriptors,
            declarations=sequential_worker_declarations,
            runtime_artifact_snapshot=runtime_artifact_snapshot,
            runtime_import_provenance=runtime_import_provenance,
        )
    except AgentRunSequentialWorkerFacetValidationError as exc:
        return _failed_runtime_contribution(activated.plugin_id, str(exc))

    model_inference_authorities, error = typed_model_inference_authorities_from_context(
        context,
        providers=provider_descriptors,
    )
    if error is not None:
        return _failed_runtime_contribution(activated.plugin_id, error)

    model_inference_downstream_requirements, error = (
        typed_model_inference_downstream_requirements_from_context(
            context,
            providers=provider_descriptors,
            handlers=provider_handlers,
        )
    )
    if error is not None:
        return _failed_runtime_contribution(activated.plugin_id, error)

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
            sequential_worker_facets=agent_run_sequential_worker_facets,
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
        return _failed_runtime_contribution(activated.plugin_id, validation_error)

    provider_contract_sidecars, sidecar_error = provider_contract_sidecars_for(
        activated,
        claims=provider_contract_claims,
        providers=provider_descriptors,
        source_records=source_records,
    )
    if sidecar_error is not None:
        return _failed_runtime_contribution(activated.plugin_id, sidecar_error)

    try:
        relevance_provider_runtime_facets = materialize_relevance_provider_runtime_facets(
            activated,
            providers=provider_descriptors,
            handlers=relevance_artifact_handlers,
            sidecars=provider_contract_sidecars,
            declarations=relevance_provider_runtime_declarations,
            runtime_artifact_snapshot=runtime_artifact_snapshot,
            runtime_import_provenance=runtime_import_provenance,
        )
    except RelevanceProviderRuntimeFacetValidationError as exc:
        return _failed_runtime_contribution(activated.plugin_id, str(exc))

    try:
        relevance_host_projection_planner_runtime_facets = (
            materialize_relevance_host_projection_planner_runtime_facets(
                activated,
                provider_facets=relevance_provider_runtime_facets,
                declarations=relevance_host_projection_planner_declarations,
                runtime_artifact_snapshot=runtime_artifact_snapshot,
                runtime_import_provenance=runtime_import_provenance,
                entrypoint_module_name=entrypoint_module_name,
                runtime_manifest_path=runtime_manifest_path,
            )
        )
    except RelevanceHostProjectionPlannerFacetValidationError as exc:
        return _failed_runtime_contribution(activated.plugin_id, str(exc))

    try:
        relevance_projection_worker_runtime_facets = (
            materialize_relevance_projection_worker_runtime_facets(
                activated,
                provider_facets=relevance_provider_runtime_facets,
                declarations=relevance_projection_worker_declarations,
                runtime_artifact_snapshot=runtime_artifact_snapshot,
                runtime_import_provenance=runtime_import_provenance,
                entrypoint_module_name=entrypoint_module_name,
                runtime_manifest_path=runtime_manifest_path,
            )
        )
    except RelevanceProjectionWorkerFacetValidationError as exc:
        return _failed_runtime_contribution(activated.plugin_id, str(exc))

    try:
        relevance_authority_local_readiness_runtime_facets = (
            materialize_relevance_authority_local_readiness_runtime_facets(
                activated,
                provider_facets=relevance_provider_runtime_facets,
                declarations=relevance_authority_local_readiness_declarations,
                runtime_artifact_snapshot=runtime_artifact_snapshot,
                runtime_import_provenance=runtime_import_provenance,
                entrypoint_module_name=entrypoint_module_name,
                runtime_manifest_path=runtime_manifest_path,
            )
        )
    except RelevanceAuthorityLocalReadinessFacetValidationError as exc:
        return _failed_runtime_contribution(activated.plugin_id, str(exc))

    error = validate_domain_record_external_authority_runtime_contract(
        activated,
        providers=provider_descriptors,
        handlers=provider_handlers,
        sidecars=provider_contract_sidecars,
        authorities=domain_record_external_authorities,
    )
    if error is not None:
        return _failed_runtime_contribution(activated.plugin_id, error)

    error = validate_agent_tool_runtime_facets(
        providers=provider_descriptors,
        handlers=provider_handlers,
        sidecars=provider_contract_sidecars,
        authorities=agent_tool_authorities,
        option_resolvers=agent_tool_provider_option_resolvers,
    )
    if error is not None:
        return _failed_runtime_contribution(activated.plugin_id, error)

    error = validate_model_embedding_runtime_contract(
        activated,
        providers=provider_descriptors,
        authorities=model_embedding_authorities,
        option_resolvers=model_provider_option_resolvers,
        sidecars=provider_contract_sidecars,
    )
    if error is not None:
        return _failed_runtime_contribution(activated.plugin_id, error)

    try:
        model_embedding_runtime_artifact_facets = (
            materialize_model_embedding_provider_runtime_artifact_facets(
                activated,
                providers=provider_descriptors,
                handlers=model_embedding_artifact_handlers,
                option_resolvers=model_embedding_artifact_option_resolvers,
                runtime_artifact_snapshot=runtime_artifact_snapshot,
                runtime_import_provenance=runtime_import_provenance,
            )
        )
    except ModelEmbeddingProviderRuntimeArtifactFacetValidationError as exc:
        return _failed_runtime_contribution(activated.plugin_id, str(exc))

    error = validate_memory_active_generation_pin_runtime_contract(
        activated,
        providers=provider_descriptors,
        resolvers=memory_active_generation_pin_resolvers,
        sidecars=provider_contract_sidecars,
    )
    if error is not None:
        return _failed_runtime_contribution(activated.plugin_id, error)

    try:
        computer_provider_runtime_facets = materialize_computer_provider_runtime_facets(
            activated,
            providers=provider_descriptors,
            handlers=computer_execution_handlers,
            resolvers=computer_resource_resolvers,
            sidecars=provider_contract_sidecars,
            runtime_artifact_snapshot=runtime_artifact_snapshot,
            runtime_entrypoint=entrypoint,
            artifact_acquisitions=context.computer_artifact_acquisitions,
        )
    except ComputerProviderRuntimeFacetValidationError as exc:
        return _failed_runtime_contribution(activated.plugin_id, str(exc))

    try:
        function_tool_contributions = materialize_function_tool_contributions(
            activated,
            context=context,
            providers=provider_descriptors,
            handlers=provider_handlers,
            sidecars=provider_contract_sidecars,
        )
    except ValueError:
        return _failed_runtime_contribution(
            activated.plugin_id, "agent tool runtime contribution is invalid."
        )

    try:
        authorization_profiles = materialize_authorization_profiles(activated, context=context)
        authorization_resources = materialize_authorization_resources(
            activated,
            context=context,
            providers=provider_descriptors,
            handlers=provider_handlers,
            sidecars=provider_contract_sidecars,
        )
        authorization_metadata_adapters = materialize_authorization_metadata_adapters(
            activated,
            context=context,
            provenance=runtime_import_provenance,
            retain=lambda normalizer: retain(normalizer),
        )
    except ValueError:
        return _failed_runtime_contribution(
            activated.plugin_id, "authorization runtime contribution is invalid."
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
                    {
                        *(handler.provider_id for handler in provider_handlers),
                        *(
                            facet.handler_registration.provider_id
                            for facet in computer_provider_runtime_facets
                            if facet.handler_registration is not None
                        ),
                        *(
                            facet.handler_registration.provider_id
                            for facet in agent_run_sequential_worker_facets
                        ),
                    }
                )
            ),
            provider_contract_sidecars=provider_contract_sidecars,
            _agent_run_sequential_worker_facets=agent_run_sequential_worker_facets,
            _model_provider_account_catalog_resolvers=(model_provider_account_catalog_resolvers),
            _agent_tool_authorities=agent_tool_authorities,
            _function_tool_contributions=function_tool_contributions,
            _authorization_profiles=authorization_profiles,
            _authorization_metadata_adapters=authorization_metadata_adapters,
            _authorization_resources=authorization_resources,
            _agent_tool_provider_option_resolvers=(agent_tool_provider_option_resolvers),
            _domain_record_external_authorities=domain_record_external_authorities,
            _relevance_provider_runtime_facets=relevance_provider_runtime_facets,
            _relevance_host_projection_planner_runtime_facets=(
                relevance_host_projection_planner_runtime_facets
            ),
            _relevance_projection_worker_runtime_facets=(
                relevance_projection_worker_runtime_facets
            ),
            _relevance_authority_local_readiness_runtime_facets=(
                relevance_authority_local_readiness_runtime_facets
            ),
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
        model_embedding_runtime_artifact_facets,
        relevance_provider_runtime_facets,
    )


def _runtime_artifact_snapshot_validation_error(
    activated: ActivatedPluginManifest,
    *,
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot | None,
) -> str | None:
    """Reject any caller-supplied snapshot that is not the activated generation."""

    expected_revision = activated.runtime_artifact_revision
    if expected_revision is None:
        return (
            None
            if runtime_artifact_snapshot is None
            else "runtime artifact snapshot is unexpected for this activation."
        )
    if type(runtime_artifact_snapshot) is not PluginRuntimeArtifactSnapshot:
        return "runtime artifact snapshot is unavailable for this activation."
    try:
        plugin_id = object.__getattribute__(runtime_artifact_snapshot, "plugin_id")
        revision = object.__getattribute__(
            runtime_artifact_snapshot,
            "runtime_artifact_revision",
        )
        artifacts = object.__getattribute__(runtime_artifact_snapshot, "artifacts")
        contents = object.__getattribute__(runtime_artifact_snapshot, "contents")
        artifact_paths = tuple(object.__getattribute__(item, "path") for item in artifacts)
        content_paths = tuple(path for path, _content in contents)
    except AttributeError, TypeError, ValueError:
        return "runtime artifact snapshot is malformed for this activation."
    if (
        plugin_id != activated.plugin_id
        or revision != expected_revision
        or type(artifacts) is not tuple
        or type(contents) is not tuple
        or artifact_paths != activated.manifest.runtime_artifacts
        or content_paths != artifact_paths
    ):
        return "runtime artifact snapshot does not match this activation."
    return None


_EmptyRuntimeContribution = tuple[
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
]


def _empty_runtime_contribution(
    result: PluginRuntimeLoadResult,
) -> _EmptyRuntimeContribution:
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


def _failed_runtime_contribution(
    plugin_id: str,
    detail: str,
) -> _EmptyRuntimeContribution:
    return _empty_runtime_contribution(
        PluginRuntimeLoadResult(
            plugin_id=plugin_id,
            state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
            detail=detail,
        )
    )

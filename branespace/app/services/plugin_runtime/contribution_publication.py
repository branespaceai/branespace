from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from branespace.kernel.domain.agents.agent_run_contracts import (
    AgentRunModelRequirementDescriptor,
)
from branespace.kernel.domain.agents.agent_run_primitives import AGENT_RUN_CAPABILITY_NAME
from branespace.kernel.domain.agents.memory_aware_requirements import (
    AgentRunMemoryAwareRuntimeRequirementDescriptor,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractReferenceDirection,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_RESOURCE_MAX_MOUNTED_DESCRIPTORS,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_OBSERVE_CONTRACT_DIGEST,
    MEMORY_OBSERVE_CONTRACT_ID,
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_CONTRACT_DIGEST,
    MEMORY_RECALL_CONTRACT_ID,
    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_REVECTORIZE_CAPABILITY_NAME,
    MEMORY_REVECTORIZE_CONTRACT_DIGEST,
    MEMORY_REVECTORIZE_CONTRACT_ID,
    MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_CONTRACT_DIGEST,
    MODEL_EMBED_CONTRACT_ID,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.models.model_inference_composites import (
    ModelInferenceDownstreamProviderRequirementDescriptor,
)
from branespace.kernel.services.capabilities.provider_contracts import (
    ProviderContractClaim,
    ProviderContractSidecarValidationError,
    materialize_provider_contract_sidecars,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
    CapabilityRegistrationError,
)
from branespace.kernel.services.plugins.activated_contracts import ActivatedPluginManifest
from branespace.kernel.services.plugins.capability_contract_catalog import (
    CapabilityContractCatalogError,
    DeclaredCapabilityContractCatalog,
)
from branespace.kernel.services.plugins.source_catalog import SourcePluginRecord

from .computer_facets import ComputerProviderRuntimeFacet
from .dtos import (
    AppLifecycleHookDescriptor,
    MemoryActiveGenerationPinResolverReference,
    ModelEmbeddingProviderAuthorityDescriptor,
    ModelInferenceProviderAuthorityDescriptor,
    ModelProviderAccountCatalogResolverReference,
    ModelProviderOptionsResolverReference,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    ProviderContractSidecarResult,
    ProviderHandlerReference,
)
from .lifecycle import AppLifecycleHookHandlerReference
from .model_embedding_artifact_facets import (
    ModelEmbeddingProviderRuntimeArtifactFacet,
)
from .provider_registration_views import (
    construction_operator_publication_validation_error,
)
from .registration import (
    _MEMORY_ACTIVE_GENERATION_PIN_CAPABILITIES as _MEMORY_ACTIVE_GENERATION_PIN_CAPABILITIES,
)
from .requirement_normalization import AgentRunSequentialWorkerRuntimeFacet

_MEMORY_ACTIVE_GENERATION_PIN_CONTRACTS = {
    MEMORY_OBSERVE_CAPABILITY_NAME: (
        MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
        MEMORY_OBSERVE_CONTRACT_ID,
        MEMORY_OBSERVE_CONTRACT_DIGEST,
    ),
    MEMORY_RECALL_CAPABILITY_NAME: (
        MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
        MEMORY_RECALL_CONTRACT_ID,
        MEMORY_RECALL_CONTRACT_DIGEST,
    ),
    MEMORY_REVECTORIZE_CAPABILITY_NAME: (
        MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
        MEMORY_REVECTORIZE_CONTRACT_ID,
        MEMORY_REVECTORIZE_CONTRACT_DIGEST,
    ),
}


@dataclass(frozen=True)
class RuntimeContribution:
    plugin_result: PluginRuntimeLoadResult
    active_plugin: ActivePluginDescriptor
    provider_descriptors: tuple[ActiveCapabilityProviderDescriptor, ...]
    provider_handlers: tuple[ProviderHandlerReference, ...]
    model_inference_authorities: tuple[ModelInferenceProviderAuthorityDescriptor, ...]
    model_inference_downstream_requirements: tuple[
        ModelInferenceDownstreamProviderRequirementDescriptor, ...
    ]
    app_lifecycle_hook_descriptors: tuple[AppLifecycleHookDescriptor, ...]
    app_lifecycle_hook_handlers: tuple[AppLifecycleHookHandlerReference, ...]
    provider_contract_sidecars: tuple[ProviderContractSidecarResult, ...] = ()
    agent_run_model_requirements: tuple[AgentRunModelRequirementDescriptor, ...] = ()
    model_embedding_authorities: tuple[ModelEmbeddingProviderAuthorityDescriptor, ...] = ()
    model_provider_option_resolvers: tuple[ModelProviderOptionsResolverReference, ...] = ()
    model_provider_account_catalog_resolvers: tuple[
        ModelProviderAccountCatalogResolverReference, ...
    ] = ()
    memory_active_generation_pin_resolvers: tuple[
        MemoryActiveGenerationPinResolverReference, ...
    ] = ()
    agent_run_memory_aware_requirements: tuple[
        AgentRunMemoryAwareRuntimeRequirementDescriptor, ...
    ] = ()
    computer_provider_runtime_facets: tuple[ComputerProviderRuntimeFacet, ...] = ()
    agent_run_sequential_worker_facets: tuple[AgentRunSequentialWorkerRuntimeFacet, ...] = ()
    model_embedding_runtime_artifact_facets: tuple[
        ModelEmbeddingProviderRuntimeArtifactFacet, ...
    ] = ()


def publish_runtime_contributions(
    *,
    plugin_results: list[PluginRuntimeLoadResult],
    active_plugins: tuple[ActivePluginDescriptor, ...],
    contributions: list[RuntimeContribution],
) -> tuple[
    list[PluginRuntimeLoadResult],
    ActiveCapabilityRegistry,
    tuple[ProviderHandlerReference, ...],
    tuple[ModelInferenceProviderAuthorityDescriptor, ...],
    tuple[ModelInferenceDownstreamProviderRequirementDescriptor, ...],
    tuple[AppLifecycleHookDescriptor, ...],
    tuple[AppLifecycleHookHandlerReference, ...],
    tuple[AgentRunModelRequirementDescriptor, ...],
    tuple[ProviderContractSidecarResult, ...],
    tuple[ModelEmbeddingProviderAuthorityDescriptor, ...],
    tuple[ModelProviderOptionsResolverReference, ...],
    tuple[MemoryActiveGenerationPinResolverReference, ...],
    tuple[AgentRunMemoryAwareRuntimeRequirementDescriptor, ...],
    tuple[ComputerProviderRuntimeFacet, ...],
    tuple[ModelEmbeddingProviderRuntimeArtifactFacet, ...],
]:
    provider_validation_failures = provider_validation_failures_for(
        contributions,
        active_plugins=active_plugins,
    )
    for plugin_id, detail in provider_handler_validation_failures_for(contributions).items():
        provider_validation_failures.setdefault(plugin_id, detail)
    for plugin_id, detail in model_embedding_runtime_artifact_facet_validation_failures_for(
        contributions
    ).items():
        provider_validation_failures.setdefault(plugin_id, detail)
    for plugin_id, detail in computer_runtime_facet_validation_failures_for(contributions).items():
        provider_validation_failures.setdefault(plugin_id, detail)
    for plugin_id, detail in sequential_worker_facet_validation_failures_for(contributions).items():
        provider_validation_failures.setdefault(plugin_id, detail)
    for contribution in contributions:
        construction_operator_error = construction_operator_publication_validation_error(
            plugin_id=contribution.plugin_result.plugin_id,
            providers=contribution.provider_descriptors,
            handlers=contribution.provider_handlers,
            sidecars=contribution.provider_contract_sidecars,
        )
        if construction_operator_error is not None:
            provider_validation_failures.setdefault(
                contribution.plugin_result.plugin_id,
                construction_operator_error,
            )

    computer_facet_contributions = tuple(
        contribution
        for contribution in contributions
        if contribution.plugin_result.plugin_id not in provider_validation_failures
        and contribution.computer_provider_runtime_facets
    )
    if (
        sum(
            len(contribution.computer_provider_runtime_facets)
            for contribution in computer_facet_contributions
        )
        > COMPUTER_RESOURCE_MAX_MOUNTED_DESCRIPTORS
    ):
        detail = "computer resource publication exceeds the host-wide mounted descriptor ceiling."
        for contribution in computer_facet_contributions:
            provider_validation_failures.setdefault(
                contribution.plugin_result.plugin_id,
                detail,
            )

    eligible_contributions = [
        contribution
        for contribution in contributions
        if contribution.plugin_result.plugin_id not in provider_validation_failures
    ]
    try:
        active_capabilities = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=active_plugins,
            providers=[
                provider
                for contribution in eligible_contributions
                for provider in contribution.provider_descriptors
            ],
        )
        active_capabilities.seal()
    except CapabilityRegistrationError as exc:
        active_capabilities = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=(),
            providers=(),
        )
        active_capabilities.seal()
        for contribution in eligible_contributions:
            provider_validation_failures.setdefault(
                contribution.plugin_result.plugin_id,
                str(exc),
            )
        eligible_contributions = [
            contribution
            for contribution in contributions
            if contribution.plugin_result.plugin_id not in provider_validation_failures
        ]

    provider_handlers = tuple(
        handler
        for contribution in eligible_contributions
        for handler in contribution.provider_handlers
        if handler.capability_name != COMPUTER_EXECUTE_CAPABILITY_NAME
    )
    provider_contract_sidecars = tuple(
        sorted(
            (
                sidecar
                for contribution in eligible_contributions
                for sidecar in contribution.provider_contract_sidecars
            ),
            key=lambda sidecar: (
                sidecar.provider_id,
                sidecar.steward_plugin_id,
                sidecar.contract_id,
                sidecar.contract_digest,
            ),
        )
    )
    model_inference_authorities = tuple(
        authority
        for contribution in eligible_contributions
        for authority in contribution.model_inference_authorities
    )
    model_inference_downstream_requirements = tuple(
        requirement
        for contribution in eligible_contributions
        for requirement in contribution.model_inference_downstream_requirements
    )
    app_lifecycle_hooks = tuple(
        hook
        for contribution in eligible_contributions
        for hook in contribution.app_lifecycle_hook_descriptors
    )
    app_lifecycle_hook_handlers = tuple(
        handler
        for contribution in eligible_contributions
        for handler in contribution.app_lifecycle_hook_handlers
    )
    agent_run_model_requirements = tuple(
        requirement
        for contribution in eligible_contributions
        for requirement in contribution.agent_run_model_requirements
    )
    model_embedding_authorities = tuple(
        authority
        for contribution in eligible_contributions
        for authority in contribution.model_embedding_authorities
    )
    model_provider_option_resolvers = tuple(
        resolver
        for contribution in eligible_contributions
        for resolver in contribution.model_provider_option_resolvers
    )
    memory_active_generation_pin_resolvers = tuple(
        resolver
        for contribution in eligible_contributions
        for resolver in contribution.memory_active_generation_pin_resolvers
    )
    agent_run_memory_aware_requirements = tuple(
        requirement
        for contribution in eligible_contributions
        for requirement in contribution.agent_run_memory_aware_requirements
    )
    computer_provider_runtime_facets = tuple(
        facet
        for contribution in eligible_contributions
        for facet in contribution.computer_provider_runtime_facets
    )
    model_embedding_runtime_artifact_facets = tuple(
        sorted(
            (
                facet
                for contribution in eligible_contributions
                for facet in contribution.model_embedding_runtime_artifact_facets
            ),
            key=lambda facet: (facet.provider_id, facet.capability_name),
        )
    )
    if not provider_validation_failures:
        return (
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
        )

    return (
        [
            fail_provider_validation(result, detail=provider_validation_failures[result.plugin_id])
            if result.plugin_id in provider_validation_failures
            else result
            for result in plugin_results
        ],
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
    )


def provider_validation_failures_for(
    contributions: Iterable[RuntimeContribution],
    *,
    active_plugins: Iterable[ActivePluginDescriptor],
) -> dict[str, str]:
    contributions = tuple(contributions)
    failures: dict[str, str] = {}
    active_plugin_ids = {active_plugin.plugin_id for active_plugin in active_plugins}
    provider_occurrences_by_provider_id: dict[str, list[str]] = {}
    for contribution in contributions:
        for provider in contribution.provider_descriptors:
            provider_occurrences_by_provider_id.setdefault(provider.provider_id, []).append(
                provider.provider_plugin_id
            )
            if provider.provider_id in active_plugin_ids:
                detail = f"provider id conflicts with active plugin: {provider.provider_id}."
                failures.setdefault(provider.provider_plugin_id, detail)

    for provider_id, plugin_ids in provider_occurrences_by_provider_id.items():
        if len(plugin_ids) < 2:
            continue
        detail = f"provider is already registered: {provider_id}."
        for plugin_id in set(plugin_ids):
            failures.setdefault(plugin_id, detail)

    return failures


def provider_handler_validation_failures_for(
    contributions: Iterable[RuntimeContribution],
) -> dict[str, str]:
    failures: dict[str, str] = {}
    for contribution in contributions:
        plugin_id = contribution.plugin_result.plugin_id
        providers_by_id = {
            provider.provider_id: provider for provider in contribution.provider_descriptors
        }
        handlers_by_provider_id: dict[str, list[ProviderHandlerReference]] = {}
        for handler in contribution.provider_handlers:
            if handler.capability_name == COMPUTER_EXECUTE_CAPABILITY_NAME:
                failures.setdefault(
                    plugin_id,
                    "computer execution handlers cannot publish through the generic handler lane",
                )
                continue
            handlers_by_provider_id.setdefault(handler.provider_id, []).append(handler)
            if handler.provider_plugin_id != plugin_id:
                failures.setdefault(
                    plugin_id,
                    "provider handler plugin id does not match loaded plugin",
                )
                continue
            provider = providers_by_id.get(handler.provider_id)
            if provider is None:
                failures.setdefault(
                    plugin_id,
                    f"provider handler has no matching provider descriptor: {handler.provider_id}.",
                )
                continue
            if handler.capability_name != provider.capability_name:
                failures.setdefault(
                    plugin_id,
                    "provider handler capability does not match provider descriptor: "
                    f"{handler.provider_id}.",
                )

        for provider_id, handlers in handlers_by_provider_id.items():
            if len(handlers) > 1:
                failures.setdefault(
                    plugin_id,
                    f"provider handler is already registered: {provider_id}.",
                )

    return failures


def model_embedding_runtime_artifact_facet_validation_failures_for(
    contributions: Iterable[RuntimeContribution],
) -> dict[str, str]:
    failures: dict[str, str] = {}
    for contribution in contributions:
        plugin_id = contribution.plugin_result.plugin_id
        embedding_providers_by_id: dict[str, list[ActiveCapabilityProviderDescriptor]] = {}
        for provider in contribution.provider_descriptors:
            if (
                provider.provider_plugin_id == plugin_id
                and provider.capability_name == MODEL_EMBED_CAPABILITY_NAME
            ):
                embedding_providers_by_id.setdefault(provider.provider_id, []).append(provider)

        facets_by_provider_id: dict[str, list[ModelEmbeddingProviderRuntimeArtifactFacet]] = {}
        for facet in contribution.model_embedding_runtime_artifact_facets:
            if type(facet) is not ModelEmbeddingProviderRuntimeArtifactFacet:
                failures.setdefault(
                    plugin_id,
                    "model embedding provider runtime artifact facet is malformed",
                )
                continue
            facets_by_provider_id.setdefault(facet.provider_id, []).append(facet)
            matching_providers = embedding_providers_by_id.get(facet.provider_id, ())
            if len(matching_providers) != 1 or not _provider_descriptors_match(
                facet.provider,
                matching_providers[0],
            ):
                failures.setdefault(
                    plugin_id,
                    "model embedding runtime artifact facet has no exact provider descriptor",
                )
                continue
            if facet.provider_plugin_id != plugin_id:
                failures.setdefault(
                    plugin_id,
                    "model embedding runtime artifact facet plugin id does not match loaded plugin",
                )
                continue
            matching_sidecars = tuple(
                sidecar
                for sidecar in contribution.provider_contract_sidecars
                if type(sidecar) is ProviderContractSidecarResult
                and sidecar.provider_id == facet.provider_id
                and sidecar.provider_plugin_id == facet.provider_plugin_id
                and sidecar.capability_name == facet.capability_name
            )
            if len(matching_sidecars) != 1:
                failures.setdefault(
                    plugin_id,
                    "model embedding runtime artifact facet has no exact contract sidecar",
                )
                continue
            sidecar = matching_sidecars[0]
            if (
                facet.activated_manifest_digest != sidecar.activated_manifest_digest
                or facet.runtime_artifact_revision != sidecar.runtime_artifact_revision
            ):
                failures.setdefault(
                    plugin_id,
                    "model embedding runtime artifact facet does not match the active runtime",
                )

        for provider_id, providers in embedding_providers_by_id.items():
            if len(providers) != 1 or len(facets_by_provider_id.get(provider_id, ())) != 1:
                failures.setdefault(
                    plugin_id,
                    "model.embed provider must publish exactly one runtime artifact facet: "
                    f"{provider_id}.",
                )
        for provider_id, facets in facets_by_provider_id.items():
            if provider_id not in embedding_providers_by_id or len(facets) != 1:
                failures.setdefault(
                    plugin_id,
                    "model embedding runtime artifact facet must match one unique provider: "
                    f"{provider_id}.",
                )
    return failures


def _provider_descriptors_match(
    left: ActiveCapabilityProviderDescriptor,
    right: ActiveCapabilityProviderDescriptor,
) -> bool:
    if (
        type(left) is not ActiveCapabilityProviderDescriptor
        or type(right) is not ActiveCapabilityProviderDescriptor
    ):
        return False
    return (
        left.provider_id == right.provider_id
        and left.provider_plugin_id == right.provider_plugin_id
        and left.capability_name == right.capability_name
        and left.risk_class is right.risk_class
    )


def computer_runtime_facet_validation_failures_for(
    contributions: Iterable[RuntimeContribution],
) -> dict[str, str]:
    failures: dict[str, str] = {}
    for contribution in contributions:
        plugin_id = contribution.plugin_result.plugin_id
        computer_providers_by_id: dict[str, list[ActiveCapabilityProviderDescriptor]] = {}
        for provider in contribution.provider_descriptors:
            if (
                provider.provider_plugin_id == plugin_id
                and provider.capability_name == COMPUTER_EXECUTE_CAPABILITY_NAME
            ):
                computer_providers_by_id.setdefault(provider.provider_id, []).append(provider)

        facets_by_provider_id: dict[str, list[ComputerProviderRuntimeFacet]] = {}
        for facet in contribution.computer_provider_runtime_facets:
            if type(facet) is not ComputerProviderRuntimeFacet:
                failures.setdefault(plugin_id, "computer provider runtime facet is malformed")
                continue
            facets_by_provider_id.setdefault(facet.provider_id, []).append(facet)
            matching_providers = computer_providers_by_id.get(facet.provider_id, ())
            if len(matching_providers) != 1 or facet.provider != matching_providers[0]:
                failures.setdefault(
                    plugin_id,
                    "computer provider runtime facet has no exact provider descriptor",
                )
                continue
            if facet.provider_plugin_id != plugin_id:
                failures.setdefault(
                    plugin_id,
                    "computer provider runtime facet plugin id does not match loaded plugin",
                )
                continue
            if facet.contract_sidecar not in contribution.provider_contract_sidecars:
                failures.setdefault(
                    plugin_id,
                    "computer provider runtime facet has no exact published contract sidecar",
                )

        for provider_id in computer_providers_by_id:
            if len(facets_by_provider_id.get(provider_id, ())) != 1:
                failures.setdefault(
                    plugin_id,
                    "computer.execute provider must publish exactly one runtime facet: "
                    f"{provider_id}.",
                )
        for provider_id, facets in facets_by_provider_id.items():
            if provider_id not in computer_providers_by_id or len(facets) != 1:
                failures.setdefault(
                    plugin_id,
                    "computer provider runtime facet must match one unique provider: "
                    f"{provider_id}.",
                )
    return failures


def sequential_worker_facet_validation_failures_for(
    contributions: Iterable[RuntimeContribution],
) -> dict[str, str]:
    failures: dict[str, str] = {}
    for contribution in contributions:
        plugin_id = contribution.plugin_result.plugin_id
        agent_providers_by_id: dict[str, list[ActiveCapabilityProviderDescriptor]] = {}
        for provider in contribution.provider_descriptors:
            if (
                provider.provider_plugin_id == plugin_id
                and provider.capability_name == AGENT_RUN_CAPABILITY_NAME
            ):
                agent_providers_by_id.setdefault(provider.provider_id, []).append(provider)
        generic_handler_ids = {
            handler.provider_id
            for handler in contribution.provider_handlers
            if handler.provider_plugin_id == plugin_id
            and handler.capability_name == AGENT_RUN_CAPABILITY_NAME
        }

        facets_by_handler_key: dict[
            tuple[str, str], list[AgentRunSequentialWorkerRuntimeFacet]
        ] = {}
        for facet in contribution.agent_run_sequential_worker_facets:
            if type(facet) is not AgentRunSequentialWorkerRuntimeFacet:
                failures.setdefault(plugin_id, "sequential agent worker facet is malformed")
                continue
            facets_by_handler_key.setdefault(
                (facet.provider_id, facet.runtime_requirement.execution_profile), []
            ).append(facet)
            matching = agent_providers_by_id.get(facet.provider_id, ())
            if len(matching) != 1 or facet.provider != matching[0]:
                failures.setdefault(
                    plugin_id,
                    "sequential agent worker facet has no exact provider descriptor",
                )
                continue
            if facet.provider_plugin_id != plugin_id:
                failures.setdefault(
                    plugin_id,
                    "sequential agent worker facet plugin id does not match loaded plugin",
                )
            if facet.provider_id in generic_handler_ids:
                failures.setdefault(
                    plugin_id,
                    "sequential agent worker provider cannot publish an in-process handler",
                )
        for (provider_id, execution_profile), facets in facets_by_handler_key.items():
            if provider_id not in agent_providers_by_id or len(facets) != 1:
                failures.setdefault(
                    plugin_id,
                    "sequential agent worker facet must match one unique provider and "
                    f"execution profile: {provider_id} / {execution_profile}.",
                )
    return failures


def fail_provider_validation(
    result: PluginRuntimeLoadResult,
    *,
    detail: str,
) -> PluginRuntimeLoadResult:
    return PluginRuntimeLoadResult(
        plugin_id=result.plugin_id,
        state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
        detail=detail,
        provider_ids=(),
        provider_handler_ids=(),
    )


def validate_providers_against_activated_contracts(
    activated: ActivatedPluginManifest,
    providers: tuple[ActiveCapabilityProviderDescriptor, ...],
) -> str | None:
    declared = {
        capability.name: capability.risk_class
        for capability in activated.manifest.capabilities.provides
    }
    for provider in providers:
        if provider.provider_plugin_id != activated.plugin_id:
            return "provider plugin id does not match loaded plugin"
        declared_risk = declared.get(provider.capability_name)
        if declared_risk is None:
            return f"capability {provider.capability_name} is not declared by activated plugin"
        if provider.risk_class is not declared_risk:
            return (
                f"provider {provider.provider_id} risk class does not match activated declaration"
            )
    return None


def provider_contract_sidecars_for(
    activated: ActivatedPluginManifest,
    *,
    claims: tuple[ProviderContractClaim, ...],
    providers: tuple[ActiveCapabilityProviderDescriptor, ...],
    source_records: Iterable[SourcePluginRecord],
) -> tuple[tuple[ProviderContractSidecarResult, ...], str | None]:
    if not claims:
        return (), None
    if not activated.manifest.runtime_artifacts:
        return (), "provider contract claims require a declared runtime artifact set"
    if activated.runtime_artifact_revision is None:
        return (), "provider contract claims require an activated runtime artifact revision"

    source_error = validate_provider_contract_claim_sources(
        activated,
        claims=claims,
        providers=providers,
        source_records=source_records,
    )
    if source_error is not None:
        return (), source_error

    try:
        sidecars = materialize_provider_contract_sidecars(
            claims=claims,
            provider_descriptors=providers,
            activated_manifest_digest=activated.manifest_digest,
            runtime_artifact_revision=activated.runtime_artifact_revision,
        )
        return (
            tuple(
                ProviderContractSidecarResult(
                    provider_id=sidecar.provider_id,
                    provider_plugin_id=sidecar.provider_plugin_id,
                    capability_name=sidecar.capability_name,
                    activated_manifest_digest=sidecar.activated_manifest_digest,
                    runtime_artifact_revision=sidecar.runtime_artifact_revision,
                    steward_plugin_id=sidecar.steward_plugin_id,
                    contract_id=sidecar.contract_id,
                    contract_digest=sidecar.contract_digest,
                )
                for sidecar in sidecars
            ),
            None,
        )
    except ProviderContractSidecarValidationError as exc:
        return (), str(exc)


def validate_model_embedding_runtime_contract(
    activated: ActivatedPluginManifest,
    *,
    providers: Iterable[ActiveCapabilityProviderDescriptor],
    authorities: Iterable[ModelEmbeddingProviderAuthorityDescriptor],
    option_resolvers: Iterable[ModelProviderOptionsResolverReference],
    sidecars: Iterable[ProviderContractSidecarResult],
) -> str | None:
    embedding_providers = tuple(
        provider
        for provider in providers
        if provider.provider_plugin_id == activated.plugin_id
        and provider.capability_name == MODEL_EMBED_CAPABILITY_NAME
    )
    if not embedding_providers:
        return None
    if not activated.manifest.runtime_artifacts:
        return "model embedding providers require a declared runtime artifact set"
    if activated.runtime_artifact_revision is None:
        return "model embedding providers require an activated runtime artifact revision"

    authorities_by_provider_id: dict[
        str,
        list[ModelEmbeddingProviderAuthorityDescriptor],
    ] = {}
    for authority in authorities:
        authorities_by_provider_id.setdefault(authority.provider_id, []).append(authority)
    option_resolvers_by_provider_id: dict[
        str,
        list[ModelProviderOptionsResolverReference],
    ] = {}
    for resolver in option_resolvers:
        option_resolvers_by_provider_id.setdefault(resolver.provider_id, []).append(resolver)
    sidecars = tuple(sidecars)

    for provider in embedding_providers:
        if provider.risk_class is not MODEL_EMBED_REQUIRED_RISK_CLASS:
            return (
                f"model embedding provider must be registered at high risk: {provider.provider_id}."
            )
        if len(authorities_by_provider_id.get(provider.provider_id, ())) != 1:
            return (
                f"model embedding provider must have exactly one authority: {provider.provider_id}."
            )
        if len(option_resolvers_by_provider_id.get(provider.provider_id, ())) != 1:
            return (
                "model embedding provider must have exactly one model provider options resolver: "
                f"{provider.provider_id}."
            )
        matching_sidecars = tuple(
            sidecar
            for sidecar in sidecars
            if sidecar.provider_id == provider.provider_id
            and sidecar.provider_plugin_id == activated.plugin_id
            and sidecar.capability_name == MODEL_EMBED_CAPABILITY_NAME
            and sidecar.steward_plugin_id == MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID
            and sidecar.contract_id == MODEL_EMBED_CONTRACT_ID
            and sidecar.contract_digest == MODEL_EMBED_CONTRACT_DIGEST
        )
        if len(matching_sidecars) != 1:
            return (
                "model embedding provider requires exactly one exact model.embed.v1 "
                f"contract sidecar: {provider.provider_id}."
            )
        sidecar = matching_sidecars[0]
        if (
            sidecar.activated_manifest_digest != activated.manifest_digest
            or sidecar.runtime_artifact_revision != activated.runtime_artifact_revision
        ):
            return (
                "model embedding provider contract sidecar does not match the activated "
                f"runtime artifact: {provider.provider_id}."
            )
    return None


def validate_memory_active_generation_pin_runtime_contract(
    activated: ActivatedPluginManifest,
    *,
    providers: Iterable[ActiveCapabilityProviderDescriptor],
    resolvers: Iterable[MemoryActiveGenerationPinResolverReference],
    sidecars: Iterable[ProviderContractSidecarResult],
) -> str | None:
    providers_by_id: dict[str, list[ActiveCapabilityProviderDescriptor]] = {}
    for provider in providers:
        if (
            provider.provider_plugin_id == activated.plugin_id
            and provider.capability_name in _MEMORY_ACTIVE_GENERATION_PIN_CAPABILITIES
        ):
            providers_by_id.setdefault(provider.provider_id, []).append(provider)

    resolver_items = tuple(resolvers)
    if not resolver_items:
        return None
    if not activated.manifest.runtime_artifacts:
        return "Memory active-generation pin resolvers require a declared runtime artifact set"
    if activated.runtime_artifact_revision is None:
        return (
            "Memory active-generation pin resolvers require an activated runtime artifact revision"
        )

    sidecars = tuple(sidecars)
    seen_provider_ids: set[str] = set()
    for resolver in resolver_items:
        if type(resolver) is not MemoryActiveGenerationPinResolverReference:
            return "Memory active-generation pin resolver runtime evidence is malformed"
        matching_providers = providers_by_id.get(resolver.provider_id, ())
        if len(matching_providers) != 1:
            return (
                "Memory active-generation pin resolver requires exactly one Memory provider: "
                f"{resolver.provider_id}."
            )
        provider = matching_providers[0]
        if (
            resolver.provider_plugin_id != activated.plugin_id
            or resolver.capability_name != provider.capability_name
        ):
            return (
                "Memory active-generation pin resolver does not match its exact provider: "
                f"{resolver.provider_id}."
            )
        if provider.risk_class is not RiskClass.HIGH:
            return (
                "Memory active-generation pin provider must be registered at high risk: "
                f"{resolver.provider_id}."
            )
        if resolver.provider_id in seen_provider_ids:
            return (
                "Memory active-generation pin resolver must be unique per provider: "
                f"{resolver.provider_id}."
            )
        seen_provider_ids.add(resolver.provider_id)
        contract_identity = _MEMORY_ACTIVE_GENERATION_PIN_CONTRACTS[provider.capability_name]
        matching_sidecars = tuple(
            sidecar
            for sidecar in sidecars
            if sidecar.provider_id == provider.provider_id
            and sidecar.provider_plugin_id == activated.plugin_id
            and sidecar.capability_name == provider.capability_name
            and (
                sidecar.steward_plugin_id,
                sidecar.contract_id,
                sidecar.contract_digest,
            )
            == contract_identity
        )
        if len(matching_sidecars) != 1:
            return (
                "Memory active-generation pin resolver requires exactly one exact Memory "
                f"contract sidecar: {resolver.provider_id}."
            )
        sidecar = matching_sidecars[0]
        if (
            sidecar.activated_manifest_digest != activated.manifest_digest
            or sidecar.runtime_artifact_revision != activated.runtime_artifact_revision
        ):
            return (
                "Memory active-generation pin resolver contract sidecar does not match the "
                f"activated runtime artifact: {resolver.provider_id}."
            )
    return None


def validate_provider_contract_claim_sources(
    activated: ActivatedPluginManifest,
    *,
    claims: tuple[ProviderContractClaim, ...],
    providers: tuple[ActiveCapabilityProviderDescriptor, ...],
    source_records: Iterable[SourcePluginRecord],
) -> str | None:
    providers_by_id: dict[str, list[ActiveCapabilityProviderDescriptor]] = {}
    for provider in providers:
        providers_by_id.setdefault(provider.provider_id, []).append(provider)
    provided_by_name = {
        provided.name: provided for provided in activated.manifest.capabilities.provides
    }
    provider_capabilities_by_id: dict[str, str] = {}

    for claim in claims:
        matching_providers = tuple(
            provider
            for provider in providers_by_id.get(claim.provider_id, ())
            if provider.provider_plugin_id == activated.plugin_id
        )
        if len(matching_providers) != 1:
            return "provider contract claim must match one same-plugin provider descriptor"
        provider_capabilities_by_id[claim.provider_id] = matching_providers[0].capability_name
        provided = provided_by_name.get(matching_providers[0].capability_name)
        if provided is None:
            return "provider contract claim capability is absent from the activated manifest"
        matching_manifest_references = tuple(
            reference
            for reference in provided.contract_references
            if reference.steward_plugin_id == claim.steward_plugin_id
            and reference.contract_id == claim.contract_id
            and reference.contract_digest == claim.contract_digest
        )
        if len(matching_manifest_references) != 1:
            return "provider contract claim has no exact activated provided-capability reference"

    records = tuple(source_records)
    declaring_records = tuple(
        record
        for record in records
        if record.manifest.id == activated.plugin_id
        and record.manifest_path == activated.manifest_path
    )
    if len(declaring_records) != 1:
        return "provider contract claim has no unique activated source record"
    steward_ids = {claim.steward_plugin_id for claim in claims}
    scoped_records = tuple(
        record
        for record in records
        if record is declaring_records[0] or record.manifest.id in steward_ids
    )
    try:
        catalog = DeclaredCapabilityContractCatalog.from_source_records(scoped_records)
    except CapabilityContractCatalogError as exc:
        return f"provider contract source catalog is invalid: {exc}"

    for claim in claims:
        matching_catalog_references = tuple(
            reference
            for reference in catalog.references()
            if reference.declaring_plugin_id == activated.plugin_id
            and reference.direction is CapabilityContractReferenceDirection.PROVIDES
            and reference.capability_name == provider_capabilities_by_id[claim.provider_id]
            and reference.declared_steward_plugin_id == claim.steward_plugin_id
            and reference.contract_id == claim.contract_id
            and reference.declared_contract_digest == claim.contract_digest
        )
        if len(matching_catalog_references) != 1:
            return "provider contract claim has no unique source-catalog reference"
        resolved = matching_catalog_references[0]
        if not resolved.reference_resolved:
            failures = ", ".join(resolved.failure_codes)
            return f"provider contract claim source reference is unresolved: {failures}"
    return None

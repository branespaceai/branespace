"""Callback-free plugin runtime read models and exact provider route inspection."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from inspect import getattr_static
from pathlib import Path
from typing import Any

from branespace.app.runtime.storage.selection import SelectedCoreStorage, close_selected_storage
from branespace.kernel.domain.agents.memory_aware.memory_aware_requirements import (
    AgentRunMemoryAwareRuntimeRequirementDescriptor,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunModelRequirementDescriptor,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_inference_composites import (
    ModelInferenceDownstreamProviderRequirementDescriptor,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)

from ..facets.agent_tool_facets import (
    AgentToolProviderAuthorityDescriptor,
    AgentToolProviderOptionsResolverReference,
    FunctionToolRuntimeContribution,
)
from ..facets.authorization_metadata import AuthorizationMetadataRuntimeFacet
from ..facets.authorization_profiles import AuthorizationProfileRuntimeFacet
from ..facets.authorization_resources import AuthorizationResourceRuntimeFacet
from ..facets.computer_facets import (
    ComputerExecutionHandlerRegistration,
    ComputerProviderRuntimeFacet,
)
from ..facets.domain_record_facets import DomainRecordExternalAuthorityDescriptor
from ..facets.model_embedding_artifact_facets import (
    ModelEmbeddingProviderRuntimeArtifactFacet,
)
from ..facets.relevance_authority_local_readiness_facets import (
    RelevanceAuthorityLocalReadinessRuntimeFacet,
)
from ..facets.relevance_projection_planner_facets import (
    RelevanceHostProjectionPlannerRuntimeFacet,
)
from ..facets.relevance_projection_worker_facets import (
    RelevanceProjectionWorkerRuntimeFacet,
)
from ..facets.relevance_provider_facets import RelevanceProviderRuntimeFacet
from ..facets.requirement_normalization import (
    AgentRunSequentialWorkerHandlerRegistration,
    AgentRunSequentialWorkerRuntimeFacet,
)
from ..mounted.lifecycle import AppLifecycleHookHandlerReference
from ..mounted.publication_metadata import RuntimePublicationMetadata
from .dtos import (
    ActivatedPluginManifestDigest,
    ActiveProviderInspectionResult,
    AppLifecycleHookDescriptor,
    AppLifecycleHookInspectionResult,
    MemoryActiveGenerationPinResolverReference,
    ModelEmbeddingProviderAuthorityDescriptor,
    ModelInferenceProviderAuthorityDescriptor,
    ModelProviderAccountCatalogResolverReference,
    ModelProviderOptionsResolverReference,
    PluginRuntimeInspectionResult,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    ProviderContractSidecarResult,
    ProviderHandlerReference,
    require_non_empty,
    validate_sha256_digest,
)

RUNTIME_INSPECTION_IDENTITY_RECORD_LIMIT = 4_096
RUNTIME_INSPECTION_IDENTITY_BYTE_LIMIT = 1_048_576


@dataclass(frozen=True)
class PluginRuntimeLoadingResult:
    plugin_results: tuple[PluginRuntimeLoadResult, ...]
    active_capabilities: ActiveCapabilityRegistry
    activated_manifest_digests: tuple[ActivatedPluginManifestDigest, ...] = ()
    provider_handlers: tuple[ProviderHandlerReference, ...] = ()
    provider_contract_sidecars: tuple[ProviderContractSidecarResult, ...] = ()
    model_inference_authorities: tuple[ModelInferenceProviderAuthorityDescriptor, ...] = ()
    model_embedding_authorities: tuple[ModelEmbeddingProviderAuthorityDescriptor, ...] = ()
    agent_tool_authorities: tuple[AgentToolProviderAuthorityDescriptor, ...] = ()
    function_tool_contributions: tuple[FunctionToolRuntimeContribution, ...] = ()
    authorization_profiles: tuple[AuthorizationProfileRuntimeFacet, ...] = ()
    authorization_metadata_adapters: tuple[AuthorizationMetadataRuntimeFacet, ...] = ()
    authorization_resources: tuple[AuthorizationResourceRuntimeFacet, ...] = ()
    domain_record_external_authorities: tuple[DomainRecordExternalAuthorityDescriptor, ...] = ()
    agent_tool_provider_option_resolvers: tuple[AgentToolProviderOptionsResolverReference, ...] = ()
    model_provider_option_resolvers: tuple[ModelProviderOptionsResolverReference, ...] = ()
    model_provider_account_catalog_resolvers: tuple[
        ModelProviderAccountCatalogResolverReference, ...
    ] = ()
    model_inference_downstream_requirements: tuple[
        ModelInferenceDownstreamProviderRequirementDescriptor, ...
    ] = ()
    agent_run_model_requirements: tuple[AgentRunModelRequirementDescriptor, ...] = ()
    app_lifecycle_hooks: tuple[AppLifecycleHookDescriptor, ...] = ()
    app_lifecycle_hook_handlers: tuple[AppLifecycleHookHandlerReference, ...] = ()
    source_error_count: int = 0
    source_conflict_count: int = 0
    lifecycle_error: str | None = None
    activation_error: str | None = None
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
    relevance_provider_runtime_facets: tuple[RelevanceProviderRuntimeFacet, ...] = ()
    relevance_host_projection_planner_runtime_facets: tuple[
        RelevanceHostProjectionPlannerRuntimeFacet, ...
    ] = ()
    relevance_projection_worker_runtime_facets: tuple[
        RelevanceProjectionWorkerRuntimeFacet, ...
    ] = ()
    relevance_authority_local_readiness_runtime_facets: tuple[
        RelevanceAuthorityLocalReadinessRuntimeFacet, ...
    ] = ()
    _publication_metadata: RuntimePublicationMetadata | None = field(
        default=None, repr=False, compare=False
    )

    _owned_storage: SelectedCoreStorage | None = field(default=None, repr=False, compare=False)
    _declarations_for_inspection: tuple[ActivatedPluginManifestDigest, ...] = field(
        default=(), repr=False, compare=False
    )

    def close(self) -> None:
        """Release only storage selected by this loading result, after its users settle."""
        if self._owned_storage is not None:
            self._owned_storage.close()

    def __enter__(self):
        return self

    def __exit__(self, kind, error, traceback):
        if self._owned_storage is not None:
            close_selected_storage(self._owned_storage, error=error)

    @property
    def _published_source_discovery(self):
        """Detached loaded-release metadata for one cold compilation."""
        publication = self._publication_metadata
        return None if publication is None else publication.source_discovery()

    @property
    def _published_activation_candidates(self):
        """Detached activation evidence from the same load-time observation."""
        publication = self._publication_metadata
        return None if publication is None else publication.materialize_activation_candidates()

    @classmethod
    def empty(cls) -> PluginRuntimeLoadingResult:
        active_capabilities = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=(),
            providers=(),
        )
        active_capabilities.seal()
        return cls(plugin_results=(), active_capabilities=active_capabilities)

    @property
    def provider_handler_count(self) -> int:
        return (
            len(self.provider_handlers)
            + sum(
                facet.handler_registration is not None
                for facet in self.computer_provider_runtime_facets
            )
            + len(self.agent_run_sequential_worker_facets)
        )

    @property
    def provider_contract_sidecar_count(self) -> int:
        return len(self.provider_contract_sidecars)


def handler_ready_active_capabilities(
    runtime: PluginRuntimeLoadingResult,
    *,
    capability_name: str,
) -> ActiveCapabilityRegistry:
    """Return complete active provider identities backed by exact handlers."""
    capability_name = require_non_empty("capability_name", capability_name)
    handler_counts: dict[tuple[str, str, str], int] = {}
    for handler in runtime.provider_handlers:
        if handler.capability_name != capability_name:
            continue
        identity = (
            handler.provider_id,
            handler.provider_plugin_id,
            handler.capability_name,
        )
        handler_counts[identity] = handler_counts.get(identity, 0) + 1
    unique_handler_identities = {
        identity for identity, count in handler_counts.items() if count == 1
    }
    providers = tuple(
        provider
        for provider in runtime.active_capabilities.descriptors_for(capability_name)
        if (
            provider.provider_id,
            provider.provider_plugin_id,
            provider.capability_name,
        )
        in unique_handler_identities
    )
    plugin_ids = tuple(sorted({provider.provider_plugin_id for provider in providers}))
    registry = ActiveCapabilityRegistry.from_descriptors(
        active_plugins=tuple(ActivePluginDescriptor(plugin_id) for plugin_id in plugin_ids),
        providers=providers,
    )
    registry.seal()
    return registry


def runtime_inspection_from_loading_result(
    result: PluginRuntimeLoadingResult,
    *,
    source_roots: Iterable[Path],
) -> PluginRuntimeInspectionResult:
    source_roots = tuple(source_roots)
    sidecars, sidecar_omitted_count = bounded_runtime_identity_records(
        result.provider_contract_sidecars,
        field_names=(
            "provider_id",
            "provider_plugin_id",
            "capability_name",
            "activated_manifest_digest",
            "runtime_artifact_revision",
            "steward_plugin_id",
            "contract_id",
            "contract_digest",
        ),
    )
    declarations = result._declarations_for_inspection
    load_results = result.plugin_results + tuple(
        PluginRuntimeLoadResult.no_runtime_entrypoint(item.plugin_id) for item in declarations
    )
    identities = result.activated_manifest_digests + declarations
    activated_plugins, activated_plugin_omitted_count = bounded_runtime_identity_records(
        identities,
        field_names=("plugin_id", "manifest_digest", "runtime_artifact_revision"),
    )
    provider_handlers_by_id: dict[
        str,
        ProviderHandlerReference
        | ComputerExecutionHandlerRegistration
        | AgentRunSequentialWorkerHandlerRegistration,
    ] = {handler.provider_id: handler for handler in result.provider_handlers}
    provider_handlers_by_id.update(
        {
            registration.provider_id: registration
            for facet in result.computer_provider_runtime_facets
            if (registration := facet.handler_registration) is not None
        }
    )
    provider_handlers_by_id.update(
        {
            facet.handler_registration.provider_id: facet.handler_registration
            for facet in result.agent_run_sequential_worker_facets
        }
    )
    return PluginRuntimeInspectionResult(
        source_roots=source_roots,
        source_error_count=result.source_error_count,
        source_conflict_count=result.source_conflict_count,
        lifecycle_error=result.lifecycle_error,
        activation_error=result.activation_error,
        plugin_results=tuple(
            replace(
                plugin_result,
                provider_contract_sidecars=(),
                _agent_run_sequential_worker_facets=(),
                _function_tool_contributions=(),
                _authorization_profiles=(),
                _authorization_metadata_adapters=(),
                _authorization_resources=(),
                _domain_record_external_authorities=(),
                _relevance_provider_runtime_facets=(),
                _relevance_host_projection_planner_runtime_facets=(),
                _relevance_projection_worker_runtime_facets=(),
                _relevance_authority_local_readiness_runtime_facets=(),
            )
            for plugin_result in load_results
        ),
        loaded_plugin_count=count_plugin_results(
            load_results,
            PluginRuntimeLoadState.LOADED,
        ),
        skipped_not_activated_count=count_plugin_results(
            load_results,
            PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED,
        ),
        skipped_no_runtime_entrypoint_count=count_plugin_results(
            load_results,
            PluginRuntimeLoadState.SKIPPED_NO_RUNTIME_ENTRYPOINT,
        ),
        failed_import_count=count_plugin_results(
            load_results,
            PluginRuntimeLoadState.FAILED_IMPORT,
        ),
        failed_entrypoint_count=count_plugin_results(
            load_results,
            PluginRuntimeLoadState.FAILED_ENTRYPOINT,
        ),
        failed_provider_validation_count=count_plugin_results(
            load_results,
            PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
        ),
        active_provider_count=len(result.active_capabilities.descriptors()),
        active_providers=tuple(
            active_provider_inspection_result(
                descriptor,
                handler=provider_handlers_by_id.get(descriptor.provider_id),
            )
            for descriptor in result.active_capabilities.descriptors()
        ),
        app_lifecycle_hook_count=len(result.app_lifecycle_hooks),
        app_lifecycle_hooks=tuple(
            app_lifecycle_hook_inspection_result(descriptor)
            for descriptor in result.app_lifecycle_hooks
        ),
        provider_handler_count=result.provider_handler_count,
        provider_contract_sidecar_count=result.provider_contract_sidecar_count,
        provider_contract_sidecar_omitted_count=sidecar_omitted_count,
        provider_contract_sidecars=sidecars,
        activated_plugin_count=len(identities),
        activated_plugin_omitted_count=activated_plugin_omitted_count,
        activated_plugins=activated_plugins,
    )


def bounded_runtime_identity_records(
    records: Iterable[Any],
    *,
    field_names: tuple[str, ...],
) -> tuple[tuple[Any, ...], int]:
    selected: list[Any] = []
    omitted_count = 0
    used_bytes = 0
    for record in records:
        record_bytes = sum(
            len(value.encode("utf-8"))
            for field_name in field_names
            if (value := getattr(record, field_name)) is not None
        )
        if (
            len(selected) == RUNTIME_INSPECTION_IDENTITY_RECORD_LIMIT
            or used_bytes + record_bytes > RUNTIME_INSPECTION_IDENTITY_BYTE_LIMIT
        ):
            omitted_count += 1
            continue
        selected.append(record)
        used_bytes += record_bytes
    return tuple(selected), omitted_count


def count_plugin_results(
    plugin_results: Iterable[PluginRuntimeLoadResult],
    state: PluginRuntimeLoadState,
) -> int:
    return sum(1 for result in plugin_results if result.state is state)


def active_provider_inspection_result(
    descriptor: ActiveCapabilityProviderDescriptor,
    *,
    handler: ProviderHandlerReference
    | ComputerExecutionHandlerRegistration
    | AgentRunSequentialWorkerHandlerRegistration
    | None = None,
) -> ActiveProviderInspectionResult:
    return ActiveProviderInspectionResult(
        provider_id=descriptor.provider_id,
        provider_plugin_id=descriptor.provider_plugin_id,
        capability_name=descriptor.capability_name,
        risk_class=descriptor.risk_class.value,
        handler_registered=handler is not None,
        handler_accepts_context=handler.accepts_context if handler is not None else False,
    )


def app_lifecycle_hook_inspection_result(
    descriptor: AppLifecycleHookDescriptor,
) -> AppLifecycleHookInspectionResult:
    return AppLifecycleHookInspectionResult(
        hook_id=descriptor.hook_id,
        hook_plugin_id=descriptor.hook_plugin_id,
        signal_name=descriptor.signal_name,
    )


_EXACT_PROVIDER_RUNTIME_ROUTE_UNAVAILABLE_REASON = "exact provider runtime route unavailable."


class _ExactProviderRuntimeRouteUnavailable(RuntimeError):
    """Fixed internal failure for one exact callback-free runtime route."""


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _ExactProviderRuntimeRouteSeal:
    """Opaque custody of five exact selected runtime references."""

    _identity: tuple[str, str, str, RiskClass, str, str, str, bool] = field(repr=False)
    _provider: ActiveCapabilityProviderDescriptor = field(repr=False)
    _activation: ActivatedPluginManifestDigest = field(repr=False)
    _sidecar: ProviderContractSidecarResult = field(repr=False)
    _load_result: PluginRuntimeLoadResult = field(repr=False)
    _handler: ProviderHandlerReference = field(repr=False)
    _handler_callable: Any = field(repr=False, compare=False)
    _provider_snapshot: tuple[str, str, str, RiskClass] = field(repr=False)
    _activation_snapshot: tuple[str, str, str] = field(repr=False)
    _sidecar_snapshot: tuple[str, str, str, str, str, str, str, str] = field(repr=False)
    _load_result_snapshot: tuple[str, PluginRuntimeLoadState, int, int, int] = field(repr=False)
    _handler_snapshot: tuple[str, str, str, bool] = field(repr=False)
    _runtime_snapshot: PluginRuntimeLoadingResult = field(repr=False, compare=False)
    _registry: ActiveCapabilityRegistry = field(repr=False, compare=False)
    _registry_providers_by_capability: dict[
        str,
        set[ActiveCapabilityProviderDescriptor],
    ] = field(repr=False, compare=False)
    _registry_providers: set[ActiveCapabilityProviderDescriptor] = field(
        repr=False,
        compare=False,
    )
    _registry_provider_count: int = field(repr=False)
    _activations: tuple[ActivatedPluginManifestDigest, ...] = field(
        repr=False,
        compare=False,
    )
    _activation_index: int = field(repr=False)
    _sidecars: tuple[ProviderContractSidecarResult, ...] = field(repr=False, compare=False)
    _sidecar_index: int = field(repr=False)
    _load_results: tuple[PluginRuntimeLoadResult, ...] = field(repr=False, compare=False)
    _load_result_index: int = field(repr=False)
    _handlers: tuple[ProviderHandlerReference, ...] = field(repr=False, compare=False)
    _handler_index: int = field(repr=False)
    _load_provider_ids: tuple[str, ...] = field(repr=False, compare=False)
    _load_handler_ids: tuple[str, ...] = field(repr=False, compare=False)
    _load_sidecars: tuple[ProviderContractSidecarResult, ...] = field(
        repr=False,
        compare=False,
    )

    def __repr__(self) -> str:
        return "<exact provider runtime route seal>"


def _seal_exact_provider_runtime_route(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    provider_id: str,
    provider_plugin_id: str,
    capability_name: str,
    risk_class: RiskClass,
    contract_steward_plugin_id: str,
    contract_id: str,
    contract_digest: str,
    require_context: bool,
) -> _ExactProviderRuntimeRouteSeal:
    """Seal the selected provider route without invoking plugin code."""

    try:
        if type(risk_class) is not RiskClass or type(require_context) is not bool:
            raise ValueError
        identity = (
            require_non_empty("provider_id", provider_id),
            require_non_empty("provider_plugin_id", provider_plugin_id),
            require_non_empty("capability_name", capability_name),
            risk_class,
            require_non_empty("contract_steward_plugin_id", contract_steward_plugin_id),
            require_non_empty("contract_id", contract_id),
            validate_sha256_digest("contract_digest", contract_digest),
            require_context,
        )
        return _resolve_exact_provider_runtime_route(
            runtime_snapshot=runtime_snapshot,
            identity=identity,
        )
    except _ExactProviderRuntimeRouteUnavailable:
        raise
    except AttributeError, IndexError, KeyError, TypeError, ValueError:
        raise _route_unavailable() from None


def _revalidate_exact_provider_runtime_route(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    seal: _ExactProviderRuntimeRouteSeal,
) -> None:
    """Require the same five references and selected facts without callbacks."""

    try:
        if type(seal) is not _ExactProviderRuntimeRouteSeal:
            raise ValueError
        if (
            type(runtime_snapshot) is not PluginRuntimeLoadingResult
            or runtime_snapshot is not seal._runtime_snapshot
            or object.__getattribute__(runtime_snapshot, "active_capabilities")
            is not seal._registry
            or not seal._registry.sealed
            or object.__getattribute__(seal._registry, "_descriptors_by_capability")
            is not seal._registry_providers_by_capability
            or seal._registry_providers_by_capability.get(seal._identity[2])
            is not seal._registry_providers
            or len(seal._registry_providers) != seal._registry_provider_count
            or sum(candidate is seal._provider for candidate in seal._registry_providers) != 1
            or object.__getattribute__(runtime_snapshot, "activated_manifest_digests")
            is not seal._activations
            or seal._activations[seal._activation_index] is not seal._activation
            or object.__getattribute__(runtime_snapshot, "provider_contract_sidecars")
            is not seal._sidecars
            or seal._sidecars[seal._sidecar_index] is not seal._sidecar
            or object.__getattribute__(runtime_snapshot, "plugin_results") is not seal._load_results
            or seal._load_results[seal._load_result_index] is not seal._load_result
            or object.__getattribute__(runtime_snapshot, "provider_handlers") is not seal._handlers
            or seal._handlers[seal._handler_index] is not seal._handler
            or object.__getattribute__(seal._load_result, "provider_ids")
            is not seal._load_provider_ids
            or object.__getattribute__(seal._load_result, "provider_handler_ids")
            is not seal._load_handler_ids
            or object.__getattribute__(seal._load_result, "provider_contract_sidecars")
            is not seal._load_sidecars
            or seal._provider_snapshot
            != (
                _field(seal._provider, "provider_id"),
                _field(seal._provider, "provider_plugin_id"),
                _field(seal._provider, "capability_name"),
                _field(seal._provider, "risk_class"),
            )
            or seal._activation_snapshot
            != (
                _field(seal._activation, "plugin_id"),
                validate_sha256_digest(
                    "manifest_digest",
                    _field(seal._activation, "manifest_digest"),
                ),
                validate_sha256_digest(
                    "runtime_artifact_revision",
                    _field(seal._activation, "runtime_artifact_revision"),
                ),
            )
            or seal._sidecar_snapshot != _sidecar_snapshot(seal._sidecar)
            or seal._load_result_snapshot[0] != _field(seal._load_result, "plugin_id")
            or seal._load_result_snapshot[1] is not _field(seal._load_result, "state")
            or seal._handler_snapshot
            != (
                _field(seal._handler, "provider_id"),
                _field(seal._handler, "provider_plugin_id"),
                _field(seal._handler, "capability_name"),
                _field(seal._handler, "accepts_context"),
            )
            or object.__getattribute__(seal._handler, "handler") is not seal._handler_callable
        ):
            raise ValueError
    except _ExactProviderRuntimeRouteUnavailable:
        raise
    except AttributeError, IndexError, KeyError, TypeError, ValueError:
        raise _route_unavailable() from None


def _require_exact_provider_runtime_route_identity(
    *,
    seal: _ExactProviderRuntimeRouteSeal,
    provider_id: str,
    provider_plugin_id: str,
    capability_name: str,
    risk_class: RiskClass,
    contract_steward_plugin_id: str,
    contract_id: str,
    contract_digest: str,
    require_context: bool,
) -> None:
    """Join an opaque route seal to one caller-owned value identity."""

    try:
        if type(seal) is not _ExactProviderRuntimeRouteSeal:
            raise ValueError
        expected = (
            require_non_empty("provider_id", provider_id),
            require_non_empty("provider_plugin_id", provider_plugin_id),
            require_non_empty("capability_name", capability_name),
            risk_class,
            require_non_empty("contract_steward_plugin_id", contract_steward_plugin_id),
            require_non_empty("contract_id", contract_id),
            validate_sha256_digest("contract_digest", contract_digest),
            require_context,
        )
        if (
            type(risk_class) is not RiskClass
            or type(require_context) is not bool
            or seal._identity != expected
        ):
            raise ValueError
    except _ExactProviderRuntimeRouteUnavailable:
        raise
    except AttributeError, IndexError, KeyError, TypeError, ValueError:
        raise _route_unavailable() from None


def _require_exact_provider_runtime_route_values(
    *,
    seal: _ExactProviderRuntimeRouteSeal,
    provider: ActiveCapabilityProviderDescriptor,
    activation: ActivatedPluginManifestDigest,
    sidecar: ProviderContractSidecarResult,
) -> None:
    """Join rematerialized dependency evidence to one exact runtime route."""

    try:
        if (
            type(seal) is not _ExactProviderRuntimeRouteSeal
            or type(provider) is not ActiveCapabilityProviderDescriptor
            or type(activation) is not ActivatedPluginManifestDigest
            or type(sidecar) is not ProviderContractSidecarResult
            or (
                provider.provider_id,
                provider.provider_plugin_id,
                provider.capability_name,
                provider.risk_class,
            )
            != seal._provider_snapshot
            or (
                activation.plugin_id,
                validate_sha256_digest("manifest_digest", activation.manifest_digest),
                validate_sha256_digest(
                    "runtime_artifact_revision",
                    activation.runtime_artifact_revision,
                ),
            )
            != seal._activation_snapshot
            or _sidecar_snapshot(sidecar) != seal._sidecar_snapshot
        ):
            raise ValueError
    except _ExactProviderRuntimeRouteUnavailable:
        raise
    except AttributeError, IndexError, KeyError, TypeError, ValueError:
        raise _route_unavailable() from None


def _resolve_exact_provider_runtime_route(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    identity: tuple[str, str, str, RiskClass, str, str, str, bool],
) -> _ExactProviderRuntimeRouteSeal:
    if type(runtime_snapshot) is not PluginRuntimeLoadingResult or type(identity) is not tuple:
        raise _route_unavailable()
    (
        provider_id,
        provider_plugin_id,
        capability_name,
        risk_class,
        steward_plugin_id,
        contract_id,
        contract_digest,
        require_context,
    ) = identity
    registry = object.__getattribute__(runtime_snapshot, "active_capabilities")
    if type(registry) is not ActiveCapabilityRegistry or not registry.sealed:
        raise _route_unavailable()

    provider_values = registry.descriptors_for(capability_name)
    provider = _exact_selected_entry(
        provider_values,
        selected_identity=(provider_id,),
        expected_type=ActiveCapabilityProviderDescriptor,
        identity_fields=("provider_id",),
    )
    provider_snapshot = (
        _field(provider, "provider_id"),
        _field(provider, "provider_plugin_id"),
        _field(provider, "capability_name"),
        _field(provider, "risk_class"),
    )
    if provider_snapshot != (provider_id, provider_plugin_id, capability_name, risk_class):
        raise _route_unavailable()

    activations = _runtime_tuple(runtime_snapshot, "activated_manifest_digests")
    activation = _exact_selected_entry(
        activations,
        selected_identity=(provider_plugin_id,),
        expected_type=ActivatedPluginManifestDigest,
        identity_fields=("plugin_id",),
    )
    activation_snapshot = (
        _field(activation, "plugin_id"),
        validate_sha256_digest("manifest_digest", _field(activation, "manifest_digest")),
        validate_sha256_digest(
            "runtime_artifact_revision",
            _field(activation, "runtime_artifact_revision"),
        ),
    )

    selected_sidecar_identity = (
        provider_id,
        provider_plugin_id,
        capability_name,
        steward_plugin_id,
        contract_id,
        contract_digest,
    )
    sidecars = _runtime_tuple(runtime_snapshot, "provider_contract_sidecars")
    sidecar = _exact_selected_entry(
        sidecars,
        selected_identity=selected_sidecar_identity,
        expected_type=ProviderContractSidecarResult,
        identity_fields=_SIDECAR_SELECTION_FIELDS,
    )
    sidecar_snapshot = _sidecar_snapshot(sidecar)
    if (
        sidecar_snapshot[:3] != (provider_id, provider_plugin_id, capability_name)
        or sidecar_snapshot[3:5] != activation_snapshot[1:]
        or sidecar_snapshot[5:] != (steward_plugin_id, contract_id, contract_digest)
    ):
        raise _route_unavailable()

    load_results = _runtime_tuple(runtime_snapshot, "plugin_results")
    load_result = _exact_selected_entry(
        load_results,
        selected_identity=(provider_plugin_id,),
        expected_type=PluginRuntimeLoadResult,
        identity_fields=("plugin_id",),
    )
    load_result_snapshot = _selected_load_result_snapshot(
        load_result,
        provider_id=provider_id,
        selected_sidecar=sidecar,
        selected_sidecar_snapshot=sidecar_snapshot,
    )
    if load_result_snapshot != (
        provider_plugin_id,
        PluginRuntimeLoadState.LOADED,
        1,
        1,
        1,
    ):
        raise _route_unavailable()

    handlers = _runtime_tuple(runtime_snapshot, "provider_handlers")
    handler = _exact_selected_entry(
        handlers,
        selected_identity=(provider_id, provider_plugin_id, capability_name),
        expected_type=ProviderHandlerReference,
        identity_fields=("provider_id", "provider_plugin_id", "capability_name"),
    )
    handler_callable = object.__getattribute__(handler, "handler")
    handler_snapshot = (
        _field(handler, "provider_id"),
        _field(handler, "provider_plugin_id"),
        _field(handler, "capability_name"),
        _field(handler, "accepts_context"),
    )
    if (
        handler_snapshot[:3] != (provider_id, provider_plugin_id, capability_name)
        or type(handler_snapshot[3]) is not bool
        or (require_context and not handler_snapshot[3])
        or not callable(handler_callable)
    ):
        raise _route_unavailable()

    registry_providers_by_capability = object.__getattribute__(
        registry,
        "_descriptors_by_capability",
    )
    registry_providers = registry_providers_by_capability.get(capability_name)
    if (
        type(registry_providers) is not set
        or sum(candidate is provider for candidate in registry_providers) != 1
    ):
        raise _route_unavailable()
    load_provider_ids = object.__getattribute__(load_result, "provider_ids")
    load_handler_ids = object.__getattribute__(load_result, "provider_handler_ids")
    load_sidecars = object.__getattribute__(load_result, "provider_contract_sidecars")
    return _ExactProviderRuntimeRouteSeal(
        _identity=identity,
        _provider=provider,
        _activation=activation,
        _sidecar=sidecar,
        _load_result=load_result,
        _handler=handler,
        _handler_callable=handler_callable,
        _provider_snapshot=provider_snapshot,
        _activation_snapshot=activation_snapshot,
        _sidecar_snapshot=sidecar_snapshot,
        _load_result_snapshot=load_result_snapshot,
        _handler_snapshot=handler_snapshot,
        _runtime_snapshot=runtime_snapshot,
        _registry=registry,
        _registry_providers_by_capability=registry_providers_by_capability,
        _registry_providers=registry_providers,
        _registry_provider_count=len(registry_providers),
        _activations=activations,
        _activation_index=_identity_index(activations, activation),
        _sidecars=sidecars,
        _sidecar_index=_identity_index(sidecars, sidecar),
        _load_results=load_results,
        _load_result_index=_identity_index(load_results, load_result),
        _handlers=handlers,
        _handler_index=_identity_index(handlers, handler),
        _load_provider_ids=load_provider_ids,
        _load_handler_ids=load_handler_ids,
        _load_sidecars=load_sidecars,
    )


def _identity_index(values: tuple[Any, ...], selected: object) -> int:
    matches = tuple(index for index, value in enumerate(values) if value is selected)
    if len(matches) != 1:
        raise _route_unavailable()
    return matches[0]


def _selected_load_result_snapshot(
    result: PluginRuntimeLoadResult,
    *,
    provider_id: str,
    selected_sidecar: ProviderContractSidecarResult,
    selected_sidecar_snapshot: tuple[str, str, str, str, str, str, str, str],
) -> tuple[str, PluginRuntimeLoadState, int, int, int]:
    provider_ids = object.__getattribute__(result, "provider_ids")
    provider_handler_ids = object.__getattribute__(result, "provider_handler_ids")
    sidecars = object.__getattribute__(result, "provider_contract_sidecars")
    if (
        type(provider_ids) is not tuple
        or type(provider_handler_ids) is not tuple
        or type(sidecars) is not tuple
    ):
        raise _route_unavailable()
    selected_value_count = 0
    selected_identity_count = 0
    for candidate in sidecars:
        if candidate is selected_sidecar:
            selected_identity_count += 1
        if type(candidate) is ProviderContractSidecarResult:
            if _sidecar_snapshot(candidate) == selected_sidecar_snapshot:
                selected_value_count += 1
            continue
        static_identity = _static_identity(candidate, _SIDECAR_SELECTION_FIELDS)
        if static_identity == (
            selected_sidecar_snapshot[0],
            selected_sidecar_snapshot[1],
            selected_sidecar_snapshot[2],
            selected_sidecar_snapshot[5],
            selected_sidecar_snapshot[6],
            selected_sidecar_snapshot[7],
        ):
            raise _route_unavailable()
    if selected_identity_count != 1 or selected_value_count != 1:
        raise _route_unavailable()
    return (
        _field(result, "plugin_id"),
        _field(result, "state"),
        sum(type(value) is str and value == provider_id for value in provider_ids),
        sum(type(value) is str and value == provider_id for value in provider_handler_ids),
        selected_value_count,
    )


def _sidecar_snapshot(
    sidecar: ProviderContractSidecarResult,
) -> tuple[str, str, str, str, str, str, str, str]:
    return (
        require_non_empty("provider_id", _field(sidecar, "provider_id")),
        require_non_empty("provider_plugin_id", _field(sidecar, "provider_plugin_id")),
        require_non_empty("capability_name", _field(sidecar, "capability_name")),
        validate_sha256_digest(
            "activated_manifest_digest",
            _field(sidecar, "activated_manifest_digest"),
        ),
        validate_sha256_digest(
            "runtime_artifact_revision",
            _field(sidecar, "runtime_artifact_revision"),
        ),
        require_non_empty("steward_plugin_id", _field(sidecar, "steward_plugin_id")),
        require_non_empty("contract_id", _field(sidecar, "contract_id")),
        validate_sha256_digest("contract_digest", _field(sidecar, "contract_digest")),
    )


_SIDECAR_SELECTION_FIELDS = (
    "provider_id",
    "provider_plugin_id",
    "capability_name",
    "steward_plugin_id",
    "contract_id",
    "contract_digest",
)


def _exact_selected_entry(
    values: Iterable[Any],
    *,
    selected_identity: tuple[Any, ...],
    expected_type: type[Any],
    identity_fields: tuple[str, ...],
) -> Any:
    matches: list[Any] = []
    for candidate in values:
        if type(candidate) is expected_type:
            if tuple(_field(candidate, name) for name in identity_fields) == selected_identity:
                matches.append(candidate)
            continue
        if _static_identity(candidate, identity_fields) == selected_identity:
            raise _route_unavailable()
    if len(matches) != 1:
        raise _route_unavailable()
    return matches[0]


def _runtime_tuple(
    runtime_snapshot: PluginRuntimeLoadingResult, field_name: str
) -> tuple[Any, ...]:
    value = object.__getattribute__(runtime_snapshot, field_name)
    if type(value) is not tuple:
        raise _route_unavailable()
    return value


def _field(value: Any, field_name: str) -> Any:
    try:
        return object.__getattribute__(value, field_name)
    except AttributeError, TypeError:
        raise _route_unavailable() from None


def _static_identity(value: Any, field_names: tuple[str, ...]) -> tuple[Any, ...] | None:
    identity: list[Any] = []
    for field_name in field_names:
        try:
            field_value = getattr_static(value, field_name)
        except Exception:
            return None
        if type(field_value) not in {str, bool, int, type(None), RiskClass, PluginRuntimeLoadState}:
            return None
        identity.append(field_value)
    return tuple(identity)


def _route_unavailable() -> _ExactProviderRuntimeRouteUnavailable:
    return _ExactProviderRuntimeRouteUnavailable(_EXACT_PROVIDER_RUNTIME_ROUTE_UNAVAILABLE_REASON)

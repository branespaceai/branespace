from branespace.app.services.extensions.runtime.facets.domain_record_facets import (
    DomainRecordExternalAuthorityDescriptor,
)
from branespace.app.services.extensions.runtime.facets.model_embedding_artifact_facets import (
    ModelEmbeddingProviderRuntimeArtifactFacet,
)
from branespace.app.services.extensions.runtime.facets.relevance_authority_local_readiness_facets import (
    RELEVANCE_AUTHORITY_LOCAL_READINESS_FACET_ID,
    RelevanceAuthorityLocalReadinessRuntimeFacet,
)
from branespace.app.services.extensions.runtime.facets.relevance_projection_planner_facets import (
    RELEVANCE_HOST_PROJECTION_PLANNER_FACET_ID,
    RelevanceHostProjectionPlannerRuntimeFacet,
)
from branespace.app.services.extensions.runtime.facets.relevance_projection_worker_facets import (
    RELEVANCE_HOST_PROJECTION_WORKER_FACET_ID,
    RELEVANCE_PLUGIN_LOCAL_PROJECTION_WORKER_FACET_ID,
    RelevanceProjectionWorkerRuntimeFacet,
)
from branespace.app.services.extensions.runtime.facets.relevance_provider_facets import (
    RelevanceProviderRouteSupport,
    RelevanceProviderRuntimeFacet,
)
from branespace.app.services.extensions.runtime.facets.requirement_normalization import (
    AgentRunSequentialWorkerRuntimeFacet,
)
from branespace.app.services.extensions.runtime.loading.commands import (
    record_plugin_runtime_observation,
)
from branespace.app.services.extensions.runtime.loading.dtos import (
    APP_LIFECYCLE_READY_SIGNAL,
    PLUGIN_RUNTIME_OBSERVATION_EVENT_SOURCE,
    PLUGIN_RUNTIME_OBSERVATION_RECORDED_EVENT_TYPE,
    ActivatedPluginManifestDigest,
    ActiveProviderInspectionResult,
    AppLifecycleHookDeliveryInspectionResult,
    AppLifecycleHookDescriptor,
    AppLifecycleHookInspectionResult,
    AppLifecycleSignalDeliveryInspectionResult,
    MemoryActiveGenerationPinResolverReference,
    ModelEmbeddingProviderAuthorityDescriptor,
    ModelInferenceProviderAuthorityDescriptor,
    ModelProviderAccountCatalogResolverReference,
    ModelProviderOptionsResolverReference,
    PluginRuntimeInspectionResult,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    PluginRuntimeObservationResult,
    ProviderContractSidecarResult,
    ProviderHandler,
    ProviderHandlerReference,
)
from branespace.app.services.extensions.runtime.loading.health import (
    CALLER_RUNTIME_FAILED_REASON,
    RUNTIME_ACTIVATION_UNCERTAIN_REASON,
    RUNTIME_LIFECYCLE_UNCERTAIN_REASON,
    RUNTIME_SOURCE_UNCERTAIN_REASON,
    plugin_runtime_contribution_failed,
    runtime_admission_unavailable_reason,
)
from branespace.app.services.extensions.runtime.loading.queries import (
    PluginRuntimeLoadingResult,
    handler_ready_active_capabilities,
    runtime_inspection_from_loading_result,
)
from branespace.app.services.extensions.runtime.loading.registration import (
    RuntimeRegistrationContext,
)
from branespace.app.services.extensions.runtime.loading.runtime_loading import (
    inspect_plugin_runtime_loading,
    load_plugin_runtime_providers,
)
from branespace.app.services.extensions.runtime.mounted.lifecycle import (
    AppLifecycleHookDeliveryResult,
    AppLifecycleHookDeliveryState,
    AppLifecycleHookHandlerReference,
    AppLifecycleSignalContext,
    AppLifecycleSignalDeliveryResult,
    PluginRuntimeObservationRecorder,
    deliver_app_lifecycle_ready,
)
from branespace.app.services.extensions.runtime.mounted.mount import (
    MountedPluginRuntime,
    current_runtime_loading_result,
    load_and_mount_plugin_runtime,
    mount_plugin_runtime,
)
from branespace.app.services.extensions.runtime.mounted.onboarding_expansion import (
    ONBOARDING_RUNTIME_EXPANSION_UNAVAILABLE,
    OnboardingRuntimeExpansionError,
    OnboardingRuntimeExpansionResult,
    expand_mounted_onboarding_runtime,
    load_ephemeral_onboarding_runtime,
    onboarding_runtime_plugin_ids,
)
from branespace.app.services.extensions.runtime.mounted.scopes import (
    PLUGIN_RUNTIME_OPERATION_SCOPE_UNAVAILABLE_REASON,
    PluginRuntimeOperationScope,
    PluginRuntimeOperationScopeRegistry,
    PluginRuntimeOperationScopeUnavailable,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_requirements import (
    AgentRunMemoryAwareRuntimeRequirementDescriptor,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunModelRequirementDescriptor,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_SINGLE_MOVE_MODEL_ONLY_EXECUTION_PROFILE,
)
from branespace.kernel.domain.models.model_inference_composites import (
    MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE,
    MODEL_INFERENCE_DOWNSTREAM_PROVIDER_ROLE,
    ModelInferenceDownstreamProviderRequirementDescriptor,
)

__all__ = [
    "AGENT_RUN_CAPABILITY_NAME",
    "AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE",
    "AGENT_RUN_SINGLE_MOVE_MODEL_ONLY_EXECUTION_PROFILE",
    "APP_LIFECYCLE_READY_SIGNAL",
    "CALLER_RUNTIME_FAILED_REASON",
    "MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE",
    "MODEL_INFERENCE_DOWNSTREAM_PROVIDER_ROLE",
    "PLUGIN_RUNTIME_OBSERVATION_EVENT_SOURCE",
    "PLUGIN_RUNTIME_OBSERVATION_RECORDED_EVENT_TYPE",
    "PLUGIN_RUNTIME_OPERATION_SCOPE_UNAVAILABLE_REASON",
    "RELEVANCE_AUTHORITY_LOCAL_READINESS_FACET_ID",
    "RELEVANCE_HOST_PROJECTION_PLANNER_FACET_ID",
    "RELEVANCE_HOST_PROJECTION_WORKER_FACET_ID",
    "RELEVANCE_PLUGIN_LOCAL_PROJECTION_WORKER_FACET_ID",
    "ActivatedPluginManifestDigest",
    "AppLifecycleHookDescriptor",
    "AppLifecycleHookDeliveryInspectionResult",
    "AppLifecycleHookDeliveryResult",
    "AppLifecycleHookDeliveryState",
    "AppLifecycleHookHandlerReference",
    "AppLifecycleHookInspectionResult",
    "AppLifecycleSignalDeliveryInspectionResult",
    "AppLifecycleSignalDeliveryResult",
    "AppLifecycleSignalContext",
    "ActiveProviderInspectionResult",
    "AgentRunModelRequirementDescriptor",
    "AgentRunMemoryAwareRuntimeRequirementDescriptor",
    "AgentRunSequentialWorkerRuntimeFacet",
    "DomainRecordExternalAuthorityDescriptor",
    "MemoryActiveGenerationPinResolverReference",
    "ModelEmbeddingProviderAuthorityDescriptor",
    "ModelEmbeddingProviderRuntimeArtifactFacet",
    "ModelInferenceDownstreamProviderRequirementDescriptor",
    "ModelInferenceProviderAuthorityDescriptor",
    "ModelProviderAccountCatalogResolverReference",
    "ModelProviderOptionsResolverReference",
    "RelevanceAuthorityLocalReadinessRuntimeFacet",
    "RelevanceHostProjectionPlannerRuntimeFacet",
    "RelevanceProviderRouteSupport",
    "RelevanceProviderRuntimeFacet",
    "RelevanceProjectionWorkerRuntimeFacet",
    "PluginRuntimeInspectionResult",
    "PluginRuntimeLoadingResult",
    "PluginRuntimeLoadResult",
    "PluginRuntimeLoadState",
    "PluginRuntimeObservationRecorder",
    "PluginRuntimeObservationResult",
    "PluginRuntimeOperationScope",
    "PluginRuntimeOperationScopeRegistry",
    "PluginRuntimeOperationScopeUnavailable",
    "ProviderContractSidecarResult",
    "ProviderHandler",
    "ProviderHandlerReference",
    "RUNTIME_ACTIVATION_UNCERTAIN_REASON",
    "RUNTIME_LIFECYCLE_UNCERTAIN_REASON",
    "RUNTIME_SOURCE_UNCERTAIN_REASON",
    "RuntimeRegistrationContext",
    "MountedPluginRuntime",
    "ONBOARDING_RUNTIME_EXPANSION_UNAVAILABLE",
    "ONBOARDING_RUNTIME_PLUGIN_IDS",
    "OnboardingRuntimeExpansionError",
    "OnboardingRuntimeExpansionResult",
    "deliver_app_lifecycle_ready",
    "current_runtime_loading_result",
    "expand_mounted_onboarding_runtime",
    "load_ephemeral_onboarding_runtime",
    "onboarding_runtime_plugin_ids",
    "handler_ready_active_capabilities",
    "inspect_plugin_runtime_loading",
    "load_and_mount_plugin_runtime",
    "load_plugin_runtime_providers",
    "mount_plugin_runtime",
    "plugin_runtime_contribution_failed",
    "record_plugin_runtime_observation",
    "runtime_inspection_from_loading_result",
    "runtime_admission_unavailable_reason",
]


def __getattr__(name: str):
    if name == "ONBOARDING_RUNTIME_PLUGIN_IDS":
        return onboarding_runtime_plugin_ids()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

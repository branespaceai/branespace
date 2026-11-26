from __future__ import annotations

import inspect
import keyword
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from enum import StrEnum
from pathlib import Path
from typing import Any

from branespace.kernel.domain.agents.memory_aware.memory_aware_requirements import (
    AgentRunMemoryAwareRuntimeRequirementDescriptor,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunModelRequirementDescriptor,
)
from branespace.kernel.domain.model_context.budgets import ModelContextFacts
from branespace.kernel.domain.models.model_inference_composites import (
    ModelInferenceDownstreamProviderRequirementDescriptor,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActivePluginDescriptor,
)

APP_LIFECYCLE_READY_SIGNAL = "app.lifecycle.ready"
PLUGIN_RUNTIME_OBSERVATION_RECORDED_EVENT_TYPE = "kernel.plugin.runtime.observation.recorded"
PLUGIN_RUNTIME_OBSERVATION_EVENT_SOURCE = "kernel.plugins.runtime"
_SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")


class PluginRuntimeLoadState(StrEnum):
    LOADED = "loaded"
    SKIPPED_NOT_ACTIVATED = "skipped_not_activated"
    SKIPPED_NO_RUNTIME_ENTRYPOINT = "skipped_no_runtime_entrypoint"
    FAILED_IMPORT = "failed_import"
    FAILED_ENTRYPOINT = "failed_entrypoint"
    FAILED_PROVIDER_VALIDATION = "failed_provider_validation"


@dataclass(frozen=True)
class ActivatedPluginManifestDigest:
    plugin_id: str
    manifest_digest: str
    runtime_artifact_revision: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "plugin_id", require_non_empty("plugin_id", self.plugin_id))
        object.__setattr__(
            self,
            "manifest_digest",
            validate_sha256_digest("manifest_digest", self.manifest_digest),
        )
        if self.runtime_artifact_revision is not None:
            object.__setattr__(
                self,
                "runtime_artifact_revision",
                validate_sha256_digest(
                    "runtime_artifact_revision",
                    self.runtime_artifact_revision,
                ),
            )


@dataclass(frozen=True)
class AppLifecycleHookDescriptor:
    hook_id: str
    hook_plugin_id: str
    signal_name: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "hook_id", require_non_empty("hook_id", self.hook_id))
        object.__setattr__(
            self,
            "hook_plugin_id",
            require_non_empty("hook_plugin_id", self.hook_plugin_id),
        )
        object.__setattr__(
            self,
            "signal_name",
            validate_app_lifecycle_signal(self.signal_name),
        )


ProviderHandler = Callable[..., Any]


@dataclass(frozen=True)
class ProviderHandlerReference:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    handler: ProviderHandler
    accepts_context: bool = False
    model_request_preparer: Callable[[Any, Any], Any] | None = field(default=None, repr=False)
    static_model_context: tuple[ModelContextFacts, str] | None = field(default=None, kw_only=True)
    _runtime_artifact_snapshot: object | None = field(
        default=None,
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "provider_id",
            require_non_empty("provider_id", self.provider_id),
        )
        object.__setattr__(
            self,
            "provider_plugin_id",
            require_non_empty("provider_plugin_id", self.provider_plugin_id),
        )
        object.__setattr__(
            self,
            "capability_name",
            require_non_empty("capability_name", self.capability_name),
        )
        if not callable(self.handler):
            raise TypeError("provider handler must be callable.")
        if self.model_request_preparer is not None:
            if self.capability_name != "model.infer":
                raise TypeError("model request preparation requires model.infer")
            validate_model_provider_options_resolver(self.model_request_preparer)
        if self.static_model_context is not None:
            metadata = self.static_model_context
            if (
                self.model_request_preparer is None
                or type(metadata) is not tuple
                or len(metadata) != 2
                or type(metadata[0]) is not ModelContextFacts
            ):
                raise TypeError(
                    "Static model context requires an inference preparer and model facts."
                )
            facts = replace(metadata[0])
            if facts.requires_runtime_allocation or facts.runtime_context_tokens is not None:
                raise ValueError("Runtime allocation must be discovered for the selected model.")
            method = require_non_empty("accounting_method", metadata[1])
            object.__setattr__(self, "static_model_context", (facts, method))

        object.__setattr__(
            self,
            "accepts_context",
            provider_handler_accepts_context(self.handler),
        )


@dataclass(frozen=True, slots=True, repr=False)
class AgentRunSequentialWorkerHandlerDeclaration:
    provider_id: str
    provider_plugin_id: str
    execution_profile: str
    staged_module_name: str
    handler_name: str
    schema_id: str
    schema_version: int
    host_derived_tool_leaf_requirements: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "provider_id", require_non_empty("provider_id", self.provider_id))
        object.__setattr__(
            self,
            "provider_plugin_id",
            require_non_empty("provider_plugin_id", self.provider_plugin_id),
        )
        object.__setattr__(
            self,
            "execution_profile",
            require_non_empty("execution_profile", self.execution_profile),
        )
        object.__setattr__(self, "schema_id", require_non_empty("schema_id", self.schema_id))
        if type(self.schema_version) is not int or self.schema_version <= 0:
            raise ValueError("schema_version must be a positive integer.")
        if type(self.host_derived_tool_leaf_requirements) is not bool:
            raise ValueError("worker leaf requirement opt-in must be an exact boolean.")
        if self.host_derived_tool_leaf_requirements != (
            self.schema_id == "agent.run.worker_handler.sequential.v2"
        ):
            raise ValueError("worker leaf requirement opt-in requires the exact v2 facet.")
        object.__setattr__(
            self,
            "staged_module_name",
            validate_staged_module_name(self.staged_module_name),
        )
        object.__setattr__(self, "handler_name", validate_handler_name(self.handler_name))

    @property
    def payload(self) -> dict[str, Any]:
        value = {
            "schema_id": self.schema_id,
            "schema_version": self.schema_version,
            "provider_id": self.provider_id,
            "provider_plugin_id": self.provider_plugin_id,
            "execution_profile": self.execution_profile,
            "staged_module_name": self.staged_module_name,
            "handler_name": self.handler_name,
        }
        if self.host_derived_tool_leaf_requirements:
            value["host_derived_tool_leaf_requirements"] = True
        return value

    def __repr__(self) -> str:
        return "<sequential agent worker handler declaration>"


@dataclass(frozen=True)
class ModelInferenceProviderAuthorityDescriptor:
    provider_id: str
    provider_plugin_id: str
    provider_class: str
    data_egress_class: str
    connection_type_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "provider_id", require_non_empty("provider_id", self.provider_id))
        object.__setattr__(
            self,
            "provider_plugin_id",
            require_non_empty("provider_plugin_id", self.provider_plugin_id),
        )
        object.__setattr__(
            self,
            "provider_class",
            require_non_empty("provider_class", self.provider_class),
        )
        object.__setattr__(
            self,
            "data_egress_class",
            require_non_empty("data_egress_class", self.data_egress_class),
        )
        if self.connection_type_id is not None:
            object.__setattr__(
                self,
                "connection_type_id",
                require_non_empty("connection_type_id", self.connection_type_id),
            )


@dataclass(frozen=True)
class ModelEmbeddingProviderAuthorityDescriptor:
    provider_id: str
    provider_plugin_id: str
    provider_class: str
    data_egress_class: str
    connection_type_id: str | None = None

    def __post_init__(self) -> None:
        provider_id = require_non_empty("provider_id", self.provider_id)
        provider_plugin_id = require_non_empty(
            "provider_plugin_id",
            self.provider_plugin_id,
        )
        provider_class = require_non_empty("provider_class", self.provider_class)
        data_egress_class = require_non_empty(
            "data_egress_class",
            self.data_egress_class,
        )
        connection_type_id = self.connection_type_id
        if connection_type_id is not None:
            connection_type_id = require_non_empty(
                "connection_type_id",
                connection_type_id,
            )
        object.__setattr__(self, "provider_id", provider_id)
        object.__setattr__(self, "provider_plugin_id", provider_plugin_id)
        object.__setattr__(self, "provider_class", provider_class)
        object.__setattr__(self, "data_egress_class", data_egress_class)
        object.__setattr__(self, "connection_type_id", connection_type_id)


ModelProviderOptionsResolver = Callable[[Any, Any], Any]


@dataclass(frozen=True)
class ModelProviderOptionsResolverReference:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    resolver: ModelProviderOptionsResolver = field(repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "provider_id",
            require_non_empty("provider_id", self.provider_id),
        )
        object.__setattr__(
            self,
            "provider_plugin_id",
            require_non_empty("provider_plugin_id", self.provider_plugin_id),
        )
        object.__setattr__(
            self,
            "capability_name",
            require_non_empty("capability_name", self.capability_name),
        )
        validate_model_provider_options_resolver(self.resolver)

    def resolve(self, query: Any, context: Any) -> Any:
        return self.resolver(query, context)


ModelProviderAccountCatalogResolver = Callable[[Any, Any], Any]


@dataclass(frozen=True)
class ModelProviderAccountCatalogResolverReference:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    resolver: ModelProviderAccountCatalogResolver = field(repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "provider_id",
            require_non_empty("provider_id", self.provider_id),
        )
        object.__setattr__(
            self,
            "provider_plugin_id",
            require_non_empty("provider_plugin_id", self.provider_plugin_id),
        )
        object.__setattr__(
            self,
            "capability_name",
            require_non_empty("capability_name", self.capability_name),
        )
        validate_model_provider_account_catalog_resolver(self.resolver)

    def resolve(self, query: Any, context: Any) -> Any:
        return self.resolver(query, context)


MemoryActiveGenerationPinResolver = Callable[[Any, Any], Any]


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class MemoryActiveGenerationPinResolverReference:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    resolver: MemoryActiveGenerationPinResolver = field(repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "provider_id",
            require_non_empty("provider_id", self.provider_id),
        )
        object.__setattr__(
            self,
            "provider_plugin_id",
            require_non_empty("provider_plugin_id", self.provider_plugin_id),
        )
        object.__setattr__(
            self,
            "capability_name",
            require_non_empty("capability_name", self.capability_name),
        )
        validate_memory_active_generation_pin_resolver(self.resolver)

    def resolve(self, query: Any, context: Any) -> Any:
        return self.resolver(query, context)

    def __repr__(self) -> str:
        return "<Memory active-generation pin reference>"


@dataclass(frozen=True)
class AppLifecycleHookInspectionResult:
    hook_id: str
    hook_plugin_id: str
    signal_name: str


@dataclass(frozen=True)
class AppLifecycleHookDeliveryInspectionResult:
    hook_id: str
    hook_plugin_id: str
    signal_name: str
    state: str
    detail: str


@dataclass(frozen=True)
class AppLifecycleSignalDeliveryInspectionResult:
    signal_name: str
    delivered_count: int
    skipped_count: int
    failed_count: int
    hook_results: tuple[AppLifecycleHookDeliveryInspectionResult, ...]


@dataclass(frozen=True)
class PluginRuntimeObservationResult:
    event_id: str
    sequence: int


@dataclass(frozen=True)
class ProviderContractSidecarResult:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    activated_manifest_digest: str
    runtime_artifact_revision: str
    steward_plugin_id: str
    contract_id: str
    contract_digest: str

    def __post_init__(self) -> None:
        for field_name in (
            "provider_id",
            "provider_plugin_id",
            "capability_name",
            "steward_plugin_id",
            "contract_id",
        ):
            object.__setattr__(
                self,
                field_name,
                require_non_empty(field_name, getattr(self, field_name)),
            )
        for field_name in (
            "activated_manifest_digest",
            "runtime_artifact_revision",
            "contract_digest",
        ):
            object.__setattr__(
                self,
                field_name,
                validate_sha256_digest(field_name, getattr(self, field_name)),
            )


@dataclass(frozen=True)
class PluginRuntimeLoadResult:
    plugin_id: str
    state: PluginRuntimeLoadState
    detail: str
    provider_ids: tuple[str, ...] = ()
    provider_handler_ids: tuple[str, ...] = ()
    provider_contract_sidecars: tuple[ProviderContractSidecarResult, ...] = ()
    _agent_run_sequential_worker_facets: tuple[Any, ...] = field(
        default=(),
        repr=False,
        compare=False,
    )
    _model_provider_account_catalog_resolvers: tuple[
        ModelProviderAccountCatalogResolverReference, ...
    ] = field(default=(), repr=False, compare=False)
    _agent_tool_authorities: tuple[Any, ...] = field(default=(), repr=False, compare=False)
    _function_tool_contributions: tuple[Any, ...] = field(default=(), repr=False, compare=False)
    _authorization_profiles: tuple[Any, ...] = field(default=(), repr=False, compare=False)
    _authorization_metadata_adapters: tuple[Any, ...] = field(default=(), repr=False, compare=False)
    _authorization_resources: tuple[Any, ...] = field(default=(), repr=False, compare=False)
    _agent_tool_provider_option_resolvers: tuple[Any, ...] = field(
        default=(),
        repr=False,
        compare=False,
    )
    _domain_record_external_authorities: tuple[Any, ...] = field(
        default=(),
        repr=False,
        compare=False,
    )
    _relevance_provider_runtime_facets: tuple[Any, ...] = field(
        default=(),
        repr=False,
        compare=False,
    )
    _relevance_host_projection_planner_runtime_facets: tuple[Any, ...] = field(
        default=(),
        repr=False,
        compare=False,
    )
    _relevance_projection_worker_runtime_facets: tuple[Any, ...] = field(
        default=(),
        repr=False,
        compare=False,
    )
    _relevance_authority_local_readiness_runtime_facets: tuple[Any, ...] = field(
        default=(),
        repr=False,
        compare=False,
    )

    @classmethod
    def no_runtime_entrypoint(cls, plugin_id: str) -> PluginRuntimeLoadResult:
        return cls(
            plugin_id=plugin_id,
            state=PluginRuntimeLoadState.SKIPPED_NO_RUNTIME_ENTRYPOINT,
            detail="activated plugin has no python runtime entrypoint",
        )

    @property
    def agent_run_sequential_worker_facets(self) -> tuple[Any, ...]:
        """Private process-local facets; inspection projections always clear them."""
        return self._agent_run_sequential_worker_facets

    @property
    def model_provider_account_catalog_resolvers(
        self,
    ) -> tuple[ModelProviderAccountCatalogResolverReference, ...]:
        """Private process-local catalog callbacks; inspection projections clear them."""

        return self._model_provider_account_catalog_resolvers

    @property
    def agent_tool_authorities(self) -> tuple[Any, ...]:
        return self._agent_tool_authorities

    @property
    def agent_tool_provider_option_resolvers(self) -> tuple[Any, ...]:
        return self._agent_tool_provider_option_resolvers

    @property
    def domain_record_external_authorities(self) -> tuple[Any, ...]:
        return self._domain_record_external_authorities

    @property
    def relevance_provider_runtime_facets(self) -> tuple[Any, ...]:
        """Private process-local relevance proof; inspection projections clear it."""

        return self._relevance_provider_runtime_facets

    @property
    def relevance_host_projection_planner_runtime_facets(self) -> tuple[Any, ...]:
        """Private process-local planning authority; inspection clears it."""

        return self._relevance_host_projection_planner_runtime_facets

    @property
    def relevance_projection_worker_runtime_facets(self) -> tuple[Any, ...]:
        """Private process-local maintenance authority; inspection clears it."""

        return self._relevance_projection_worker_runtime_facets

    @property
    def relevance_authority_local_readiness_runtime_facets(self) -> tuple[Any, ...]:
        """Private process-local readiness authority; inspection clears it."""

        return self._relevance_authority_local_readiness_runtime_facets


@dataclass(frozen=True)
class RuntimeContribution:
    """One callback-rich load result retained only through runtime publication."""

    plugin_result: PluginRuntimeLoadResult
    active_plugin: ActivePluginDescriptor
    provider_descriptors: tuple[ActiveCapabilityProviderDescriptor, ...]
    provider_handlers: tuple[ProviderHandlerReference, ...]
    model_inference_authorities: tuple[ModelInferenceProviderAuthorityDescriptor, ...]
    model_inference_downstream_requirements: tuple[
        ModelInferenceDownstreamProviderRequirementDescriptor, ...
    ]
    app_lifecycle_hook_descriptors: tuple[AppLifecycleHookDescriptor, ...]
    app_lifecycle_hook_handlers: tuple[Any, ...]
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
    computer_provider_runtime_facets: tuple[Any, ...] = ()
    agent_run_sequential_worker_facets: tuple[Any, ...] = ()
    model_embedding_runtime_artifact_facets: tuple[Any, ...] = ()
    relevance_provider_runtime_facets: tuple[Any, ...] = ()
    relevance_host_projection_planner_runtime_facets: tuple[Any, ...] = ()
    relevance_projection_worker_runtime_facets: tuple[Any, ...] = ()
    relevance_authority_local_readiness_runtime_facets: tuple[Any, ...] = ()


@dataclass(frozen=True)
class ActiveProviderInspectionResult:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    risk_class: str
    handler_registered: bool = False
    handler_accepts_context: bool = False


@dataclass(frozen=True)
class PluginRuntimeInspectionResult:
    source_roots: tuple[Path, ...]
    source_error_count: int
    source_conflict_count: int
    lifecycle_error: str | None
    activation_error: str | None
    plugin_results: tuple[PluginRuntimeLoadResult, ...]
    loaded_plugin_count: int
    skipped_not_activated_count: int
    skipped_no_runtime_entrypoint_count: int
    failed_import_count: int
    failed_entrypoint_count: int
    failed_provider_validation_count: int
    active_provider_count: int
    active_providers: tuple[ActiveProviderInspectionResult, ...]
    app_lifecycle_hook_count: int
    app_lifecycle_hooks: tuple[AppLifecycleHookInspectionResult, ...]
    provider_handler_count: int = 0
    provider_contract_sidecar_count: int = 0
    provider_contract_sidecar_omitted_count: int = 0
    provider_contract_sidecars: tuple[ProviderContractSidecarResult, ...] = ()
    activated_plugin_count: int = 0
    activated_plugin_omitted_count: int = 0
    activated_plugins: tuple[ActivatedPluginManifestDigest, ...] = ()
    started: bool = False
    app_lifecycle_ready_delivery: AppLifecycleSignalDeliveryInspectionResult | None = None


def require_non_empty(field_name: str, value: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string.")
    value = value if type(value) is str else str.__str__(value)
    if type(value) is not str or value != value.strip() or not value:
        raise ValueError(f"{field_name} must not be empty or padded.")
    return value


def validate_staged_module_name(value: str) -> str:
    module_name = require_non_empty("staged_module_name", value)
    parts = module_name.split(".")
    if any(not part.isidentifier() or keyword.iskeyword(part) for part in parts):
        raise ValueError("staged_module_name must be an exact dotted Python module name.")
    return module_name


def validate_handler_name(value: str) -> str:
    handler_name = require_non_empty("handler_name", value)
    if not handler_name.isidentifier() or keyword.iskeyword(handler_name):
        raise ValueError("handler_name must be an exact Python function name.")
    return handler_name


def validate_sha256_digest(field_name: str, value: str) -> str:
    value = require_non_empty(field_name, value)
    if _SHA256_DIGEST_PATTERN.fullmatch(value) is None:
        raise ValueError(f"{field_name} must be a lowercase SHA-256 digest.")
    return value


def validate_app_lifecycle_signal(signal_name: str) -> str:
    signal_name = require_non_empty("signal_name", signal_name)
    if signal_name != APP_LIFECYCLE_READY_SIGNAL:
        raise ValueError("app lifecycle signal is not supported.")
    return signal_name


def validate_model_provider_options_resolver(
    resolver: ModelProviderOptionsResolver,
) -> None:
    if not callable(resolver):
        raise TypeError("model provider options resolver must be callable.")
    if inspect.iscoroutinefunction(resolver):
        raise TypeError("model provider options resolver must be synchronous.")
    try:
        signature = inspect.signature(resolver)
    except (TypeError, ValueError) as exc:
        raise TypeError("model provider options resolver signature must be inspectable.") from exc
    parameters = tuple(signature.parameters.values())
    if len(parameters) != 2 or any(
        parameter.kind
        not in {
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        }
        or parameter.default is not inspect.Parameter.empty
        for parameter in parameters
    ):
        raise TypeError("model provider options resolver must accept exactly query and context.")


def validate_model_provider_account_catalog_resolver(
    resolver: ModelProviderAccountCatalogResolver,
) -> None:
    if not callable(resolver):
        raise TypeError("model provider account catalog resolver must be callable.")
    if inspect.iscoroutinefunction(resolver):
        raise TypeError("model provider account catalog resolver must be synchronous.")
    try:
        signature = inspect.signature(resolver)
    except (TypeError, ValueError) as exc:
        raise TypeError(
            "model provider account catalog resolver signature must be inspectable."
        ) from exc
    parameters = tuple(signature.parameters.values())
    if len(parameters) != 2 or any(
        parameter.kind
        not in {
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        }
        or parameter.default is not inspect.Parameter.empty
        for parameter in parameters
    ):
        raise TypeError(
            "model provider account catalog resolver must accept exactly query and context."
        )


def validate_memory_active_generation_pin_resolver(
    resolver: MemoryActiveGenerationPinResolver,
) -> None:
    if not callable(resolver):
        raise TypeError("Memory active-generation pin resolver must be callable.")
    declared_call = inspect.getattr_static(type(resolver), "__call__", None)
    if inspect.iscoroutinefunction(resolver) or inspect.iscoroutinefunction(declared_call):
        raise TypeError("Memory active-generation pin resolver must be synchronous.")
    try:
        signature = inspect.signature(resolver)
    except (TypeError, ValueError) as exc:
        raise TypeError(
            "Memory active-generation pin resolver signature must be inspectable."
        ) from exc
    parameters = tuple(signature.parameters.values())
    if len(parameters) != 2 or any(
        parameter.kind
        not in {
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        }
        or parameter.default is not inspect.Parameter.empty
        for parameter in parameters
    ):
        raise TypeError(
            "Memory active-generation pin resolver must accept exactly query and context."
        )


def provider_handler_accepts_context(handler: ProviderHandler) -> bool:
    try:
        signature = inspect.signature(handler)
    except (TypeError, ValueError) as exc:
        raise TypeError("provider handler signature must be inspectable.") from exc

    positional = [
        parameter
        for parameter in signature.parameters.values()
        if parameter.kind
        in {
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        }
    ]
    required_positional = [
        parameter for parameter in positional if parameter.default is inspect.Parameter.empty
    ]
    required_keyword_only = [
        parameter
        for parameter in signature.parameters.values()
        if parameter.kind is inspect.Parameter.KEYWORD_ONLY
        and parameter.default is inspect.Parameter.empty
    ]
    has_varargs = any(
        parameter.kind is inspect.Parameter.VAR_POSITIONAL
        for parameter in signature.parameters.values()
    )
    has_varkwargs = any(
        parameter.kind is inspect.Parameter.VAR_KEYWORD
        for parameter in signature.parameters.values()
    )

    if required_keyword_only:
        raise TypeError("provider handler must not require keyword-only arguments.")
    if len(required_positional) > 2:
        raise TypeError("provider handler must accept request or request and context.")
    if has_varargs and has_varkwargs and len(required_positional) == 0:
        return False
    if len(required_positional) == 1:
        return False
    if len(required_positional) == 2:
        return True
    raise TypeError("provider handler must accept request or request and context.")

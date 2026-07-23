from __future__ import annotations

import importlib
import importlib.abc
import importlib.util
import inspect
import sys
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import closing, contextmanager, nullcontext, suppress
from dataclasses import dataclass, field, replace
from functools import wraps
from pathlib import Path
from types import CodeType, ModuleType
from typing import Any

from branespace.app.runtime.plugin_runtime_artifacts import (
    PluginRuntimeArtifactError,
    PluginRuntimeArtifactSnapshot,
    snapshot_plugin_runtime_artifact_stage,
    verify_plugin_runtime_artifact_stage,
)
from branespace.app.runtime.plugin_sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.services.plugins.queries import (
    activation_statuses_for_home,
    lifecycle_records_for_home,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.kernel.domain.agent_runs import (
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_SINGLE_MOVE_MODEL_ONLY_EXECUTION_PROFILE,
    AgentRunContractValidationError,
    AgentRunModelRequirementDescriptor,
)
from branespace.kernel.domain.capability_contracts import CapabilityContractReferenceDirection
from branespace.kernel.domain.computer_resource_bindings import (
    COMPUTER_RESOURCE_MAX_MOUNTED_DESCRIPTORS,
)
from branespace.kernel.domain.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    COMPUTER_EXECUTE_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.memory_aware_agent_runs import (
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
    AgentRunMemoryAwareContractValidationError,
    AgentRunMemoryAwareRuntimeRequirementDescriptor,
)
from branespace.kernel.domain.memory_operations import (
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
from branespace.kernel.domain.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_CONTRACT_DIGEST,
    MODEL_EMBED_CONTRACT_ID,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.model_embedding_authority import ModelEmbeddingAuthorityScope
from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.model_inference_authority import (
    DATA_EGRESS_CLASS_DELEGATED,
    PROVIDER_CLASS_COMPOSITE_MODEL,
    ModelInferenceAuthorityScope,
)
from branespace.kernel.domain.model_inference_composites import (
    MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE,
    ModelInferenceCompositeValidationError,
    ModelInferenceDownstreamProviderRequirementDescriptor,
)
from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.services.capabilities.provider_contracts import (
    ProviderContractClaim,
    ProviderContractSidecarValidationError,
    materialize_provider_contract_sidecars,
    provider_contract_identity,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
    CapabilityRegistrationError,
)
from branespace.kernel.services.plugins.activated_contracts import (
    ActivatedPluginManifest,
    currently_activated_plugin_manifests,
)
from branespace.kernel.services.plugins.capability_contract_catalog import (
    CapabilityContractCatalogError,
    DeclaredCapabilityContractCatalog,
)
from branespace.kernel.services.plugins.source_catalog import SourcePluginRecord

from .computer_facets import (
    ComputerExecutionHandlerRegistration,
    ComputerProviderRuntimeFacet,
    ComputerProviderRuntimeFacetValidationError,
    ComputerResourceResolverReference,
    materialize_computer_provider_runtime_facets,
    rematerialize_computer_resource_resolver_reference,
    validate_computer_execution_handler,
)
from .dtos import (
    PLUGIN_RUNTIME_OBSERVATION_EVENT_SOURCE,
    PLUGIN_RUNTIME_OBSERVATION_RECORDED_EVENT_TYPE,
    ActivatedPluginManifestDigest,
    ActiveProviderInspectionResult,
    AppLifecycleHookDescriptor,
    AppLifecycleHookInspectionResult,
    MemoryActiveGenerationPinResolverReference,
    ModelEmbeddingProviderAuthorityDescriptor,
    ModelInferenceProviderAuthorityDescriptor,
    ModelProviderOptionsResolverReference,
    PluginRuntimeInspectionResult,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    PluginRuntimeObservationResult,
    ProviderContractSidecarResult,
    ProviderHandler,
    ProviderHandlerReference,
    require_non_empty,
    validate_app_lifecycle_signal,
)
from .lifecycle import AppLifecycleHookHandler, AppLifecycleHookHandlerReference

_PLUGIN_RUNTIME_IMPORT_LOCK = threading.RLock()
RUNTIME_INSPECTION_IDENTITY_RECORD_LIMIT = 4_096
RUNTIME_INSPECTION_IDENTITY_BYTE_LIMIT = 1_048_576
_MODEL_EMBED_RUNTIME_VALIDATION_VECTOR_SPACE_DIGEST = "sha256:" + "0" * 64
_MEMORY_ACTIVE_GENERATION_PIN_CAPABILITIES = frozenset(
    (
        MEMORY_OBSERVE_CAPABILITY_NAME,
        MEMORY_RECALL_CAPABILITY_NAME,
        MEMORY_REVECTORIZE_CAPABILITY_NAME,
    )
)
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
class RuntimeRegistrationContext:
    plugin_id: str
    _provider_descriptors: list[ActiveCapabilityProviderDescriptor] = field(
        default_factory=list,
        init=False,
    )
    _provider_handlers: list[ProviderHandlerReference] = field(
        default_factory=list,
        init=False,
    )
    _provider_contract_claims: list[ProviderContractClaim] = field(
        default_factory=list,
        init=False,
    )
    _model_inference_authorities: list[ModelInferenceProviderAuthorityDescriptor] = field(
        default_factory=list,
        init=False,
    )
    _model_embedding_authorities: list[ModelEmbeddingProviderAuthorityDescriptor] = field(
        default_factory=list,
        init=False,
    )
    _model_provider_option_resolvers: list[ModelProviderOptionsResolverReference] = field(
        default_factory=list,
        init=False,
    )
    _memory_active_generation_pin_resolvers: list[MemoryActiveGenerationPinResolverReference] = (
        field(
            default_factory=list,
            init=False,
        )
    )
    _computer_resource_resolvers: list[ComputerResourceResolverReference] = field(
        default_factory=list,
        init=False,
    )
    _model_inference_downstream_requirements: list[
        ModelInferenceDownstreamProviderRequirementDescriptor
    ] = field(
        default_factory=list,
        init=False,
    )
    _agent_run_model_requirements: list[AgentRunModelRequirementDescriptor] = field(
        default_factory=list,
        init=False,
    )
    _agent_run_memory_aware_requirements: list[AgentRunMemoryAwareRuntimeRequirementDescriptor] = (
        field(
            default_factory=list,
            init=False,
        )
    )
    _app_lifecycle_hook_descriptors: list[AppLifecycleHookDescriptor] = field(
        default_factory=list,
        init=False,
    )
    _app_lifecycle_hook_handlers: list[AppLifecycleHookHandlerReference] = field(
        default_factory=list,
        init=False,
    )

    @property
    def provider_descriptors(self) -> tuple[ActiveCapabilityProviderDescriptor, ...]:
        return tuple(self._provider_descriptors)

    @property
    def provider_handlers(self) -> tuple[ProviderHandlerReference, ...]:
        return tuple(self._provider_handlers)

    @property
    def provider_contract_claims(self) -> tuple[ProviderContractClaim, ...]:
        return tuple(self._provider_contract_claims)

    @property
    def model_inference_authorities(
        self,
    ) -> tuple[ModelInferenceProviderAuthorityDescriptor, ...]:
        return tuple(self._model_inference_authorities)

    @property
    def model_embedding_authorities(
        self,
    ) -> tuple[ModelEmbeddingProviderAuthorityDescriptor, ...]:
        return tuple(self._model_embedding_authorities)

    @property
    def model_provider_option_resolvers(
        self,
    ) -> tuple[ModelProviderOptionsResolverReference, ...]:
        return tuple(self._model_provider_option_resolvers)

    @property
    def memory_active_generation_pin_resolvers(
        self,
    ) -> tuple[MemoryActiveGenerationPinResolverReference, ...]:
        return tuple(self._memory_active_generation_pin_resolvers)

    @property
    def computer_resource_resolvers(self) -> tuple[ComputerResourceResolverReference, ...]:
        return tuple(self._computer_resource_resolvers)

    @property
    def model_inference_downstream_requirements(
        self,
    ) -> tuple[ModelInferenceDownstreamProviderRequirementDescriptor, ...]:
        return tuple(self._model_inference_downstream_requirements)

    @property
    def agent_run_model_requirements(
        self,
    ) -> tuple[AgentRunModelRequirementDescriptor, ...]:
        return tuple(self._agent_run_model_requirements)

    @property
    def agent_run_memory_aware_requirements(
        self,
    ) -> tuple[AgentRunMemoryAwareRuntimeRequirementDescriptor, ...]:
        return tuple(self._agent_run_memory_aware_requirements)

    @property
    def app_lifecycle_hook_descriptors(self) -> tuple[AppLifecycleHookDescriptor, ...]:
        return tuple(self._app_lifecycle_hook_descriptors)

    @property
    def app_lifecycle_hook_handlers(self) -> tuple[AppLifecycleHookHandlerReference, ...]:
        return tuple(self._app_lifecycle_hook_handlers)

    def provide_capability(
        self,
        *,
        provider_id: str,
        capability_name: str,
        risk_class: RiskClass | str,
        handler: ProviderHandler | None = None,
    ) -> None:
        descriptor = ActiveCapabilityProviderDescriptor(
            provider_id=provider_id,
            provider_plugin_id=self.plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
        )
        handler_ref = None
        if handler is not None:
            if descriptor.capability_name == COMPUTER_EXECUTE_CAPABILITY_NAME:
                try:
                    validate_computer_execution_handler(handler)
                except TypeError as exc:
                    raise CapabilityRegistrationError(str(exc)) from exc
            handler_ref = ProviderHandlerReference(
                provider_id=descriptor.provider_id,
                provider_plugin_id=descriptor.provider_plugin_id,
                capability_name=descriptor.capability_name,
                handler=handler,
            )
        self._provider_descriptors.append(descriptor)
        if handler_ref is not None:
            self._provider_handlers.append(handler_ref)

    def declare_computer_resource_resolver(
        self,
        *,
        provider_id: str,
        resolver: Callable[[], Any],
    ) -> None:
        try:
            normalized_provider_id = require_non_empty("provider_id", provider_id)
        except ValueError as exc:
            raise CapabilityRegistrationError(str(exc)) from exc
        matching_providers = tuple(
            descriptor
            for descriptor in self._provider_descriptors
            if descriptor.provider_id == normalized_provider_id
            and descriptor.provider_plugin_id == self.plugin_id
        )
        if len(matching_providers) != 1:
            raise CapabilityRegistrationError(
                "computer resource resolver provider is not registered exactly once."
            )
        provider = matching_providers[0]
        if provider.capability_name != COMPUTER_EXECUTE_CAPABILITY_NAME:
            raise CapabilityRegistrationError(
                "computer resource resolver provider must provide computer.execute."
            )
        if provider.risk_class is not COMPUTER_EXECUTE_REQUIRED_RISK_CLASS:
            raise CapabilityRegistrationError(
                "computer.execute provider must be registered at critical risk."
            )
        if any(
            reference.provider_id == normalized_provider_id
            for reference in self._computer_resource_resolvers
        ):
            raise CapabilityRegistrationError("computer resource resolver is already declared.")
        try:
            reference = ComputerResourceResolverReference(
                provider_id=normalized_provider_id,
                provider_plugin_id=self.plugin_id,
                capability_name=provider.capability_name,
                resolver=resolver,
            )
        except (TypeError, ValueError) as exc:
            raise CapabilityRegistrationError(str(exc)) from exc
        self._computer_resource_resolvers.append(reference)

    def declare_model_inference_authority(
        self,
        *,
        provider_id: str,
        provider_class: str,
        data_egress_class: str,
        connection_type_id: str | None = None,
    ) -> None:
        normalized_provider_id = require_non_empty("provider_id", provider_id)
        matching_providers = tuple(
            descriptor
            for descriptor in self._provider_descriptors
            if descriptor.provider_id == normalized_provider_id
            and descriptor.provider_plugin_id == self.plugin_id
        )
        if len(matching_providers) != 1:
            raise ValueError("model inference authority provider is not registered exactly once.")
        if matching_providers[0].capability_name != MODEL_INFER_CAPABILITY_NAME:
            raise ValueError("model inference authority provider must provide model.infer.")
        if any(
            authority.provider_id == normalized_provider_id
            for authority in self._model_inference_authorities
        ):
            raise ValueError("model inference authority is already declared.")
        self._model_inference_authorities.append(
            ModelInferenceProviderAuthorityDescriptor(
                provider_id=normalized_provider_id,
                provider_plugin_id=self.plugin_id,
                provider_class=provider_class,
                data_egress_class=data_egress_class,
                connection_type_id=connection_type_id,
            )
        )

    def declare_model_embedding_authority(
        self,
        *,
        provider_id: str,
        provider_class: str,
        data_egress_class: str,
        connection_type_id: str | None = None,
    ) -> None:
        normalized_provider_id = require_non_empty("provider_id", provider_id)
        matching_providers = tuple(
            descriptor
            for descriptor in self._provider_descriptors
            if descriptor.provider_id == normalized_provider_id
            and descriptor.provider_plugin_id == self.plugin_id
        )
        if len(matching_providers) != 1:
            raise CapabilityRegistrationError(
                "model embedding authority provider is not registered exactly once."
            )
        provider = matching_providers[0]
        if provider.capability_name != MODEL_EMBED_CAPABILITY_NAME:
            raise CapabilityRegistrationError(
                "model embedding authority provider must provide model.embed."
            )
        if provider.risk_class is not MODEL_EMBED_REQUIRED_RISK_CLASS:
            raise CapabilityRegistrationError(
                "model embedding authority provider must be registered at high risk."
            )
        matching_handlers = tuple(
            handler
            for handler in self._provider_handlers
            if handler.provider_id == normalized_provider_id
            and handler.provider_plugin_id == self.plugin_id
            and handler.capability_name == MODEL_EMBED_CAPABILITY_NAME
        )
        if len(matching_handlers) != 1:
            raise CapabilityRegistrationError(
                "model embedding authority provider must register exactly one handler."
            )
        if not matching_handlers[0].accepts_context:
            raise CapabilityRegistrationError(
                "model embedding authority provider handler must accept context."
            )
        if any(
            authority.provider_id == normalized_provider_id
            for authority in self._model_embedding_authorities
        ):
            raise CapabilityRegistrationError("model embedding authority is already declared.")

        try:
            ModelEmbeddingAuthorityScope.from_parts(
                provider_id=normalized_provider_id,
                provider_plugin_id=self.plugin_id,
                provider_class=provider_class,
                model_id="runtime-authority-validation",
                vector_space_digest=_MODEL_EMBED_RUNTIME_VALIDATION_VECTOR_SPACE_DIGEST,
                data_egress_class=data_egress_class,
                connection_type_id=connection_type_id,
            )
            if (
                provider_class == PROVIDER_CLASS_COMPOSITE_MODEL
                or data_egress_class == DATA_EGRESS_CLASS_DELEGATED
            ):
                raise ValueError(
                    "composite or delegated model embedding providers are not supported."
                )
            authority = ModelEmbeddingProviderAuthorityDescriptor(
                provider_id=normalized_provider_id,
                provider_plugin_id=self.plugin_id,
                provider_class=provider_class,
                data_egress_class=data_egress_class,
                connection_type_id=connection_type_id,
            )
        except (TypeError, ValueError) as exc:
            raise CapabilityRegistrationError(str(exc)) from exc
        self._model_embedding_authorities.append(authority)

    def declare_model_provider_options(
        self,
        *,
        provider_id: str,
        resolver: Callable[[Any, Any], Any],
    ) -> None:
        try:
            normalized_provider_id = require_non_empty("provider_id", provider_id)
        except ValueError as exc:
            raise CapabilityRegistrationError(str(exc)) from exc
        matching_providers = tuple(
            descriptor
            for descriptor in self._provider_descriptors
            if descriptor.provider_id == normalized_provider_id
            and descriptor.provider_plugin_id == self.plugin_id
        )
        if len(matching_providers) != 1:
            raise CapabilityRegistrationError(
                "model provider options provider is not registered exactly once."
            )
        provider = matching_providers[0]
        if provider.capability_name not in {
            MODEL_INFER_CAPABILITY_NAME,
            MODEL_EMBED_CAPABILITY_NAME,
        }:
            raise CapabilityRegistrationError(
                "model provider options provider must provide model.infer or model.embed."
            )
        if any(
            reference.provider_id == normalized_provider_id
            for reference in self._model_provider_option_resolvers
        ):
            raise CapabilityRegistrationError("model provider options are already declared.")
        try:
            reference = ModelProviderOptionsResolverReference(
                provider_id=normalized_provider_id,
                provider_plugin_id=self.plugin_id,
                capability_name=provider.capability_name,
                resolver=resolver,
            )
        except (TypeError, ValueError) as exc:
            raise CapabilityRegistrationError(str(exc)) from exc
        self._model_provider_option_resolvers.append(reference)

    def declare_memory_active_generation_pin_resolver(
        self,
        *,
        provider_id: str,
        resolver: Callable[[Any, Any], Any],
    ) -> None:
        try:
            normalized_provider_id = require_non_empty("provider_id", provider_id)
        except ValueError as exc:
            raise CapabilityRegistrationError(str(exc)) from exc
        matching_providers = tuple(
            descriptor
            for descriptor in self._provider_descriptors
            if descriptor.provider_id == normalized_provider_id
            and descriptor.provider_plugin_id == self.plugin_id
        )
        if len(matching_providers) != 1:
            raise CapabilityRegistrationError(
                "Memory active-generation pin provider is not registered exactly once."
            )
        provider = matching_providers[0]
        if provider.capability_name not in _MEMORY_ACTIVE_GENERATION_PIN_CAPABILITIES:
            raise CapabilityRegistrationError(
                "Memory active-generation pin provider must provide memory.observe, "
                "memory.recall, or memory.revectorize."
            )
        if provider.risk_class is not RiskClass.HIGH:
            raise CapabilityRegistrationError(
                "Memory active-generation pin provider must be registered at high risk."
            )
        matching_handlers = tuple(
            handler
            for handler in self._provider_handlers
            if (
                handler.provider_id,
                handler.provider_plugin_id,
                handler.capability_name,
            )
            == (
                provider.provider_id,
                provider.provider_plugin_id,
                provider.capability_name,
            )
        )
        if len(matching_handlers) != 1:
            raise CapabilityRegistrationError(
                "Memory active-generation pin provider must register exactly one handler."
            )
        if not matching_handlers[0].accepts_context:
            raise CapabilityRegistrationError(
                "Memory active-generation pin provider handler must accept context."
            )
        if any(
            reference.provider_id == normalized_provider_id
            for reference in self._memory_active_generation_pin_resolvers
        ):
            raise CapabilityRegistrationError(
                "Memory active-generation pin resolver is already declared."
            )
        try:
            reference = MemoryActiveGenerationPinResolverReference(
                provider_id=normalized_provider_id,
                provider_plugin_id=self.plugin_id,
                capability_name=provider.capability_name,
                resolver=resolver,
            )
        except (TypeError, ValueError) as exc:
            raise CapabilityRegistrationError(str(exc)) from exc
        self._memory_active_generation_pin_resolvers.append(reference)

    def declare_provider_contract(
        self,
        *,
        provider_id: str,
        steward_plugin_id: str,
        contract_id: str,
        contract_digest: str,
    ) -> None:
        claim = ProviderContractClaim(
            provider_id=provider_id,
            steward_plugin_id=steward_plugin_id,
            contract_id=contract_id,
            contract_digest=contract_digest,
        )
        matching_providers = tuple(
            descriptor
            for descriptor in self._provider_descriptors
            if descriptor.provider_id == claim.provider_id
            and descriptor.provider_plugin_id == self.plugin_id
        )
        if len(matching_providers) != 1:
            raise ProviderContractSidecarValidationError(
                "provider contract claim provider is not registered exactly once."
            )
        identity = provider_contract_identity(claim)
        if any(
            provider_contract_identity(existing) == identity
            for existing in self._provider_contract_claims
        ):
            raise ProviderContractSidecarValidationError(
                "provider contract claim identity must be unique."
            )
        self._provider_contract_claims.append(claim)

    def declare_model_inference_downstream_requirement(
        self,
        *,
        provider_id: str,
        execution_profile: str,
    ) -> None:
        normalized_provider_id = require_non_empty("provider_id", provider_id)
        if execution_profile != MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE:
            raise CapabilityRegistrationError(
                "model inference downstream execution profile is not supported."
            )
        matching_providers = tuple(
            descriptor
            for descriptor in self._provider_descriptors
            if descriptor.provider_id == normalized_provider_id
            and descriptor.provider_plugin_id == self.plugin_id
        )
        if len(matching_providers) != 1:
            raise CapabilityRegistrationError(
                "model inference downstream requirement provider is not registered exactly once."
            )
        if matching_providers[0].capability_name != MODEL_INFER_CAPABILITY_NAME:
            raise CapabilityRegistrationError(
                "model inference downstream requirement provider must provide model.infer."
            )
        matching_handlers = tuple(
            handler
            for handler in self._provider_handlers
            if handler.provider_id == normalized_provider_id
            and handler.provider_plugin_id == self.plugin_id
        )
        if len(matching_handlers) != 1:
            raise CapabilityRegistrationError(
                "model inference downstream requirement provider must register exactly one handler."
            )
        if not matching_handlers[0].accepts_context:
            raise CapabilityRegistrationError(
                "model inference downstream requirement provider handler must accept context."
            )
        if any(
            requirement.provider_id == normalized_provider_id
            for requirement in self._model_inference_downstream_requirements
        ):
            raise CapabilityRegistrationError(
                "model inference downstream requirement is already declared."
            )
        self._model_inference_downstream_requirements.append(
            ModelInferenceDownstreamProviderRequirementDescriptor(
                provider_id=normalized_provider_id,
                provider_plugin_id=self.plugin_id,
                execution_profile=execution_profile,
            )
        )

    def declare_agent_run_model_requirement(
        self,
        *,
        provider_id: str,
        execution_profile: str,
    ) -> None:
        try:
            normalized_provider_id = require_non_empty("provider_id", provider_id)
        except ValueError as exc:
            raise CapabilityRegistrationError(str(exc)) from exc
        if execution_profile != AGENT_RUN_SINGLE_MOVE_MODEL_ONLY_EXECUTION_PROFILE:
            raise CapabilityRegistrationError("agent run execution profile is not supported.")
        matching_providers = tuple(
            descriptor
            for descriptor in self._provider_descriptors
            if descriptor.provider_id == normalized_provider_id
            and descriptor.provider_plugin_id == self.plugin_id
        )
        if len(matching_providers) != 1:
            raise CapabilityRegistrationError(
                "agent run model requirement provider is not registered exactly once."
            )
        provider = matching_providers[0]
        if provider.capability_name != AGENT_RUN_CAPABILITY_NAME:
            raise CapabilityRegistrationError(
                "agent run model requirement provider must provide agent.run."
            )
        if provider.risk_class is not RiskClass.HIGH:
            raise CapabilityRegistrationError("agent.run provider risk class must be high.")
        matching_handlers = tuple(
            handler
            for handler in self._provider_handlers
            if handler.provider_id == normalized_provider_id
            and handler.provider_plugin_id == self.plugin_id
            and handler.capability_name == AGENT_RUN_CAPABILITY_NAME
        )
        if len(matching_handlers) != 1:
            raise CapabilityRegistrationError(
                "agent run model requirement provider must register exactly one handler."
            )
        try:
            exact_handler = rematerialize_provider_handler_reference(matching_handlers[0])
        except (AttributeError, TypeError, ValueError) as exc:
            raise CapabilityRegistrationError(
                "agent run model requirement provider handler declaration is invalid."
            ) from exc
        if exact_handler != matching_handlers[0]:
            raise CapabilityRegistrationError(
                "agent run model requirement provider handler declaration is invalid."
            )
        if not exact_handler.accepts_context:
            raise CapabilityRegistrationError(
                "agent run model requirement provider handler must accept context."
            )
        if any(
            requirement.provider_id == normalized_provider_id
            for requirement in self._agent_run_model_requirements
        ):
            raise CapabilityRegistrationError("agent run model requirement is already declared.")
        if any(
            requirement.provider_id == normalized_provider_id
            for requirement in self._agent_run_memory_aware_requirements
        ):
            raise CapabilityRegistrationError(
                "agent run provider already declares a Memory-aware requirement."
            )
        try:
            requirement = AgentRunModelRequirementDescriptor(
                provider_id=normalized_provider_id,
                provider_plugin_id=self.plugin_id,
                execution_profile=execution_profile,
            )
        except (TypeError, ValueError) as exc:
            raise CapabilityRegistrationError(str(exc)) from exc
        self._agent_run_model_requirements.append(requirement)

    def declare_agent_run_memory_aware_requirement(
        self,
        *,
        provider_id: str,
        execution_profile: str = AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
    ) -> None:
        try:
            normalized_provider_id = require_non_empty("provider_id", provider_id)
        except ValueError as exc:
            raise CapabilityRegistrationError(str(exc)) from exc
        if execution_profile != AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE:
            raise CapabilityRegistrationError(
                "agent run Memory-aware execution profile is not supported."
            )
        matching_providers = tuple(
            descriptor
            for descriptor in self._provider_descriptors
            if descriptor.provider_id == normalized_provider_id
            and descriptor.provider_plugin_id == self.plugin_id
        )
        if len(matching_providers) != 1:
            raise CapabilityRegistrationError(
                "agent run Memory-aware requirement provider is not registered exactly once."
            )
        provider = matching_providers[0]
        if provider.capability_name != AGENT_RUN_CAPABILITY_NAME:
            raise CapabilityRegistrationError(
                "agent run Memory-aware requirement provider must provide agent.run."
            )
        if provider.risk_class is not RiskClass.HIGH:
            raise CapabilityRegistrationError("agent.run provider risk class must be high.")
        matching_handlers = tuple(
            handler
            for handler in self._provider_handlers
            if handler.provider_id == normalized_provider_id
            and handler.provider_plugin_id == self.plugin_id
            and handler.capability_name == AGENT_RUN_CAPABILITY_NAME
        )
        if len(matching_handlers) != 1:
            raise CapabilityRegistrationError(
                "agent run Memory-aware requirement provider must register exactly one handler."
            )
        try:
            exact_handler = rematerialize_provider_handler_reference(matching_handlers[0])
        except (AttributeError, TypeError, ValueError) as exc:
            raise CapabilityRegistrationError(
                "agent run Memory-aware requirement provider handler declaration is invalid."
            ) from exc
        if exact_handler != matching_handlers[0]:
            raise CapabilityRegistrationError(
                "agent run Memory-aware requirement provider handler declaration is invalid."
            )
        if not exact_handler.accepts_context:
            raise CapabilityRegistrationError(
                "agent run Memory-aware requirement provider handler must accept context."
            )
        if any(
            requirement.provider_id == normalized_provider_id
            for requirement in self._agent_run_memory_aware_requirements
        ):
            raise CapabilityRegistrationError(
                "agent run Memory-aware requirement is already declared."
            )
        if any(
            requirement.provider_id == normalized_provider_id
            for requirement in self._agent_run_model_requirements
        ):
            raise CapabilityRegistrationError(
                "agent run provider already declares a model-only requirement."
            )
        try:
            requirement = AgentRunMemoryAwareRuntimeRequirementDescriptor(
                provider_id=normalized_provider_id,
                provider_plugin_id=self.plugin_id,
                execution_profile=execution_profile,
            )
        except (TypeError, ValueError) as exc:
            raise CapabilityRegistrationError(str(exc)) from exc
        self._agent_run_memory_aware_requirements.append(requirement)

    def register_app_lifecycle_hook(
        self,
        *,
        hook_id: str,
        signal_name: str,
        handler: AppLifecycleHookHandler | None = None,
    ) -> None:
        if any(
            descriptor.hook_id == hook_id for descriptor in self._app_lifecycle_hook_descriptors
        ):
            raise ValueError("app lifecycle hook id is already registered.")
        descriptor = AppLifecycleHookDescriptor(
            hook_id=hook_id,
            hook_plugin_id=self.plugin_id,
            signal_name=signal_name,
        )
        handler_ref = None
        if handler is not None:
            if not inspect.iscoroutinefunction(handler):
                raise TypeError("app lifecycle hook handler must be a cooperative async function.")
            handler_ref = AppLifecycleHookHandlerReference(
                hook_id=descriptor.hook_id,
                hook_plugin_id=descriptor.hook_plugin_id,
                signal_name=descriptor.signal_name,
                handler=handler,
            )
        self._app_lifecycle_hook_descriptors.append(descriptor)
        if handler_ref is not None:
            self._app_lifecycle_hook_handlers.append(handler_ref)


class RuntimeEntrypointImportError(RuntimeError):
    """Raised when a plugin runtime entrypoint cannot be resolved."""


class RuntimeEntrypointExecutionError(RuntimeError):
    """Raised with a fixed diagnostic when plugin entrypoint execution fails."""


class RuntimeRegistrationValidationError(RuntimeError):
    """Raised with a fixed diagnostic for registration-time contract failures."""


class RuntimeProviderValidationError(RuntimeError):
    """Raised when a loaded runtime contribution violates provider invariants."""


def rematerialize_provider_handler_reference(
    handler: ProviderHandlerReference,
) -> ProviderHandlerReference:
    return ProviderHandlerReference(
        provider_id=object.__getattribute__(handler, "provider_id"),
        provider_plugin_id=object.__getattribute__(handler, "provider_plugin_id"),
        capability_name=object.__getattribute__(handler, "capability_name"),
        handler=object.__getattribute__(handler, "handler"),
    )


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
    memory_active_generation_pin_resolvers: tuple[
        MemoryActiveGenerationPinResolverReference, ...
    ] = ()
    agent_run_memory_aware_requirements: tuple[
        AgentRunMemoryAwareRuntimeRequirementDescriptor, ...
    ] = ()
    computer_provider_runtime_facets: tuple[ComputerProviderRuntimeFacet, ...] = ()


def active_plugin_descriptor_from_activated_manifest(
    activated: ActivatedPluginManifest,
) -> ActivePluginDescriptor:
    return ActivePluginDescriptor(
        plugin_id=activated.plugin_id,
        required_capabilities=activated.manifest.capabilities.requires,
    )


@dataclass(frozen=True)
class PluginRuntimeLoadingResult:
    plugin_results: tuple[PluginRuntimeLoadResult, ...]
    active_capabilities: ActiveCapabilityRegistry
    activated_manifest_digests: tuple[ActivatedPluginManifestDigest, ...] = ()
    provider_handlers: tuple[ProviderHandlerReference, ...] = ()
    provider_contract_sidecars: tuple[ProviderContractSidecarResult, ...] = ()
    model_inference_authorities: tuple[ModelInferenceProviderAuthorityDescriptor, ...] = ()
    model_embedding_authorities: tuple[ModelEmbeddingProviderAuthorityDescriptor, ...] = ()
    model_provider_option_resolvers: tuple[ModelProviderOptionsResolverReference, ...] = ()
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
        return len(self.provider_handlers) + sum(
            facet.handler_registration is not None
            for facet in self.computer_provider_runtime_facets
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
    activated_plugins, activated_plugin_omitted_count = bounded_runtime_identity_records(
        result.activated_manifest_digests,
        field_names=("plugin_id", "manifest_digest", "runtime_artifact_revision"),
    )
    provider_handlers_by_id: dict[
        str,
        ProviderHandlerReference | ComputerExecutionHandlerRegistration,
    ] = {handler.provider_id: handler for handler in result.provider_handlers}
    provider_handlers_by_id.update(
        {
            registration.provider_id: registration
            for facet in result.computer_provider_runtime_facets
            if (registration := facet.handler_registration) is not None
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
            )
            for plugin_result in result.plugin_results
        ),
        loaded_plugin_count=count_plugin_results(
            result.plugin_results,
            PluginRuntimeLoadState.LOADED,
        ),
        skipped_not_activated_count=count_plugin_results(
            result.plugin_results,
            PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED,
        ),
        skipped_no_runtime_entrypoint_count=count_plugin_results(
            result.plugin_results,
            PluginRuntimeLoadState.SKIPPED_NO_RUNTIME_ENTRYPOINT,
        ),
        failed_import_count=count_plugin_results(
            result.plugin_results,
            PluginRuntimeLoadState.FAILED_IMPORT,
        ),
        failed_entrypoint_count=count_plugin_results(
            result.plugin_results,
            PluginRuntimeLoadState.FAILED_ENTRYPOINT,
        ),
        failed_provider_validation_count=count_plugin_results(
            result.plugin_results,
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
        activated_plugin_count=len(result.activated_manifest_digests),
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
    handler: ProviderHandlerReference | ComputerExecutionHandlerRegistration | None = None,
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


def record_plugin_runtime_observation(
    *,
    home: Path | None,
    plugin_id: str,
    hook_id: str,
    signal_name: str,
    kind: str,
    data: Mapping[str, Any] | None = None,
) -> PluginRuntimeObservationResult:
    app_home = resolve_home(home)
    normalized_plugin_id = require_non_empty("plugin_id", plugin_id)
    normalized_hook_id = require_non_empty("hook_id", hook_id)
    normalized_signal_name = validate_app_lifecycle_signal(signal_name)
    normalized_kind = require_non_empty("kind", kind)
    if data is None:
        observation_data: Mapping[str, Any] = {}
    elif not isinstance(data, Mapping):
        raise ValueError("data must be a JSON object.")
    else:
        observation_data = data
    payload = {
        "plugin_id": normalized_plugin_id,
        "hook_id": normalized_hook_id,
        "signal_name": normalized_signal_name,
        "kind": normalized_kind,
        "data": observation_data,
    }
    db_path = database_path(app_home)
    if not db_path.is_file():
        raise RuntimeError("Branespace home is not initialized; run `branespace init` first.")

    with closing(connect_database(db_path)) as connection:
        event = SQLiteEventStore(connection).append(
            event_type=PLUGIN_RUNTIME_OBSERVATION_RECORDED_EVENT_TYPE,
            actor_id=normalized_plugin_id,
            source=PLUGIN_RUNTIME_OBSERVATION_EVENT_SOURCE,
            payload=payload,
        )

    return PluginRuntimeObservationResult(
        event_id=event.id,
        sequence=event.sequence,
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


@dataclass(frozen=True, slots=True)
class _RuntimeArtifactModuleRecord:
    module_name: str
    relative_path: str
    content: bytes
    is_package: bool


@dataclass(frozen=True, slots=True)
class _RuntimeArtifactImportProvenance:
    code_objects: tuple[CodeType, ...] = field(repr=False)

    def contains_callable(self, value: Any) -> bool:
        code = runtime_callable_code(value)
        return code is not None and any(code is candidate for candidate in self.code_objects)


class _RuntimeArtifactModuleLoader(importlib.abc.Loader):
    def __init__(
        self,
        *,
        record: _RuntimeArtifactModuleRecord,
        root_path: Path,
        code_recorder: Callable[[CodeType], None],
    ) -> None:
        self._record = record
        self._origin = str(root_path / record.relative_path)
        self._code_recorder = code_recorder

    def create_module(self, spec: Any) -> None:
        return None

    def exec_module(self, module: ModuleType) -> None:
        code = compile(
            self._record.content,
            self._origin,
            "exec",
            dont_inherit=True,
        )
        self._code_recorder(code)
        exec(code, module.__dict__)

    def get_filename(self, fullname: str) -> str:
        return self._origin

    def is_package(self, fullname: str) -> bool:
        return self._record.is_package


class _RuntimeArtifactModuleFinder(importlib.abc.MetaPathFinder):
    def __init__(self, snapshot: PluginRuntimeArtifactSnapshot) -> None:
        self._root_path = snapshot.root_path
        self._records = runtime_artifact_module_records(snapshot)
        self._code_objects: list[CodeType] = []

    def find_spec(
        self,
        fullname: str,
        path: Any = None,
        target: ModuleType | None = None,
    ) -> Any | None:
        record = self._records.get(fullname)
        if record is None:
            return None
        loader = _RuntimeArtifactModuleLoader(
            record=record,
            root_path=self._root_path,
            code_recorder=self._record_compiled_code,
        )
        spec = importlib.util.spec_from_loader(
            fullname,
            loader,
            origin=loader.get_filename(fullname),
            is_package=record.is_package,
        )
        if spec is not None:
            spec.has_location = True
            if record.is_package:
                spec.submodule_search_locations = []
        return spec

    def provenance(self) -> _RuntimeArtifactImportProvenance:
        return _RuntimeArtifactImportProvenance(code_objects=tuple(self._code_objects))

    def _record_compiled_code(self, code: CodeType) -> None:
        for candidate in nested_code_objects(code):
            if not any(candidate is existing for existing in self._code_objects):
                self._code_objects.append(candidate)


def runtime_artifact_module_records(
    snapshot: PluginRuntimeArtifactSnapshot,
) -> dict[str, _RuntimeArtifactModuleRecord]:
    records: dict[str, _RuntimeArtifactModuleRecord] = {}
    for relative_path, content in snapshot.contents:
        components = relative_path.split("/")
        if not components[-1].endswith(".py"):
            continue
        if components[-1] == "__init__.py":
            module_parts = components[:-1]
            is_package = True
        else:
            module_parts = (*components[:-1], components[-1][:-3])
            is_package = False
        if not module_parts or any(not part.isidentifier() for part in module_parts):
            continue
        module_name = ".".join(module_parts)
        record = _RuntimeArtifactModuleRecord(
            module_name=module_name,
            relative_path=relative_path,
            content=content,
            is_package=is_package,
        )
        existing = records.get(module_name)
        if existing is None or (existing.is_package and not record.is_package):
            records[module_name] = record
    return records


def nested_code_objects(code: CodeType) -> tuple[CodeType, ...]:
    nested = [code]
    for constant in code.co_consts:
        if isinstance(constant, CodeType):
            nested.extend(nested_code_objects(constant))
    return tuple(nested)


def runtime_callable_code(value: Any) -> CodeType | None:
    if inspect.isfunction(value):
        return value.__code__
    if inspect.ismethod(value) and inspect.isfunction(value.__func__):
        return value.__func__.__code__
    return None


@contextmanager
def runtime_artifact_snapshot_importer(
    snapshot: PluginRuntimeArtifactSnapshot,
) -> Iterator[_RuntimeArtifactModuleFinder]:
    finder = _RuntimeArtifactModuleFinder(snapshot)
    sys.meta_path.insert(0, finder)
    try:
        yield finder
    finally:
        with suppress(ValueError):
            sys.meta_path.remove(finder)


@contextmanager
def plugin_import_path(manifest_path: str):
    original_sys_path = tuple(sys.path)
    plugin_dir = str(Path(manifest_path).parent)
    sys.path.insert(0, plugin_dir)
    importlib.invalidate_caches()
    try:
        yield
    finally:
        sys.path[:] = original_sys_path
        importlib.invalidate_caches()


@contextmanager
def isolated_runtime_modules(
    module_name: str,
    *,
    manifest_path: str,
    owned_module_names: Iterable[str] = (),
):
    plugin_dir = Path(manifest_path).parent.resolve()
    module_names = {module_name, *owned_module_names}
    module_prefixes = {
        ".".join(module_parts[:index])
        for owned_module_name in module_names
        for module_parts in (owned_module_name.split("."),)
        for index in range(1, len(module_parts) + 1)
    }
    module_prefix_dots = tuple(f"{prefix}." for prefix in module_prefixes)
    previous_modules = {
        name: module
        for name, module in sys.modules.items()
        if name in module_prefixes or name.startswith(module_prefix_dots)
    }
    for name in previous_modules:
        sys.modules.pop(name, None)
    try:
        yield
    finally:
        for name in tuple(sys.modules):
            module = sys.modules[name]
            if (
                name in module_prefixes
                or name.startswith(module_prefix_dots)
                or module_originates_from(module, plugin_dir)
            ):
                sys.modules.pop(name, None)
        sys.modules.update(previous_modules)


def module_originates_from(module: ModuleType, plugin_dir: Path) -> bool:
    module_file = getattr(module, "__file__", None)
    if module_file is None:
        return False
    try:
        Path(module_file).resolve().relative_to(plugin_dir)
    except ValueError:
        return False
    return True


def plugin_local_module_names(plugin_dir: Path) -> tuple[str, ...]:
    module_names: set[str] = set()
    for path in plugin_dir.rglob("*.py"):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        relative_parts = path.relative_to(plugin_dir).parts
        if relative_parts[-1] == "__init__.py":
            module_parts = relative_parts[:-1]
        else:
            module_parts = (*relative_parts[:-1], Path(relative_parts[-1]).stem)
        if module_parts and all(part.isidentifier() for part in module_parts):
            module_names.add(".".join(module_parts))
    return tuple(sorted(module_names))


@contextmanager
def runtime_import_scope(
    module_name: str,
    *,
    manifest_path: str,
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot | None,
) -> Iterator[_RuntimeArtifactModuleFinder | None]:
    plugin_dir = Path(manifest_path).parent
    if runtime_artifact_snapshot is None:
        owned_module_names = plugin_local_module_names(plugin_dir)
        import_context = nullcontext(None)
        path_context = plugin_import_path(manifest_path)
    else:
        owned_module_names = tuple(
            sorted(runtime_artifact_module_records(runtime_artifact_snapshot))
        )
        import_context = runtime_artifact_snapshot_importer(runtime_artifact_snapshot)
        path_context = nullcontext()
    with (
        _PLUGIN_RUNTIME_IMPORT_LOCK,
        isolated_runtime_modules(
            module_name,
            manifest_path=manifest_path,
            owned_module_names=owned_module_names,
        ),
        import_context as artifact_finder,
        path_context,
    ):
        yield artifact_finder


def retained_handler_with_runtime_import_scope(
    handler: Callable[..., Any],
    *,
    module_name: str,
    manifest_path: str,
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot | None,
) -> Callable[..., Any]:
    if inspect.iscoroutinefunction(handler):

        @wraps(handler)
        async def invoke_async(*args: Any, **kwargs: Any) -> Any:
            with runtime_import_scope(
                module_name,
                manifest_path=manifest_path,
                runtime_artifact_snapshot=runtime_artifact_snapshot,
            ):
                return await handler(*args, **kwargs)

        return invoke_async

    @wraps(handler)
    def invoke(*args: Any, **kwargs: Any) -> Any:
        with runtime_import_scope(
            module_name,
            manifest_path=manifest_path,
            runtime_artifact_snapshot=runtime_artifact_snapshot,
        ):
            return handler(*args, **kwargs)

    return invoke


def retained_model_provider_options_resolver_with_runtime_import_scope(
    resolver: Callable[[Any, Any], Any],
    *,
    module_name: str,
    manifest_path: str,
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot | None,
) -> Callable[[Any, Any], Any]:
    @wraps(resolver)
    def resolve(query: Any, context: Any) -> Any:
        with runtime_import_scope(
            module_name,
            manifest_path=manifest_path,
            runtime_artifact_snapshot=runtime_artifact_snapshot,
        ):
            return resolver(query, context)

    return resolve


def retained_memory_active_generation_pin_resolver_with_runtime_import_scope(
    resolver: Callable[[Any, Any], Any],
    *,
    module_name: str,
    manifest_path: str,
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot | None,
) -> Callable[[Any, Any], Any]:
    @wraps(resolver)
    def resolve(query: Any, context: Any) -> Any:
        with runtime_import_scope(
            module_name,
            manifest_path=manifest_path,
            runtime_artifact_snapshot=runtime_artifact_snapshot,
        ):
            return resolver(query, context)

    return resolve


def retained_computer_resource_resolver_with_runtime_import_scope(
    resolver: Callable[[], Any],
    *,
    module_name: str,
    manifest_path: str,
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot | None,
) -> Callable[[], Any]:
    @wraps(resolver)
    def resolve() -> Any:
        with runtime_import_scope(
            module_name,
            manifest_path=manifest_path,
            runtime_artifact_snapshot=runtime_artifact_snapshot,
        ):
            return resolver()

    return resolve


def run_runtime_entrypoint(
    entrypoint: str,
    *,
    manifest_path: str,
    context: RuntimeRegistrationContext,
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot | None = None,
) -> _RuntimeArtifactImportProvenance | None:
    module_name, separator, attribute_name = entrypoint.partition(":")
    if separator != ":" or not module_name or not attribute_name:
        raise RuntimeEntrypointImportError("python entrypoint must use module:attribute format")
    plugin_dir = Path(manifest_path).parent
    if runtime_artifact_snapshot is None:
        plugin_module_path = resolve_plugin_local_module_path(
            module_name,
            plugin_dir=plugin_dir,
        )
        parent_package_error = (
            plugin_local_parent_package_error(
                module_name,
                expected_path=plugin_module_path,
                plugin_dir=plugin_dir,
            )
            if plugin_module_path is not None
            else None
        )
    else:
        plugin_module_path = runtime_artifact_entrypoint_module_path(
            module_name,
            snapshot=runtime_artifact_snapshot,
        )
        parent_package_error = runtime_artifact_parent_package_error(
            module_name,
            snapshot=runtime_artifact_snapshot,
        )
    if plugin_module_path is None:
        raise RuntimeEntrypointImportError(
            "runtime entrypoint module is absent from the activated plugin runtime."
        )
    if parent_package_error is not None:
        raise RuntimeEntrypointImportError(parent_package_error)
    with runtime_import_scope(
        module_name,
        manifest_path=manifest_path,
        runtime_artifact_snapshot=runtime_artifact_snapshot,
    ) as artifact_finder:
        try:
            module: ModuleType = importlib.import_module(module_name)
        except Exception as exc:
            raise RuntimeEntrypointImportError("python runtime entrypoint import failed.") from exc
        origin_error = imported_module_origin_error(
            module_name,
            module,
            expected_path=plugin_module_path,
            plugin_dir=plugin_dir,
        )
        if origin_error is not None:
            raise RuntimeEntrypointImportError(origin_error)
        try:
            target = module
            for part in attribute_name.split("."):
                target = getattr(target, part)
        except Exception as exc:
            raise RuntimeEntrypointImportError("python runtime entrypoint import failed.") from exc
        if not callable(target):
            raise RuntimeEntrypointImportError("python runtime entrypoint import failed.")
        if runtime_artifact_snapshot is not None:
            if not isinstance(artifact_finder, _RuntimeArtifactModuleFinder):
                raise RuntimeProviderValidationError(
                    "runtime entrypoint provenance is unavailable."
                )
            _require_handler_origin(
                target,
                provenance=artifact_finder.provenance(),
                handler_kind="runtime entrypoint",
            )
        try:
            target(context)
        except (
            AgentRunContractValidationError,
            AgentRunMemoryAwareContractValidationError,
            CapabilityRegistrationError,
            ModelInferenceCompositeValidationError,
            ProviderContractSidecarValidationError,
            RuntimeProviderValidationError,
        ) as exc:
            raise RuntimeRegistrationValidationError(
                "python runtime registration failed validation."
            ) from exc
        except Exception as exc:
            raise RuntimeEntrypointExecutionError("python runtime entrypoint failed.") from exc
        return artifact_finder.provenance() if artifact_finder is not None else None


def runtime_artifact_entrypoint_module_path(
    module_name: str,
    *,
    snapshot: PluginRuntimeArtifactSnapshot,
) -> Path | None:
    record = runtime_artifact_module_records(snapshot).get(module_name)
    if record is None:
        return None
    return snapshot.root_path / record.relative_path


def runtime_artifact_parent_package_error(
    module_name: str,
    *,
    snapshot: PluginRuntimeArtifactSnapshot,
) -> str | None:
    records = runtime_artifact_module_records(snapshot)
    module_parts = module_name.split(".")
    for index in range(1, len(module_parts)):
        parent_name = ".".join(module_parts[:index])
        parent = records.get(parent_name)
        if parent is None or not parent.is_package:
            return "runtime entrypoint parent package is absent from the activated artifact set."
    return None


def _require_handler_origin(
    handler: Any,
    *,
    provenance: _RuntimeArtifactImportProvenance,
    handler_kind: str,
) -> None:
    if not provenance.contains_callable(handler):
        raise RuntimeProviderValidationError(
            f"{handler_kind} must originate from the loaded plugin runtime artifact."
        )


def runtime_handler_origin_error(
    *,
    provider_handlers: Iterable[ProviderHandlerReference],
    lifecycle_handlers: Iterable[AppLifecycleHookHandlerReference],
    model_provider_option_resolvers: Iterable[ModelProviderOptionsResolverReference] = (),
    memory_active_generation_pin_resolvers: Iterable[
        MemoryActiveGenerationPinResolverReference
    ] = (),
    computer_resource_resolvers: Iterable[ComputerResourceResolverReference] = (),
    provenance: _RuntimeArtifactImportProvenance,
) -> str | None:
    try:
        for handler_ref in provider_handlers:
            _require_handler_origin(
                handler_ref.handler,
                provenance=provenance,
                handler_kind="provider handler",
            )
        for handler_ref in lifecycle_handlers:
            _require_handler_origin(
                handler_ref.handler,
                provenance=provenance,
                handler_kind="app lifecycle handler",
            )
        for resolver_ref in model_provider_option_resolvers:
            _require_handler_origin(
                resolver_ref.resolver,
                provenance=provenance,
                handler_kind="model provider options resolver",
            )
        for resolver_ref in memory_active_generation_pin_resolvers:
            _require_handler_origin(
                resolver_ref.resolver,
                provenance=provenance,
                handler_kind="Memory active-generation pin resolver",
            )
        for resolver_ref in computer_resource_resolvers:
            _require_handler_origin(
                resolver_ref.resolver,
                provenance=provenance,
                handler_kind="computer resource resolver",
            )
    except RuntimeProviderValidationError as exc:
        return str(exc)
    return None


def resolve_plugin_local_module_path(module_name: str, *, plugin_dir: Path) -> Path | None:
    module_parts = module_name.split(".")
    if any(not part.isidentifier() for part in module_parts):
        return None

    plugin_dir = plugin_dir.resolve()
    module_path = plugin_dir.joinpath(*module_parts)
    candidates = (
        module_path.with_suffix(".py"),
        module_path / "__init__.py",
    )
    for candidate in candidates:
        try:
            resolved = candidate.resolve(strict=True)
            resolved.relative_to(plugin_dir)
        except FileNotFoundError, ValueError:
            continue
        return resolved
    return None


def plugin_local_parent_package_error(
    module_name: str,
    *,
    expected_path: Path,
    plugin_dir: Path,
) -> str | None:
    module_parts = module_name.split(".")
    plugin_dir = plugin_dir.resolve()
    current_path = plugin_dir
    for package_part in module_parts[:-1]:
        current_path = current_path / package_part
        package_init = current_path / "__init__.py"
        try:
            resolved_init = package_init.resolve(strict=True)
            resolved_init.relative_to(plugin_dir)
        except OSError, RuntimeError, ValueError:
            return (
                "runtime entrypoint module "
                f"{module_name!r} expected plugin-local file {expected_path} under "
                f"activated plugin directory {plugin_dir}, but parent package "
                f"{current_path} is not a plugin-local package"
            )
        if not resolved_init.is_file():
            return (
                "runtime entrypoint module "
                f"{module_name!r} expected plugin-local file {expected_path} under "
                f"activated plugin directory {plugin_dir}, but parent package "
                f"{current_path} is not a plugin-local package"
            )
    return None


def module_file_matches(module: ModuleType, expected_path: Path) -> bool:
    module_file = getattr(module, "__file__", None)
    if module_file is None:
        return False
    try:
        return Path(module_file).resolve(strict=True) == expected_path.resolve(strict=True)
    except OSError, RuntimeError, ValueError:
        return False


def imported_module_origin_error(
    module_name: str,
    module: ModuleType,
    *,
    expected_path: Path,
    plugin_dir: Path,
) -> str | None:
    if module_file_matches(module, expected_path):
        return None

    return "runtime entrypoint module did not originate from the activated plugin runtime."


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
]:
    provider_validation_failures = provider_validation_failures_for(
        contributions,
        active_plugins=active_plugins,
    )
    for plugin_id, detail in provider_handler_validation_failures_for(contributions).items():
        provider_validation_failures.setdefault(plugin_id, detail)
    for plugin_id, detail in computer_runtime_facet_validation_failures_for(contributions).items():
        provider_validation_failures.setdefault(plugin_id, detail)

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


def typed_provider_descriptors_from_context(
    context: RuntimeRegistrationContext,
) -> tuple[tuple[ActiveCapabilityProviderDescriptor, ...], str | None]:
    try:
        staged_providers = context.provider_descriptors
    except Exception:
        return (), "provider descriptor declarations could not be read"
    providers: list[ActiveCapabilityProviderDescriptor] = []
    for index, provider in enumerate(staged_providers):
        if type(provider) is not ActiveCapabilityProviderDescriptor:
            return (), malformed_provider_descriptor_detail(index, provider)
        try:
            providers.append(
                ActiveCapabilityProviderDescriptor(
                    provider_id=object.__getattribute__(provider, "provider_id"),
                    provider_plugin_id=object.__getattribute__(provider, "provider_plugin_id"),
                    capability_name=object.__getattribute__(provider, "capability_name"),
                    risk_class=object.__getattribute__(provider, "risk_class"),
                )
            )
        except (AttributeError, TypeError, ValueError) as exc:
            return (), f"invalid provider descriptor at index {index}: {exc}"
    return tuple(providers), None


def typed_provider_handlers_from_context(
    context: RuntimeRegistrationContext,
) -> tuple[tuple[ProviderHandlerReference, ...], str | None]:
    try:
        staged_handlers = context.provider_handlers
    except Exception:
        return (), "provider handler declarations could not be read"
    handlers: list[ProviderHandlerReference] = []
    for index, handler in enumerate(staged_handlers):
        if type(handler) is not ProviderHandlerReference:
            return (), malformed_provider_handler_detail(index, handler)
        try:
            exact_handler = rematerialize_provider_handler_reference(handler)
            if exact_handler.capability_name == COMPUTER_EXECUTE_CAPABILITY_NAME:
                validate_computer_execution_handler(exact_handler.handler)
            handlers.append(exact_handler)
        except (AttributeError, TypeError, ValueError) as exc:
            return (), f"invalid provider handler at index {index}: {exc}"
    return tuple(handlers), None


def typed_computer_resource_resolvers_from_context(
    context: RuntimeRegistrationContext,
    *,
    providers: Iterable[ActiveCapabilityProviderDescriptor],
) -> tuple[tuple[ComputerResourceResolverReference, ...], str | None]:
    try:
        staged_resolvers = context.computer_resource_resolvers
    except Exception:
        return (), "computer resource resolver declarations could not be read"

    computer_providers_by_id: dict[str, list[ActiveCapabilityProviderDescriptor]] = {}
    for provider in providers:
        if (
            provider.provider_plugin_id == context.plugin_id
            and provider.capability_name == COMPUTER_EXECUTE_CAPABILITY_NAME
        ):
            computer_providers_by_id.setdefault(provider.provider_id, []).append(provider)

    resolvers: list[ComputerResourceResolverReference] = []
    seen_provider_ids: set[str] = set()
    for index, staged_resolver in enumerate(staged_resolvers):
        if type(staged_resolver) is not ComputerResourceResolverReference:
            return (
                (),
                "malformed computer resource resolver at index "
                f"{index}: expected ComputerResourceResolverReference, "
                f"got {type(staged_resolver).__name__}",
            )
        try:
            resolver = rematerialize_computer_resource_resolver_reference(staged_resolver)
        except (AttributeError, TypeError, ValueError) as exc:
            return (), f"invalid computer resource resolver at index {index}: {exc}"
        if (
            resolver.provider_id != object.__getattribute__(staged_resolver, "provider_id")
            or resolver.provider_plugin_id
            != object.__getattribute__(staged_resolver, "provider_plugin_id")
            or resolver.capability_name
            != object.__getattribute__(staged_resolver, "capability_name")
            or resolver.resolver is not object.__getattribute__(staged_resolver, "resolver")
        ):
            return (), f"invalid computer resource resolver at index {index}."
        if resolver.provider_plugin_id != context.plugin_id:
            return (), "computer resource resolver plugin id does not match loaded plugin"
        matching_providers = computer_providers_by_id.get(resolver.provider_id, ())
        if len(matching_providers) != 1:
            return (), (
                "computer resource resolver has no unique matching computer.execute provider: "
                f"{resolver.provider_id}."
            )
        provider = matching_providers[0]
        if resolver.capability_name != provider.capability_name:
            return (), (
                "computer resource resolver capability does not match provider: "
                f"{resolver.provider_id}."
            )
        if provider.risk_class is not COMPUTER_EXECUTE_REQUIRED_RISK_CLASS:
            return (), (
                "computer.execute provider must be registered at critical risk: "
                f"{resolver.provider_id}."
            )
        if resolver.provider_id in seen_provider_ids:
            return (), (f"computer resource resolver is already declared: {resolver.provider_id}.")
        seen_provider_ids.add(resolver.provider_id)
        resolvers.append(resolver)

    missing_provider_ids = sorted(set(computer_providers_by_id) - seen_provider_ids)
    if missing_provider_ids:
        return (), (
            "computer.execute provider lacks a computer resource resolver: "
            f"{missing_provider_ids[0]}."
        )
    return tuple(resolvers), None


def typed_memory_active_generation_pin_resolvers_from_context(
    context: RuntimeRegistrationContext,
    *,
    providers: Iterable[ActiveCapabilityProviderDescriptor],
    handlers: Iterable[ProviderHandlerReference],
) -> tuple[tuple[MemoryActiveGenerationPinResolverReference, ...], str | None]:
    try:
        staged_resolvers = context.memory_active_generation_pin_resolvers
    except Exception:
        return (), "Memory active-generation pin resolver declarations could not be read"

    providers_by_id: dict[str, list[ActiveCapabilityProviderDescriptor]] = {}
    for provider in providers:
        if (
            provider.provider_plugin_id == context.plugin_id
            and provider.capability_name in _MEMORY_ACTIVE_GENERATION_PIN_CAPABILITIES
        ):
            providers_by_id.setdefault(provider.provider_id, []).append(provider)
    handlers_by_id: dict[str, list[ProviderHandlerReference]] = {}
    for handler in handlers:
        if (
            handler.provider_plugin_id == context.plugin_id
            and handler.capability_name in _MEMORY_ACTIVE_GENERATION_PIN_CAPABILITIES
        ):
            handlers_by_id.setdefault(handler.provider_id, []).append(handler)

    resolvers: list[MemoryActiveGenerationPinResolverReference] = []
    seen_provider_ids: set[str] = set()
    for index, staged_resolver in enumerate(staged_resolvers):
        if type(staged_resolver) is not MemoryActiveGenerationPinResolverReference:
            return (
                (),
                (
                    "malformed Memory active-generation pin resolver at index "
                    f"{index}: expected MemoryActiveGenerationPinResolverReference, "
                    f"got {type(staged_resolver).__name__}"
                ),
            )
        try:
            resolver = MemoryActiveGenerationPinResolverReference(
                provider_id=object.__getattribute__(staged_resolver, "provider_id"),
                provider_plugin_id=object.__getattribute__(
                    staged_resolver,
                    "provider_plugin_id",
                ),
                capability_name=object.__getattribute__(
                    staged_resolver,
                    "capability_name",
                ),
                resolver=object.__getattribute__(staged_resolver, "resolver"),
            )
        except (AttributeError, TypeError, ValueError) as exc:
            return (
                (),
                f"invalid Memory active-generation pin resolver at index {index}: {exc}",
            )
        if (
            resolver.provider_id != object.__getattribute__(staged_resolver, "provider_id")
            or resolver.provider_plugin_id
            != object.__getattribute__(staged_resolver, "provider_plugin_id")
            or resolver.capability_name
            != object.__getattribute__(staged_resolver, "capability_name")
            or resolver.resolver is not object.__getattribute__(staged_resolver, "resolver")
        ):
            return (), f"invalid Memory active-generation pin resolver at index {index}."
        if resolver.provider_plugin_id != context.plugin_id:
            return (
                (),
                "Memory active-generation pin resolver plugin id does not match loaded plugin",
            )
        matching_providers = providers_by_id.get(resolver.provider_id, ())
        if len(matching_providers) != 1:
            return (
                (),
                (
                    "Memory active-generation pin resolver has no unique matching Memory "
                    f"provider: {resolver.provider_id}."
                ),
            )
        provider = matching_providers[0]
        if resolver.capability_name != provider.capability_name:
            return (
                (),
                (
                    "Memory active-generation pin resolver capability does not match provider: "
                    f"{resolver.provider_id}."
                ),
            )
        if provider.risk_class is not RiskClass.HIGH:
            return (
                (),
                (
                    "Memory active-generation pin provider must be registered at high risk: "
                    f"{resolver.provider_id}."
                ),
            )
        matching_handlers = handlers_by_id.get(resolver.provider_id, ())
        if len(matching_handlers) != 1:
            return (
                (),
                (
                    "Memory active-generation pin provider has no unique matching handler: "
                    f"{resolver.provider_id}."
                ),
            )
        if not matching_handlers[0].accepts_context:
            return (
                (),
                (
                    "Memory active-generation pin provider handler must accept context: "
                    f"{resolver.provider_id}."
                ),
            )
        if resolver.provider_id in seen_provider_ids:
            return (
                (),
                (
                    "Memory active-generation pin resolver is already declared: "
                    f"{resolver.provider_id}."
                ),
            )
        seen_provider_ids.add(resolver.provider_id)
        resolvers.append(resolver)
    return tuple(resolvers), None


def typed_provider_contract_claims_from_context(
    context: RuntimeRegistrationContext,
) -> tuple[tuple[ProviderContractClaim, ...], str | None]:
    try:
        staged_claims = context.provider_contract_claims
    except Exception:
        return (), "provider contract claim declarations could not be read"
    claims: list[ProviderContractClaim] = []
    for index, claim in enumerate(staged_claims):
        if type(claim) is not ProviderContractClaim:
            return (), malformed_provider_contract_claim_detail(index, claim)
        try:
            claims.append(
                ProviderContractClaim(
                    provider_id=object.__getattribute__(claim, "provider_id"),
                    steward_plugin_id=object.__getattribute__(claim, "steward_plugin_id"),
                    contract_id=object.__getattribute__(claim, "contract_id"),
                    contract_digest=object.__getattribute__(claim, "contract_digest"),
                )
            )
        except (AttributeError, TypeError, ValueError) as exc:
            return (), f"invalid provider contract claim at index {index}: {exc}"
    return tuple(claims), None


def typed_app_lifecycle_contributions_from_context(
    context: RuntimeRegistrationContext,
    *,
    plugin_id: str,
) -> tuple[
    tuple[AppLifecycleHookDescriptor, ...],
    tuple[AppLifecycleHookHandlerReference, ...],
    str | None,
]:
    try:
        staged_descriptors = context.app_lifecycle_hook_descriptors
        staged_handlers = context.app_lifecycle_hook_handlers
    except Exception:
        return (), (), "app lifecycle declarations could not be read"

    descriptors: list[AppLifecycleHookDescriptor] = []
    descriptors_by_id: dict[str, AppLifecycleHookDescriptor] = {}
    for index, descriptor in enumerate(staged_descriptors):
        if type(descriptor) is not AppLifecycleHookDescriptor:
            return (), (), f"malformed app lifecycle descriptor at index {index}"
        try:
            exact = AppLifecycleHookDescriptor(
                hook_id=object.__getattribute__(descriptor, "hook_id"),
                hook_plugin_id=object.__getattribute__(descriptor, "hook_plugin_id"),
                signal_name=object.__getattribute__(descriptor, "signal_name"),
            )
        except (AttributeError, TypeError, ValueError) as exc:
            return (), (), f"invalid app lifecycle descriptor at index {index}: {exc}"
        if exact.hook_plugin_id != plugin_id:
            return (), (), "app lifecycle descriptor plugin id does not match loaded plugin"
        if exact.hook_id in descriptors_by_id:
            return (), (), f"app lifecycle hook id is already registered: {exact.hook_id}."
        descriptors_by_id[exact.hook_id] = exact
        descriptors.append(exact)

    handlers: list[AppLifecycleHookHandlerReference] = []
    handled_hook_ids: set[str] = set()
    for index, handler in enumerate(staged_handlers):
        if type(handler) is not AppLifecycleHookHandlerReference:
            return (), (), f"malformed app lifecycle handler at index {index}"
        try:
            exact = AppLifecycleHookHandlerReference(
                hook_id=object.__getattribute__(handler, "hook_id"),
                hook_plugin_id=object.__getattribute__(handler, "hook_plugin_id"),
                signal_name=object.__getattribute__(handler, "signal_name"),
                handler=object.__getattribute__(handler, "handler"),
            )
        except (AttributeError, TypeError, ValueError) as exc:
            return (), (), f"invalid app lifecycle handler at index {index}: {exc}"
        descriptor = descriptors_by_id.get(exact.hook_id)
        if descriptor is None:
            return (), (), f"app lifecycle handler has no descriptor: {exact.hook_id}."
        if (
            exact.hook_plugin_id != descriptor.hook_plugin_id
            or exact.signal_name != descriptor.signal_name
        ):
            return (), (), f"app lifecycle handler does not match descriptor: {exact.hook_id}."
        if exact.hook_id in handled_hook_ids:
            return (), (), f"app lifecycle handler is already registered: {exact.hook_id}."
        handled_hook_ids.add(exact.hook_id)
        handlers.append(exact)
    return tuple(descriptors), tuple(handlers), None


def typed_model_inference_authorities_from_context(
    context: RuntimeRegistrationContext,
    *,
    providers: Iterable[ActiveCapabilityProviderDescriptor],
) -> tuple[tuple[ModelInferenceProviderAuthorityDescriptor, ...], str | None]:
    authorities: list[ModelInferenceProviderAuthorityDescriptor] = []
    model_providers_by_id: dict[str, list[ActiveCapabilityProviderDescriptor]] = {}
    for provider in providers:
        if (
            provider.provider_plugin_id == context.plugin_id
            and provider.capability_name == MODEL_INFER_CAPABILITY_NAME
        ):
            model_providers_by_id.setdefault(provider.provider_id, []).append(provider)
    model_provider_ids = set(model_providers_by_id)
    seen_provider_ids: set[str] = set()
    for index, staged_authority in enumerate(context.model_inference_authorities):
        if type(staged_authority) is not ModelInferenceProviderAuthorityDescriptor:
            return (), malformed_model_inference_authority_detail(index, staged_authority)
        try:
            authority = ModelInferenceProviderAuthorityDescriptor(
                provider_id=object.__getattribute__(staged_authority, "provider_id"),
                provider_plugin_id=object.__getattribute__(
                    staged_authority,
                    "provider_plugin_id",
                ),
                provider_class=object.__getattribute__(staged_authority, "provider_class"),
                data_egress_class=object.__getattribute__(
                    staged_authority,
                    "data_egress_class",
                ),
                connection_type_id=object.__getattribute__(
                    staged_authority,
                    "connection_type_id",
                ),
            )
            ModelInferenceAuthorityScope.from_parts(
                provider_id=authority.provider_id,
                provider_plugin_id=authority.provider_plugin_id,
                provider_class=authority.provider_class,
                model_id="runtime-authority-validation",
                data_egress_class=authority.data_egress_class,
                connection_type_id=authority.connection_type_id,
            )
        except (AttributeError, TypeError, ValueError) as exc:
            return (), f"invalid model inference authority at index {index}: {exc}"
        if authority != staged_authority:
            return (), f"invalid model inference authority at index {index}."
        if authority.provider_plugin_id != context.plugin_id:
            return (), "model inference authority plugin id does not match loaded plugin"
        if len(model_providers_by_id.get(authority.provider_id, ())) != 1:
            return (), (
                "model inference authority has no unique matching model.infer provider: "
                f"{authority.provider_id}."
            )
        if authority.provider_id in seen_provider_ids:
            return (), (f"model inference authority is already declared: {authority.provider_id}.")
        seen_provider_ids.add(authority.provider_id)
        authorities.append(authority)
    missing_provider_ids = sorted(model_provider_ids - seen_provider_ids)
    if missing_provider_ids:
        return (), (
            "model.infer provider lacks a model inference authority declaration: "
            f"{missing_provider_ids[0]}."
        )
    return tuple(authorities), None


def typed_model_embedding_contributions_from_context(
    context: RuntimeRegistrationContext,
    *,
    providers: Iterable[ActiveCapabilityProviderDescriptor],
    handlers: Iterable[ProviderHandlerReference],
) -> tuple[
    tuple[ModelEmbeddingProviderAuthorityDescriptor, ...],
    tuple[ModelProviderOptionsResolverReference, ...],
    str | None,
]:
    try:
        staged_authorities = context.model_embedding_authorities
        staged_option_resolvers = context.model_provider_option_resolvers
    except Exception:
        return (), (), "model embedding or provider options declarations could not be read"

    model_providers_by_id: dict[str, list[ActiveCapabilityProviderDescriptor]] = {}
    embedding_providers_by_id: dict[str, list[ActiveCapabilityProviderDescriptor]] = {}
    for provider in providers:
        if provider.provider_plugin_id != context.plugin_id:
            continue
        if provider.capability_name in {
            MODEL_INFER_CAPABILITY_NAME,
            MODEL_EMBED_CAPABILITY_NAME,
        }:
            model_providers_by_id.setdefault(provider.provider_id, []).append(provider)
        if provider.capability_name == MODEL_EMBED_CAPABILITY_NAME:
            embedding_providers_by_id.setdefault(provider.provider_id, []).append(provider)
    embedding_handlers_by_id: dict[str, list[ProviderHandlerReference]] = {}
    for handler in handlers:
        if (
            handler.provider_plugin_id == context.plugin_id
            and handler.capability_name == MODEL_EMBED_CAPABILITY_NAME
        ):
            embedding_handlers_by_id.setdefault(handler.provider_id, []).append(handler)

    authorities: list[ModelEmbeddingProviderAuthorityDescriptor] = []
    authorities_by_provider_id: dict[str, ModelEmbeddingProviderAuthorityDescriptor] = {}
    for index, staged_authority in enumerate(staged_authorities):
        if type(staged_authority) is not ModelEmbeddingProviderAuthorityDescriptor:
            return (), (), malformed_model_embedding_authority_detail(index, staged_authority)
        try:
            authority = ModelEmbeddingProviderAuthorityDescriptor(
                provider_id=object.__getattribute__(staged_authority, "provider_id"),
                provider_plugin_id=object.__getattribute__(
                    staged_authority,
                    "provider_plugin_id",
                ),
                provider_class=object.__getattribute__(staged_authority, "provider_class"),
                data_egress_class=object.__getattribute__(
                    staged_authority,
                    "data_egress_class",
                ),
                connection_type_id=object.__getattribute__(
                    staged_authority,
                    "connection_type_id",
                ),
            )
            ModelEmbeddingAuthorityScope.from_parts(
                provider_id=authority.provider_id,
                provider_plugin_id=authority.provider_plugin_id,
                provider_class=authority.provider_class,
                model_id="runtime-authority-validation",
                vector_space_digest=_MODEL_EMBED_RUNTIME_VALIDATION_VECTOR_SPACE_DIGEST,
                data_egress_class=authority.data_egress_class,
                connection_type_id=authority.connection_type_id,
            )
            if (
                authority.provider_class == PROVIDER_CLASS_COMPOSITE_MODEL
                or authority.data_egress_class == DATA_EGRESS_CLASS_DELEGATED
            ):
                raise ValueError(
                    "composite or delegated model embedding providers are not supported."
                )
        except (AttributeError, TypeError, ValueError) as exc:
            return (), (), f"invalid model embedding authority at index {index}: {exc}"
        if authority != staged_authority:
            return (), (), f"invalid model embedding authority at index {index}."
        if authority.provider_plugin_id != context.plugin_id:
            return (), (), "model embedding authority plugin id does not match loaded plugin"
        if len(embedding_providers_by_id.get(authority.provider_id, ())) != 1:
            return (
                (),
                (),
                (
                    "model embedding authority has no unique matching model.embed provider: "
                    f"{authority.provider_id}."
                ),
            )
        provider = embedding_providers_by_id[authority.provider_id][0]
        if provider.risk_class is not MODEL_EMBED_REQUIRED_RISK_CLASS:
            return (
                (),
                (),
                (
                    "model embedding authority provider must be registered at high risk: "
                    f"{authority.provider_id}."
                ),
            )
        matching_handlers = embedding_handlers_by_id.get(authority.provider_id, ())
        if len(matching_handlers) != 1:
            return (
                (),
                (),
                (
                    "model embedding authority provider has no unique matching handler: "
                    f"{authority.provider_id}."
                ),
            )
        if not matching_handlers[0].accepts_context:
            return (
                (),
                (),
                (
                    "model embedding authority provider handler must accept context: "
                    f"{authority.provider_id}."
                ),
            )
        if authority.provider_id in authorities_by_provider_id:
            return (
                (),
                (),
                (f"model embedding authority is already declared: {authority.provider_id}."),
            )
        authorities_by_provider_id[authority.provider_id] = authority
        authorities.append(authority)

    option_resolvers: list[ModelProviderOptionsResolverReference] = []
    option_resolvers_by_provider_id: dict[str, ModelProviderOptionsResolverReference] = {}
    for index, staged_resolver in enumerate(staged_option_resolvers):
        if type(staged_resolver) is not ModelProviderOptionsResolverReference:
            return (
                (),
                (),
                malformed_model_provider_options_resolver_detail(
                    index,
                    staged_resolver,
                ),
            )
        try:
            resolver = ModelProviderOptionsResolverReference(
                provider_id=object.__getattribute__(staged_resolver, "provider_id"),
                provider_plugin_id=object.__getattribute__(
                    staged_resolver,
                    "provider_plugin_id",
                ),
                capability_name=object.__getattribute__(
                    staged_resolver,
                    "capability_name",
                ),
                resolver=object.__getattribute__(staged_resolver, "resolver"),
            )
        except (AttributeError, TypeError, ValueError) as exc:
            return (), (), f"invalid model provider options resolver at index {index}: {exc}"
        if (
            resolver.provider_id != object.__getattribute__(staged_resolver, "provider_id")
            or resolver.provider_plugin_id
            != object.__getattribute__(staged_resolver, "provider_plugin_id")
            or resolver.capability_name
            != object.__getattribute__(staged_resolver, "capability_name")
            or resolver.resolver is not object.__getattribute__(staged_resolver, "resolver")
        ):
            return (), (), f"invalid model provider options resolver at index {index}."
        if resolver.provider_plugin_id != context.plugin_id:
            return (
                (),
                (),
                ("model provider options resolver plugin id does not match loaded plugin"),
            )
        matching_providers = model_providers_by_id.get(resolver.provider_id, ())
        if len(matching_providers) != 1:
            return (
                (),
                (),
                (
                    "model provider options resolver has no unique matching model provider: "
                    f"{resolver.provider_id}."
                ),
            )
        if resolver.capability_name != matching_providers[0].capability_name:
            return (
                (),
                (),
                (
                    "model provider options resolver capability does not match provider: "
                    f"{resolver.provider_id}."
                ),
            )
        if resolver.provider_id in option_resolvers_by_provider_id:
            return (
                (),
                (),
                (f"model provider options resolver is already declared: {resolver.provider_id}."),
            )
        option_resolvers_by_provider_id[resolver.provider_id] = resolver
        option_resolvers.append(resolver)

    embedding_provider_ids = set(embedding_providers_by_id)
    missing_authority_ids = sorted(embedding_provider_ids - set(authorities_by_provider_id))
    if missing_authority_ids:
        return (
            (),
            (),
            (
                "model.embed provider lacks a model embedding authority declaration: "
                f"{missing_authority_ids[0]}."
            ),
        )
    missing_resolver_ids = sorted(embedding_provider_ids - set(option_resolvers_by_provider_id))
    if missing_resolver_ids:
        return (
            (),
            (),
            (
                "model.embed provider lacks a model provider options resolver: "
                f"{missing_resolver_ids[0]}."
            ),
        )
    return tuple(authorities), tuple(option_resolvers), None


def typed_agent_run_model_requirements_from_context(
    context: RuntimeRegistrationContext,
    *,
    providers: Iterable[ActiveCapabilityProviderDescriptor],
    handlers: Iterable[ProviderHandlerReference],
) -> tuple[tuple[AgentRunModelRequirementDescriptor, ...], str | None]:
    requirements: list[AgentRunModelRequirementDescriptor] = []
    providers_by_id: dict[str, list[ActiveCapabilityProviderDescriptor]] = {}
    for provider in providers:
        providers_by_id.setdefault(provider.provider_id, []).append(provider)
    handlers_by_id: dict[str, list[ProviderHandlerReference]] = {}
    for handler in handlers:
        handlers_by_id.setdefault(handler.provider_id, []).append(handler)

    seen_provider_ids: set[str] = set()
    for index, staged_requirement in enumerate(context.agent_run_model_requirements):
        if not isinstance(staged_requirement, AgentRunModelRequirementDescriptor):
            return (), malformed_agent_run_model_requirement_detail(
                index,
                staged_requirement,
            )
        try:
            requirement = AgentRunModelRequirementDescriptor(
                provider_id=staged_requirement.provider_id,
                provider_plugin_id=staged_requirement.provider_plugin_id,
                execution_profile=staged_requirement.execution_profile,
            )
            if (
                staged_requirement != requirement
                or staged_requirement.payload != requirement.payload
                or staged_requirement.digest != requirement.digest
            ):
                raise ValueError("payload or digest does not match the exact requirement")
        except (AttributeError, TypeError, ValueError) as exc:
            return (), f"invalid agent run model requirement at index {index}: {exc}"
        if requirement.provider_plugin_id != context.plugin_id:
            return (), "agent run model requirement plugin id does not match loaded plugin"
        matching_providers = tuple(
            provider
            for provider in providers_by_id.get(requirement.provider_id, ())
            if provider.provider_plugin_id == context.plugin_id
        )
        if len(matching_providers) != 1:
            return (), (
                "agent run model requirement has no unique same-plugin provider descriptor: "
                f"{requirement.provider_id}."
            )
        provider = matching_providers[0]
        if provider.capability_name != AGENT_RUN_CAPABILITY_NAME:
            return (), (
                "agent run model requirement provider must provide agent.run: "
                f"{requirement.provider_id}."
            )
        if provider.risk_class is not RiskClass.HIGH:
            return (), f"agent.run provider risk class must be high: {requirement.provider_id}."
        matching_handlers = tuple(
            handler
            for handler in handlers_by_id.get(requirement.provider_id, ())
            if handler.provider_plugin_id == context.plugin_id
            and handler.capability_name == AGENT_RUN_CAPABILITY_NAME
        )
        if len(matching_handlers) != 1:
            return (), (
                "agent run model requirement provider must have exactly one same-plugin "
                f"agent.run handler: {requirement.provider_id}."
            )
        try:
            exact_handler = rematerialize_provider_handler_reference(matching_handlers[0])
        except (AttributeError, TypeError, ValueError) as exc:
            return (), (
                "agent run model requirement provider handler declaration is invalid: "
                f"{requirement.provider_id}: {exc}"
            )
        if exact_handler != matching_handlers[0]:
            return (), (
                "agent run model requirement provider handler declaration is invalid: "
                f"{requirement.provider_id}."
            )
        if not exact_handler.accepts_context:
            return (), (
                "agent run model requirement provider handler must accept context: "
                f"{requirement.provider_id}."
            )
        if requirement.provider_id in seen_provider_ids:
            return (), (
                f"agent run model requirement is already declared: {requirement.provider_id}."
            )
        seen_provider_ids.add(requirement.provider_id)
        requirements.append(requirement)
    return tuple(requirements), None


def typed_agent_run_memory_aware_requirements_from_context(
    context: RuntimeRegistrationContext,
    *,
    providers: Iterable[ActiveCapabilityProviderDescriptor],
    handlers: Iterable[ProviderHandlerReference],
) -> tuple[tuple[AgentRunMemoryAwareRuntimeRequirementDescriptor, ...], str | None]:
    requirements: list[AgentRunMemoryAwareRuntimeRequirementDescriptor] = []
    providers_by_id: dict[str, list[ActiveCapabilityProviderDescriptor]] = {}
    for provider in providers:
        providers_by_id.setdefault(provider.provider_id, []).append(provider)
    handlers_by_id: dict[str, list[ProviderHandlerReference]] = {}
    for handler in handlers:
        handlers_by_id.setdefault(handler.provider_id, []).append(handler)

    seen_provider_ids: set[str] = set()
    for index, staged_requirement in enumerate(context.agent_run_memory_aware_requirements):
        if not isinstance(
            staged_requirement,
            AgentRunMemoryAwareRuntimeRequirementDescriptor,
        ):
            return (), malformed_agent_run_memory_aware_requirement_detail(
                index,
                staged_requirement,
            )
        try:
            requirement = AgentRunMemoryAwareRuntimeRequirementDescriptor(
                provider_id=staged_requirement.provider_id,
                provider_plugin_id=staged_requirement.provider_plugin_id,
                execution_profile=staged_requirement.execution_profile,
            )
            if (
                staged_requirement != requirement
                or staged_requirement.payload != requirement.payload
                or staged_requirement.digest != requirement.digest
            ):
                raise ValueError("payload or digest does not match the exact requirement")
        except (AttributeError, TypeError, ValueError) as exc:
            return (), (f"invalid agent run Memory-aware requirement at index {index}: {exc}")
        if requirement.provider_plugin_id != context.plugin_id:
            return (), ("agent run Memory-aware requirement plugin id does not match loaded plugin")
        matching_providers = tuple(
            provider
            for provider in providers_by_id.get(requirement.provider_id, ())
            if provider.provider_plugin_id == context.plugin_id
        )
        if len(matching_providers) != 1:
            return (), (
                "agent run Memory-aware requirement has no unique same-plugin provider "
                f"descriptor: {requirement.provider_id}."
            )
        provider = matching_providers[0]
        if provider.capability_name != AGENT_RUN_CAPABILITY_NAME:
            return (), (
                "agent run Memory-aware requirement provider must provide agent.run: "
                f"{requirement.provider_id}."
            )
        if provider.risk_class is not RiskClass.HIGH:
            return (), f"agent.run provider risk class must be high: {requirement.provider_id}."
        matching_handlers = tuple(
            handler
            for handler in handlers_by_id.get(requirement.provider_id, ())
            if handler.provider_plugin_id == context.plugin_id
            and handler.capability_name == AGENT_RUN_CAPABILITY_NAME
        )
        if len(matching_handlers) != 1:
            return (), (
                "agent run Memory-aware requirement provider must have exactly one "
                f"same-plugin agent.run handler: {requirement.provider_id}."
            )
        try:
            exact_handler = rematerialize_provider_handler_reference(matching_handlers[0])
        except (AttributeError, TypeError, ValueError) as exc:
            return (), (
                "agent run Memory-aware requirement provider handler declaration is invalid: "
                f"{requirement.provider_id}: {exc}"
            )
        if exact_handler != matching_handlers[0]:
            return (), (
                "agent run Memory-aware requirement provider handler declaration is invalid: "
                f"{requirement.provider_id}."
            )
        if not exact_handler.accepts_context:
            return (), (
                "agent run Memory-aware requirement provider handler must accept context: "
                f"{requirement.provider_id}."
            )
        if requirement.provider_id in seen_provider_ids:
            return (), (
                "agent run Memory-aware requirement is already declared: "
                f"{requirement.provider_id}."
            )
        seen_provider_ids.add(requirement.provider_id)
        requirements.append(requirement)
    return tuple(requirements), None


def typed_model_inference_downstream_requirements_from_context(
    context: RuntimeRegistrationContext,
    *,
    providers: Iterable[ActiveCapabilityProviderDescriptor],
    handlers: Iterable[ProviderHandlerReference],
) -> tuple[tuple[ModelInferenceDownstreamProviderRequirementDescriptor, ...], str | None]:
    requirements: list[ModelInferenceDownstreamProviderRequirementDescriptor] = []
    providers_by_id: dict[str, list[ActiveCapabilityProviderDescriptor]] = {}
    for provider in providers:
        providers_by_id.setdefault(provider.provider_id, []).append(provider)
    handlers_by_id: dict[str, list[ProviderHandlerReference]] = {}
    for handler in handlers:
        handlers_by_id.setdefault(handler.provider_id, []).append(handler)

    seen_provider_ids: set[str] = set()
    for index, staged_requirement in enumerate(context.model_inference_downstream_requirements):
        if not isinstance(
            staged_requirement,
            ModelInferenceDownstreamProviderRequirementDescriptor,
        ):
            return (), malformed_model_inference_downstream_requirement_detail(
                index,
                staged_requirement,
            )
        try:
            requirement = ModelInferenceDownstreamProviderRequirementDescriptor(
                provider_id=staged_requirement.provider_id,
                provider_plugin_id=staged_requirement.provider_plugin_id,
                execution_profile=staged_requirement.execution_profile,
                role=staged_requirement.role,
                capability_name=staged_requirement.capability_name,
                required=staged_requirement.required,
            )
        except (AttributeError, TypeError, ValueError) as exc:
            return (), (f"invalid model inference downstream requirement at index {index}: {exc}")
        if requirement.provider_plugin_id != context.plugin_id:
            return (), (
                "model inference downstream requirement plugin id does not match loaded plugin"
            )
        matching_providers = tuple(
            provider
            for provider in providers_by_id.get(requirement.provider_id, ())
            if provider.provider_plugin_id == context.plugin_id
        )
        if len(matching_providers) != 1:
            return (), (
                "model inference downstream requirement has no unique same-plugin provider "
                f"descriptor: {requirement.provider_id}."
            )
        if matching_providers[0].capability_name != MODEL_INFER_CAPABILITY_NAME:
            return (), (
                "model inference downstream requirement provider must provide model.infer: "
                f"{requirement.provider_id}."
            )
        matching_handlers = tuple(
            handler
            for handler in handlers_by_id.get(requirement.provider_id, ())
            if handler.provider_plugin_id == context.plugin_id
            and handler.capability_name == MODEL_INFER_CAPABILITY_NAME
        )
        if len(matching_handlers) != 1:
            return (), (
                "model inference downstream requirement provider must have exactly one "
                f"same-plugin model.infer handler: {requirement.provider_id}."
            )
        if not matching_handlers[0].accepts_context:
            return (), (
                "model inference downstream requirement provider handler must accept context: "
                f"{requirement.provider_id}."
            )
        if requirement.provider_id in seen_provider_ids:
            return (), (
                "model inference downstream requirement is already declared: "
                f"{requirement.provider_id}."
            )
        seen_provider_ids.add(requirement.provider_id)
        requirements.append(requirement)
    return tuple(requirements), None


def validate_agent_run_model_requirements_against_activated_contract(
    activated: ActivatedPluginManifest,
    *,
    providers: Iterable[ActiveCapabilityProviderDescriptor],
    handlers: Iterable[ProviderHandlerReference],
    requirements: Iterable[AgentRunModelRequirementDescriptor],
    memory_aware_requirements: Iterable[AgentRunMemoryAwareRuntimeRequirementDescriptor] = (),
) -> str | None:
    agent_providers = tuple(
        provider
        for provider in providers
        if provider.provider_plugin_id == activated.plugin_id
        and provider.capability_name == AGENT_RUN_CAPABILITY_NAME
    )
    if not agent_providers:
        return None

    handlers = tuple(handlers)
    for provider in agent_providers:
        if provider.risk_class is not RiskClass.HIGH:
            return f"agent.run provider risk class must be high: {provider.provider_id}."
        matching_handlers = tuple(
            handler
            for handler in handlers
            if handler.provider_id == provider.provider_id
            and handler.provider_plugin_id == activated.plugin_id
            and handler.capability_name == AGENT_RUN_CAPABILITY_NAME
        )
        if len(matching_handlers) != 1:
            return (
                "agent.run provider must have exactly one matching handler: "
                f"{provider.provider_id}."
            )
        try:
            exact_handler = rematerialize_provider_handler_reference(matching_handlers[0])
        except (AttributeError, TypeError, ValueError) as exc:
            return (
                f"agent.run provider handler declaration is invalid: {provider.provider_id}: {exc}"
            )
        if exact_handler != matching_handlers[0]:
            return f"agent.run provider handler declaration is invalid: {provider.provider_id}."
        if not exact_handler.accepts_context:
            return f"agent.run provider handler must accept context: {provider.provider_id}."

    if MODEL_INFER_CAPABILITY_NAME not in activated.manifest.capabilities.requires:
        return "activated agent provider plugin does not require model.infer"

    model_requirement_provider_ids = {requirement.provider_id for requirement in requirements}
    memory_aware_requirement_provider_ids = {
        requirement.provider_id for requirement in memory_aware_requirements
    }
    if memory_aware_requirement_provider_ids and (
        not activated.manifest.runtime_artifacts or activated.runtime_artifact_revision is None
    ):
        return (
            "Memory-aware agent.run provider requires declared activated runtime artifacts "
            "and a runtime artifact revision"
        )
    overlapping_provider_ids = sorted(
        model_requirement_provider_ids & memory_aware_requirement_provider_ids
    )
    if overlapping_provider_ids:
        return (
            "agent.run provider declares both model-only and Memory-aware requirements: "
            f"{overlapping_provider_ids[0]}."
        )
    requirement_provider_ids = (
        model_requirement_provider_ids | memory_aware_requirement_provider_ids
    )
    missing_provider_ids = sorted(
        provider.provider_id
        for provider in agent_providers
        if provider.provider_id not in requirement_provider_ids
    )
    if missing_provider_ids:
        if not memory_aware_requirement_provider_ids:
            return (
                "agent.run provider lacks required model requirement declaration: "
                f"{missing_provider_ids[0]}."
            )
        return (
            "agent.run provider lacks required runtime requirement declaration: "
            f"{missing_provider_ids[0]}."
        )
    return None


def validate_model_inference_downstream_requirements_against_activated_contract(
    activated: ActivatedPluginManifest,
    *,
    providers: Iterable[ActiveCapabilityProviderDescriptor],
    requirements: Iterable[ModelInferenceDownstreamProviderRequirementDescriptor],
) -> str | None:
    providers = tuple(providers)
    requirements = tuple(requirements)
    required_capabilities = set(activated.manifest.capabilities.requires)
    provided_capabilities = {
        capability.name for capability in activated.manifest.capabilities.provides
    }

    if requirements and MODEL_INFER_CAPABILITY_NAME not in required_capabilities:
        return "activated plugin does not require model.infer"

    if (
        MODEL_INFER_CAPABILITY_NAME not in provided_capabilities
        or MODEL_INFER_CAPABILITY_NAME not in required_capabilities
    ):
        return None

    model_provider_ids = {
        provider.provider_id
        for provider in providers
        if provider.provider_plugin_id == activated.plugin_id
        and provider.capability_name == MODEL_INFER_CAPABILITY_NAME
    }
    if not model_provider_ids:
        return "plugin provides and requires model.infer but registered no model.infer provider"
    declared_provider_ids = {requirement.provider_id for requirement in requirements}
    missing_provider_ids = sorted(model_provider_ids - declared_provider_ids)
    if missing_provider_ids:
        return (
            "model.infer provider lacks required downstream declaration: "
            f"{missing_provider_ids[0]}."
        )
    return None


def validate_model_inference_composite_authority_contract(
    *,
    authorities: Iterable[ModelInferenceProviderAuthorityDescriptor],
    requirements: Iterable[ModelInferenceDownstreamProviderRequirementDescriptor],
) -> str | None:
    authorities = tuple(authorities)
    requirements = tuple(requirements)
    authorities_by_provider_id = {authority.provider_id: authority for authority in authorities}
    requirement_provider_ids = {requirement.provider_id for requirement in requirements}

    for requirement in requirements:
        authority = authorities_by_provider_id.get(requirement.provider_id)
        if authority is None:
            return (
                "model inference downstream requirement provider has no authority "
                f"declaration: {requirement.provider_id}."
            )
        if (
            authority.provider_class != PROVIDER_CLASS_COMPOSITE_MODEL
            or authority.data_egress_class != DATA_EGRESS_CLASS_DELEGATED
            or authority.connection_type_id is not None
        ):
            return (
                "composite model provider authority must be composite_model/delegated "
                f"without a primary connection type: {requirement.provider_id}."
            )

    for authority in authorities:
        is_composite = (
            authority.provider_class == PROVIDER_CLASS_COMPOSITE_MODEL
            or authority.data_egress_class == DATA_EGRESS_CLASS_DELEGATED
        )
        if is_composite and authority.provider_id not in requirement_provider_ids:
            return (
                "composite model provider authority lacks a downstream requirement: "
                f"{authority.provider_id}."
            )
    return None


def malformed_provider_descriptor_detail(index: int, provider: Any) -> str:
    return (
        "malformed provider descriptor at index "
        f"{index}: expected ActiveCapabilityProviderDescriptor, "
        f"got {type(provider).__name__}"
    )


def malformed_provider_handler_detail(index: int, handler: Any) -> str:
    return (
        "malformed provider handler at index "
        f"{index}: expected ProviderHandlerReference, got {type(handler).__name__}"
    )


def malformed_provider_contract_claim_detail(index: int, claim: Any) -> str:
    return (
        "malformed provider contract claim at index "
        f"{index}: expected ProviderContractClaim, got {type(claim).__name__}"
    )


def malformed_model_inference_authority_detail(index: int, authority: Any) -> str:
    return (
        "malformed model inference authority at index "
        f"{index}: expected ModelInferenceProviderAuthorityDescriptor, "
        f"got {type(authority).__name__}"
    )


def malformed_model_embedding_authority_detail(index: int, authority: Any) -> str:
    return (
        "malformed model embedding authority at index "
        f"{index}: expected ModelEmbeddingProviderAuthorityDescriptor, "
        f"got {type(authority).__name__}"
    )


def malformed_model_provider_options_resolver_detail(index: int, resolver: Any) -> str:
    return (
        "malformed model provider options resolver at index "
        f"{index}: expected ModelProviderOptionsResolverReference, "
        f"got {type(resolver).__name__}"
    )


def malformed_agent_run_model_requirement_detail(
    index: int,
    requirement: Any,
) -> str:
    return (
        "malformed agent run model requirement at index "
        f"{index}: expected AgentRunModelRequirementDescriptor, "
        f"got {type(requirement).__name__}"
    )


def malformed_agent_run_memory_aware_requirement_detail(
    index: int,
    requirement: Any,
) -> str:
    return (
        "malformed agent run Memory-aware requirement at index "
        f"{index}: expected AgentRunMemoryAwareRuntimeRequirementDescriptor, "
        f"got {type(requirement).__name__}"
    )


def malformed_model_inference_downstream_requirement_detail(
    index: int,
    requirement: Any,
) -> str:
    return (
        "malformed model inference downstream requirement at index "
        f"{index}: expected ModelInferenceDownstreamProviderRequirementDescriptor, "
        f"got {type(requirement).__name__}"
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

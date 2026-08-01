from __future__ import annotations

import inspect
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from branespace.app.runtime.computer_supervisor_recipe import (
    validate_computer_execution_handler,
)
from branespace.kernel.domain.agents.agent_run_contracts import (
    AgentRunModelRequirementDescriptor,
)
from branespace.kernel.domain.agents.agent_run_primitives import (
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_SINGLE_MOVE_MODEL_ONLY_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.memory_aware_primitives import (
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.memory_aware_requirements import (
    AgentRunMemoryAwareRuntimeRequirementDescriptor,
)
from branespace.kernel.domain.agents.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_WORKER_HANDLER_FACET_ID,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    COMPUTER_EXECUTE_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_REVECTORIZE_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.models.model_embedding_authority import (
    ModelEmbeddingAuthorityScope,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_DELEGATED,
    PROVIDER_CLASS_COMPOSITE_MODEL,
)
from branespace.kernel.domain.models.model_inference_composites import (
    MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE,
    ModelInferenceDownstreamProviderRequirementDescriptor,
)
from branespace.kernel.services.capabilities.provider_contracts import (
    ProviderContractClaim,
    ProviderContractSidecarValidationError,
    provider_contract_identity,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    CapabilityRegistrationError,
)

from .computer_facets import (
    ComputerResourceResolverReference,
)
from .dtos import (
    AgentRunSequentialWorkerHandlerDeclaration,
    AppLifecycleHookDescriptor,
    MemoryActiveGenerationPinResolverReference,
    ModelEmbeddingProviderAuthorityDescriptor,
    ModelInferenceProviderAuthorityDescriptor,
    ModelProviderOptionsResolverReference,
    ProviderHandler,
    ProviderHandlerReference,
    require_non_empty,
)
from .lifecycle import AppLifecycleHookHandler, AppLifecycleHookHandlerReference

_MODEL_EMBED_RUNTIME_VALIDATION_VECTOR_SPACE_DIGEST = "sha256:" + "0" * 64
_MEMORY_ACTIVE_GENERATION_PIN_CAPABILITIES = frozenset(
    (
        MEMORY_OBSERVE_CAPABILITY_NAME,
        MEMORY_RECALL_CAPABILITY_NAME,
        MEMORY_REVECTORIZE_CAPABILITY_NAME,
    )
)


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
    _agent_run_sequential_worker_declarations: list[AgentRunSequentialWorkerHandlerDeclaration] = (
        field(default_factory=list, init=False)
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
    def agent_run_sequential_worker_declarations(
        self,
    ) -> tuple[AgentRunSequentialWorkerHandlerDeclaration, ...]:
        return tuple(self._agent_run_sequential_worker_declarations)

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
        if any(
            declaration.provider_id == normalized_provider_id
            for declaration in self._agent_run_sequential_worker_declarations
        ):
            raise CapabilityRegistrationError(
                "agent run provider already declares a sequential worker handler."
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
        if any(
            declaration.provider_id == normalized_provider_id
            for declaration in self._agent_run_sequential_worker_declarations
        ):
            raise CapabilityRegistrationError(
                "agent run provider already declares a sequential worker handler."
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

    def declare_agent_run_worker_handler(
        self,
        *,
        provider_id: str,
        execution_profile: str,
        staged_module_name: str,
        handler_name: str,
    ) -> None:
        try:
            normalized_provider_id = require_non_empty("provider_id", provider_id)
        except ValueError as exc:
            raise CapabilityRegistrationError(str(exc)) from exc
        if execution_profile != AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE:
            raise CapabilityRegistrationError(
                "sequential agent execution profile is not supported."
            )
        matching_providers = tuple(
            descriptor
            for descriptor in self._provider_descriptors
            if descriptor.provider_id == normalized_provider_id
            and descriptor.provider_plugin_id == self.plugin_id
        )
        if len(matching_providers) != 1:
            raise CapabilityRegistrationError(
                "sequential agent worker provider is not registered exactly once."
            )
        provider = matching_providers[0]
        if provider.capability_name != AGENT_RUN_CAPABILITY_NAME:
            raise CapabilityRegistrationError(
                "sequential agent worker provider must provide agent.run."
            )
        if provider.risk_class is not RiskClass.HIGH:
            raise CapabilityRegistrationError("agent.run provider risk class must be high.")
        if any(
            handler.provider_id == normalized_provider_id
            and handler.provider_plugin_id == self.plugin_id
            and handler.capability_name == AGENT_RUN_CAPABILITY_NAME
            for handler in self._provider_handlers
        ):
            raise CapabilityRegistrationError(
                "sequential agent worker provider cannot register an in-process handler."
            )
        if any(
            requirement.provider_id == normalized_provider_id
            for requirement in (
                *self._agent_run_model_requirements,
                *self._agent_run_memory_aware_requirements,
            )
        ):
            raise CapabilityRegistrationError(
                "agent run provider already declares another runtime requirement."
            )
        if any(
            declaration.provider_id == normalized_provider_id
            for declaration in self._agent_run_sequential_worker_declarations
        ):
            raise CapabilityRegistrationError(
                "sequential agent worker handler is already declared."
            )
        try:
            declaration = AgentRunSequentialWorkerHandlerDeclaration(
                provider_id=normalized_provider_id,
                provider_plugin_id=self.plugin_id,
                execution_profile=execution_profile,
                staged_module_name=staged_module_name,
                handler_name=handler_name,
                schema_id=AGENT_RUN_SEQUENTIAL_WORKER_HANDLER_FACET_ID,
                schema_version=1,
            )
        except (TypeError, ValueError) as exc:
            raise CapabilityRegistrationError(str(exc)) from exc
        self._agent_run_sequential_worker_declarations.append(declaration)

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


def rematerialize_provider_handler_reference(
    handler: ProviderHandlerReference,
) -> ProviderHandlerReference:
    return ProviderHandlerReference(
        provider_id=object.__getattribute__(handler, "provider_id"),
        provider_plugin_id=object.__getattribute__(handler, "provider_plugin_id"),
        capability_name=object.__getattribute__(handler, "capability_name"),
        handler=object.__getattribute__(handler, "handler"),
    )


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

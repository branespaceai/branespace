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
    AGENT_RUN_LIVE_SINGLE_MOVE_EXECUTION_PROFILES,
)
from branespace.kernel.domain.agents.memory_aware_primitives import (
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.memory_aware_requirements import (
    AgentRunMemoryAwareRuntimeRequirementDescriptor,
)
from branespace.kernel.domain.agents.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_WORKER_HANDLER_FACET_ID,
    AGENT_RUN_SUPPORTED_SEQUENTIAL_EXECUTION_PROFILES,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    COMPUTER_EXECUTE_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.construction_flows.primitives import (
    CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
)
from branespace.kernel.domain.domain_records.external_authority import (
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_DATA_EGRESS_CLASS,
)
from branespace.kernel.domain.domain_records.plugin_local_authority import (
    DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME,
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
from branespace.kernel.domain.tools.image_generation_authority_v2 import (
    ImageGenerationAuthorityScope,
)
from branespace.kernel.domain.tools.web_search_authority import WebSearchAuthorityScope
from branespace.kernel.services.capabilities.provider_contracts import (
    ProviderContractClaim,
    ProviderContractSidecarValidationError,
    provider_contract_identity,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    CapabilityRegistrationError,
)

from .agent_tool_facets import (
    AGENT_TOOL_CAPABILITIES,
    AGENT_TOOL_REQUIRED_RISK_CLASS,
    AgentToolProviderAuthorityDescriptor,
    AgentToolProviderOptionsResolverReference,
)
from .computer_facets import (
    ComputerResourceResolverReference,
)
from .domain_record_facets import DomainRecordExternalAuthorityDescriptor
from .dtos import (
    AgentRunSequentialWorkerHandlerDeclaration,
    AppLifecycleHookDescriptor,
    MemoryActiveGenerationPinResolverReference,
    ModelEmbeddingProviderAuthorityDescriptor,
    ModelInferenceProviderAuthorityDescriptor,
    ModelProviderAccountCatalogResolverReference,
    ModelProviderOptionsResolverReference,
    ProviderHandler,
    ProviderHandlerReference,
    require_non_empty,
)
from .lifecycle import AppLifecycleHookHandler, AppLifecycleHookHandlerReference
from .provider_registration_views import (
    build_construction_operator_registration,
    rematerialize_provider_handler_reference,
)
from .relevance_projection_worker_facets import relevance_runtime_registration_context

_MODEL_EMBED_RUNTIME_VALIDATION_VECTOR_SPACE_DIGEST = "sha256:" + "0" * 64
_MEMORY_ACTIVE_GENERATION_PIN_CAPABILITIES = frozenset(
    {
        MEMORY_OBSERVE_CAPABILITY_NAME,
        MEMORY_RECALL_CAPABILITY_NAME,
        MEMORY_REVECTORIZE_CAPABILITY_NAME,
    }
)
_ProviderDescriptorList = list[ActiveCapabilityProviderDescriptor]


@relevance_runtime_registration_context
@dataclass(frozen=True)
class RuntimeRegistrationContext:
    plugin_id: str
    _provider_descriptors: _ProviderDescriptorList = field(default_factory=list, init=False)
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
    _agent_tool_authorities: list[AgentToolProviderAuthorityDescriptor] = field(
        default_factory=list,
        init=False,
    )
    _domain_record_external_authorities: list[DomainRecordExternalAuthorityDescriptor] = field(
        default_factory=list, init=False
    )
    _agent_tool_provider_option_resolvers: list[AgentToolProviderOptionsResolverReference] = field(
        default_factory=list, init=False
    )
    _model_provider_option_resolvers: list[ModelProviderOptionsResolverReference] = field(
        default_factory=list,
        init=False,
    )
    _model_provider_account_catalog_resolvers: list[
        ModelProviderAccountCatalogResolverReference
    ] = field(default_factory=list, init=False)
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
    def agent_tool_authorities(self) -> tuple[AgentToolProviderAuthorityDescriptor, ...]:
        return tuple(self._agent_tool_authorities)

    @property
    def domain_record_external_authorities(
        self,
    ) -> tuple[DomainRecordExternalAuthorityDescriptor, ...]:
        return tuple(self._domain_record_external_authorities)

    @property
    def agent_tool_provider_option_resolvers(
        self,
    ) -> tuple[AgentToolProviderOptionsResolverReference, ...]:
        return tuple(self._agent_tool_provider_option_resolvers)

    @property
    def model_provider_option_resolvers(
        self,
    ) -> tuple[ModelProviderOptionsResolverReference, ...]:
        return tuple(self._model_provider_option_resolvers)

    @property
    def model_provider_account_catalog_resolvers(
        self,
    ) -> tuple[ModelProviderAccountCatalogResolverReference, ...]:
        return tuple(self._model_provider_account_catalog_resolvers)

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
        if descriptor.capability_name == CONSTRUCTION_TRANSFORM_CAPABILITY_NAME:
            raise CapabilityRegistrationError(
                "construction.transform must be registered with provide_construction_operator."
            )
        if descriptor.capability_name == DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME:
            raise CapabilityRegistrationError(
                "domain.records.plugin_local_authority requires its deferred specialized "
                "runtime registration context."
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

    def provide_construction_operator(
        self,
        *,
        provider_id: str,
        steward_plugin_id: str,
        contract_id: str,
        contract_digest: str,
        handler: ProviderHandler,
    ) -> None:
        descriptor, handler_ref, claim = build_construction_operator_registration(
            plugin_id=self.plugin_id,
            provider_id=provider_id,
            steward_plugin_id=steward_plugin_id,
            contract_id=contract_id,
            contract_digest=contract_digest,
            handler=handler,
            provider_descriptors=self._provider_descriptors,
            provider_handlers=self._provider_handlers,
            provider_contract_claims=self._provider_contract_claims,
        )
        self._provider_descriptors.append(descriptor)
        self._provider_handlers.append(handler_ref)
        self._provider_contract_claims.append(claim)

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

    def declare_domain_record_external_authority(
        self,
        *,
        mode_id: str,
        provider_id: str,
        connection_type_id: str,
    ) -> None:
        """Bind one declared external mode to its same-plugin runtime provider."""

        try:
            descriptor = DomainRecordExternalAuthorityDescriptor(
                mode_id=mode_id,
                provider_id=provider_id,
                provider_plugin_id=self.plugin_id,
                data_egress_class=DOMAIN_RECORD_EXTERNAL_AUTHORITY_DATA_EGRESS_CLASS,
                connection_type_id=connection_type_id,
            )
        except ValueError as exc:
            raise CapabilityRegistrationError(str(exc)) from exc
        matching_providers = tuple(
            provider
            for provider in self._provider_descriptors
            if provider.provider_id == descriptor.provider_id
            and provider.provider_plugin_id == self.plugin_id
            and provider.capability_name == DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME
            and provider.risk_class is RiskClass.HIGH
        )
        if len(matching_providers) != 1:
            raise CapabilityRegistrationError(
                "external domain-record authority requires one exact high-risk provider."
            )
        matching_handlers = tuple(
            handler
            for handler in self._provider_handlers
            if handler.provider_id == descriptor.provider_id
            and handler.provider_plugin_id == self.plugin_id
            and handler.capability_name == DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME
        )
        if len(matching_handlers) != 1 or not matching_handlers[0].accepts_context:
            raise CapabilityRegistrationError(
                "external domain-record authority requires one context-accepting handler."
            )
        if any(
            item.mode_id == descriptor.mode_id or item.provider_id == descriptor.provider_id
            for item in self._domain_record_external_authorities
        ):
            raise CapabilityRegistrationError(
                "external domain-record authority is already declared."
            )
        self._domain_record_external_authorities.append(descriptor)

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

    def declare_agent_tool_authority(
        self,
        *,
        provider_id: str,
        capability_name: str,
        provider_class: str,
        data_egress_class: str,
        connection_type_id: str | None = None,
    ) -> None:
        normalized_provider_id = require_non_empty("provider_id", provider_id)
        normalized_capability = require_non_empty("capability_name", capability_name)
        if normalized_capability not in AGENT_TOOL_CAPABILITIES:
            raise CapabilityRegistrationError("agent tool capability is unsupported.")
        matching = tuple(
            provider
            for provider in self._provider_descriptors
            if provider.provider_id == normalized_provider_id
            and provider.provider_plugin_id == self.plugin_id
        )
        if (
            len(matching) != 1
            or matching[0].capability_name != normalized_capability
            or matching[0].risk_class is not AGENT_TOOL_REQUIRED_RISK_CLASS
        ):
            raise CapabilityRegistrationError(
                "agent tool authority must match one exact high-risk provider."
            )
        if any(
            item.provider_id == normalized_provider_id
            and item.capability_name == normalized_capability
            for item in self._agent_tool_authorities
        ):
            raise CapabilityRegistrationError("agent tool authority is already declared.")
        try:
            authority_type = (
                ImageGenerationAuthorityScope
                if normalized_capability == "image.generate"
                else WebSearchAuthorityScope
            )
            authority_type.from_parts(
                provider_id=normalized_provider_id,
                provider_plugin_id=self.plugin_id,
                provider_class=provider_class,
                model_id="runtime-authority-validation",
                data_egress_class=data_egress_class,
                connection_type_id=connection_type_id,
            )
            descriptor = AgentToolProviderAuthorityDescriptor(
                provider_id=normalized_provider_id,
                provider_plugin_id=self.plugin_id,
                capability_name=normalized_capability,
                provider_class=provider_class,
                data_egress_class=data_egress_class,
                connection_type_id=connection_type_id,
            )
        except (TypeError, ValueError) as exc:
            raise CapabilityRegistrationError(str(exc)) from exc
        self._agent_tool_authorities.append(descriptor)

    def declare_agent_tool_provider_options(
        self,
        *,
        provider_id: str,
        capability_name: str,
        resolver: Callable[[Any, Any], Any],
    ) -> None:
        normalized_provider_id = require_non_empty("provider_id", provider_id)
        normalized_capability = require_non_empty("capability_name", capability_name)
        matching = tuple(
            provider
            for provider in self._provider_descriptors
            if provider.provider_id == normalized_provider_id
            and provider.provider_plugin_id == self.plugin_id
        )
        if (
            len(matching) != 1
            or matching[0].capability_name != normalized_capability
            or normalized_capability not in AGENT_TOOL_CAPABILITIES
        ):
            raise CapabilityRegistrationError(
                "agent tool provider options must match one exact provider."
            )
        if any(
            item.provider_id == normalized_provider_id
            and item.capability_name == normalized_capability
            for item in self._agent_tool_provider_option_resolvers
        ):
            raise CapabilityRegistrationError("agent tool provider options are already declared.")
        try:
            reference = AgentToolProviderOptionsResolverReference(
                provider_id=normalized_provider_id,
                provider_plugin_id=self.plugin_id,
                capability_name=normalized_capability,
                resolver=resolver,
            )
        except (TypeError, ValueError) as exc:
            raise CapabilityRegistrationError(str(exc)) from exc
        self._agent_tool_provider_option_resolvers.append(reference)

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

    def declare_model_provider_account_catalog(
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
                "model provider account catalog provider is not registered exactly once."
            )
        provider = matching_providers[0]
        if provider.capability_name not in {
            MODEL_INFER_CAPABILITY_NAME,
            MODEL_EMBED_CAPABILITY_NAME,
        }:
            raise CapabilityRegistrationError(
                "model provider account catalog must belong to model.infer or model.embed."
            )
        if any(
            reference.provider_id == normalized_provider_id
            for reference in self._model_provider_account_catalog_resolvers
        ):
            raise CapabilityRegistrationError("model provider account catalog is already declared.")
        try:
            reference = ModelProviderAccountCatalogResolverReference(
                provider_id=normalized_provider_id,
                provider_plugin_id=self.plugin_id,
                capability_name=provider.capability_name,
                resolver=resolver,
            )
        except (TypeError, ValueError) as exc:
            raise CapabilityRegistrationError(str(exc)) from exc
        self._model_provider_account_catalog_resolvers.append(reference)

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
        if matching_providers[0].capability_name == CONSTRUCTION_TRANSFORM_CAPABILITY_NAME:
            raise ProviderContractSidecarValidationError(
                "construction operator contract claim is registered atomically by "
                "provide_construction_operator."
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
        if execution_profile not in AGENT_RUN_LIVE_SINGLE_MOVE_EXECUTION_PROFILES:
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
            and requirement.execution_profile == execution_profile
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
        if execution_profile not in AGENT_RUN_SUPPORTED_SEQUENTIAL_EXECUTION_PROFILES:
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
            and declaration.execution_profile == execution_profile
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

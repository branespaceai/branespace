"""Callback-free normalization of declared agent and model runtime requirements."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from branespace.kernel.domain.agents.agent_run_contracts import (
    AgentRunModelRequirementDescriptor,
)
from branespace.kernel.domain.agents.agent_run_primitives import (
    AGENT_RUN_CAPABILITY_NAME,
)
from branespace.kernel.domain.agents.memory_aware_requirements import (
    AgentRunMemoryAwareRuntimeRequirementDescriptor,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference_composites import (
    ModelInferenceDownstreamProviderRequirementDescriptor,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)
from branespace.kernel.services.plugins.activated_contracts import ActivatedPluginManifest

from .dtos import ProviderHandlerReference
from .registration import (
    RuntimeRegistrationContext,
    rematerialize_provider_handler_reference,
)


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

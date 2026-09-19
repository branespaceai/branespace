"""Callback-free normalization of declared agent and model runtime requirements."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, NoReturn, final

from branespace.app.runtime.agent_worker.recipe import (
    AgentRunSequentialWorkerLaunchRecipe,
    rematerialize_agent_run_sequential_worker_launch_recipe,
)
from branespace.app.runtime.plugins.artifacts import PluginRuntimeArtifactSnapshot
from branespace.app.runtime.plugins.snapshot_imports import (
    RuntimeArtifactImportProvenance,
    runtime_artifact_module_records,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_requirements import (
    AgentRunMemoryAwareRuntimeRequirementDescriptor,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunModelRequirementDescriptor,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_LIVE_SINGLE_MOVE_EXECUTION_PROFILES,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_CONTRACT_SEQUENTIAL_EXECUTION_PROFILES,
    AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES,
    AGENT_RUN_FUNCTION_TOOLS_WORKER_HANDLER_FACET_ID,
    AGENT_RUN_SEQUENTIAL_WORKER_HANDLER_FACET_ID,
    AgentRunSequentialRuntimeRequirementDescriptor,
)
from branespace.kernel.domain.extensions.runtime_artifacts import (
    validate_runtime_artifact_paths,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference_composites import (
    ModelInferenceDownstreamProviderRequirementDescriptor,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    CapabilityRegistrationError,
)
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)

from ..loading.dtos import (
    AgentRunSequentialWorkerHandlerDeclaration,
    ProviderHandlerReference,
    require_non_empty,
)
from ..loading.provider_registration_views import rematerialize_provider_handler_reference

if TYPE_CHECKING:
    from ..loading.registration import RuntimeRegistrationContext


class AgentRunRuntimeRegistration:
    """Stage worker declarations beside their exact materialization rules."""

    @property
    def agent_run_sequential_worker_declarations(
        self,
    ) -> tuple[AgentRunSequentialWorkerHandlerDeclaration, ...]:
        return tuple(self._agent_run_sequential_worker_declarations)

    def declare_agent_run_worker_handler(
        self,
        *,
        provider_id: str,
        execution_profile: str,
        staged_module_name: str,
        handler_name: str,
        host_derived_tool_leaf_requirements: bool = False,
    ) -> None:
        try:
            normalized_provider_id = require_non_empty("provider_id", provider_id)
        except ValueError as exc:
            raise CapabilityRegistrationError(str(exc)) from exc
        function_tools = execution_profile in AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES
        if (
            type(host_derived_tool_leaf_requirements) is not bool
            or host_derived_tool_leaf_requirements != function_tools
        ):
            raise CapabilityRegistrationError(
                "function-tool workers require an explicit finite leaf requirement opt-in."
            )
        if execution_profile not in AGENT_RUN_CONTRACT_SEQUENTIAL_EXECUTION_PROFILES:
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
                schema_id=AGENT_RUN_FUNCTION_TOOLS_WORKER_HANDLER_FACET_ID
                if function_tools
                else AGENT_RUN_SEQUENTIAL_WORKER_HANDLER_FACET_ID,
                schema_version=2 if function_tools else 1,
                host_derived_tool_leaf_requirements=host_derived_tool_leaf_requirements,
            )
        except (TypeError, ValueError) as exc:
            raise CapabilityRegistrationError(str(exc)) from exc
        self._agent_run_sequential_worker_declarations.append(declaration)


class AgentRunSequentialWorkerFacetValidationError(ValueError):
    """Raised when one sequential worker declaration cannot be materialized."""


@dataclass(frozen=True, slots=True, repr=False)
class AgentRunSequentialWorkerHandlerRegistration:
    """Inspection identity only; the parent retains no dynamic callable."""

    provider_id: str
    provider_plugin_id: str
    capability_name: str = AGENT_RUN_CAPABILITY_NAME

    def __post_init__(self) -> None:
        object.__setattr__(self, "provider_id", require_non_empty("provider_id", self.provider_id))
        object.__setattr__(
            self,
            "provider_plugin_id",
            require_non_empty("provider_plugin_id", self.provider_plugin_id),
        )
        if self.capability_name != AGENT_RUN_CAPABILITY_NAME:
            raise ValueError("sequential worker handler must provide agent.run.")

    @property
    def accepts_context(self) -> bool:
        return True

    def __repr__(self) -> str:
        return "<sequential agent worker handler registration>"


@final
class AgentRunSequentialWorkerRuntimeFacet:
    __slots__ = ("_handler_registration", "_provider", "_recipe", "_requirement")

    def __init__(
        self,
        *,
        provider: ActiveCapabilityProviderDescriptor,
        requirement: AgentRunSequentialRuntimeRequirementDescriptor,
        recipe: AgentRunSequentialWorkerLaunchRecipe,
    ) -> None:
        exact_provider = rematerialize_provider(provider)
        if exact_provider.capability_name != AGENT_RUN_CAPABILITY_NAME:
            raise ValueError("sequential worker provider must provide agent.run.")
        if exact_provider.risk_class is not RiskClass.HIGH:
            raise ValueError("agent.run provider risk class must be high.")
        exact_requirement = rematerialize_requirement(requirement)
        exact_recipe = rematerialize_recipe(recipe)
        identity = (exact_provider.provider_id, exact_provider.provider_plugin_id)
        if (
            exact_requirement.provider_id,
            exact_requirement.provider_plugin_id,
        ) != identity:
            raise ValueError("sequential runtime requirement does not match provider.")
        if (exact_recipe.provider_id, exact_recipe.provider_plugin_id) != identity:
            raise ValueError("sequential worker recipe does not match provider.")
        if exact_requirement.execution_profile != exact_recipe.execution_profile:
            raise ValueError("sequential worker profile declarations do not match.")
        object.__setattr__(self, "_provider", exact_provider)
        object.__setattr__(self, "_requirement", exact_requirement)
        object.__setattr__(self, "_recipe", exact_recipe)
        object.__setattr__(
            self,
            "_handler_registration",
            AgentRunSequentialWorkerHandlerRegistration(
                provider_id=exact_provider.provider_id,
                provider_plugin_id=exact_provider.provider_plugin_id,
            ),
        )

    @property
    def provider(self) -> ActiveCapabilityProviderDescriptor:
        return self._provider

    @property
    def provider_id(self) -> str:
        return self.provider.provider_id

    @property
    def provider_plugin_id(self) -> str:
        return self.provider.provider_plugin_id

    @property
    def runtime_requirement(self) -> AgentRunSequentialRuntimeRequirementDescriptor:
        return self._requirement

    @property
    def worker_launch_recipe(self) -> AgentRunSequentialWorkerLaunchRecipe:
        return self._recipe

    @property
    def handler_registration(self) -> AgentRunSequentialWorkerHandlerRegistration:
        return self._handler_registration

    def __repr__(self) -> str:
        return "<sequential agent worker runtime facet>"

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError("sequential agent worker runtime facets are immutable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("sequential agent worker runtime facets are process-local.")

    def __copy__(self) -> NoReturn:
        raise TypeError("sequential agent worker runtime facets are process-local.")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError("sequential agent worker runtime facets are process-local.")


def materialize_agent_run_sequential_worker_facets(
    activated: ActivatedPluginManifest,
    *,
    providers: Iterable[ActiveCapabilityProviderDescriptor],
    declarations: Iterable[AgentRunSequentialWorkerHandlerDeclaration],
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot | None,
    runtime_import_provenance: RuntimeArtifactImportProvenance | None,
) -> tuple[AgentRunSequentialWorkerRuntimeFacet, ...]:
    declaration_items = tuple(declarations)
    if not declaration_items:
        return ()
    if not activated.manifest.runtime_artifacts or activated.runtime_artifact_revision is None:
        raise AgentRunSequentialWorkerFacetValidationError(
            "sequential agent worker requires declared activated runtime artifacts."
        )
    artifact_paths, module_names = _verified_runtime_modules(
        activated,
        runtime_artifact_snapshot=runtime_artifact_snapshot,
    )
    if type(runtime_import_provenance) is not RuntimeArtifactImportProvenance:
        raise AgentRunSequentialWorkerFacetValidationError(
            "sequential agent worker requires exact parent import provenance."
        )
    imported_module_names = tuple(runtime_import_provenance.module_names)
    providers_by_id: dict[str, list[ActiveCapabilityProviderDescriptor]] = {}
    for provider in providers:
        providers_by_id.setdefault(provider.provider_id, []).append(provider)

    facets: list[AgentRunSequentialWorkerRuntimeFacet] = []
    for declaration in declaration_items:
        exact = rematerialize_declaration(declaration)
        matching = tuple(
            provider
            for provider in providers_by_id.get(exact.provider_id, ())
            if provider.provider_plugin_id == activated.plugin_id
        )
        if len(matching) != 1:
            raise AgentRunSequentialWorkerFacetValidationError(
                "sequential agent worker declaration has no unique provider descriptor."
            )
        if exact.staged_module_name not in module_names:
            raise AgentRunSequentialWorkerFacetValidationError(
                "sequential agent worker module is absent from the activated artifact."
            )
        if exact.staged_module_name in imported_module_names:
            raise AgentRunSequentialWorkerFacetValidationError(
                "sequential agent worker module was imported in the parent process."
            )
        requirement = AgentRunSequentialRuntimeRequirementDescriptor(
            provider_id=exact.provider_id,
            provider_plugin_id=exact.provider_plugin_id,
            execution_profile=exact.execution_profile,
        )
        recipe = AgentRunSequentialWorkerLaunchRecipe(
            provider_id=exact.provider_id,
            provider_plugin_id=exact.provider_plugin_id,
            activated_manifest_digest=activated.manifest_digest,
            runtime_artifact_revision=activated.runtime_artifact_revision,
            runtime_artifact_paths=artifact_paths,
            staged_module_name=exact.staged_module_name,
            handler_name=exact.handler_name,
            execution_profile=exact.execution_profile,
        )
        facets.append(
            AgentRunSequentialWorkerRuntimeFacet(
                provider=matching[0],
                requirement=requirement,
                recipe=recipe,
            )
        )
    return tuple(facets)


def rematerialize_declaration(
    declaration: AgentRunSequentialWorkerHandlerDeclaration,
) -> AgentRunSequentialWorkerHandlerDeclaration:
    if type(declaration) is not AgentRunSequentialWorkerHandlerDeclaration:
        raise TypeError("sequential worker declaration is malformed.")
    exact = AgentRunSequentialWorkerHandlerDeclaration(
        provider_id=object.__getattribute__(declaration, "provider_id"),
        provider_plugin_id=object.__getattribute__(declaration, "provider_plugin_id"),
        execution_profile=object.__getattribute__(declaration, "execution_profile"),
        staged_module_name=object.__getattribute__(declaration, "staged_module_name"),
        handler_name=object.__getattribute__(declaration, "handler_name"),
        schema_id=object.__getattribute__(declaration, "schema_id"),
        schema_version=object.__getattribute__(declaration, "schema_version"),
        host_derived_tool_leaf_requirements=object.__getattribute__(
            declaration, "host_derived_tool_leaf_requirements"
        ),
    )
    if exact.execution_profile not in AGENT_RUN_CONTRACT_SEQUENTIAL_EXECUTION_PROFILES:
        raise ValueError("sequential agent execution profile is not supported.")
    function_tools = exact.execution_profile in AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES
    expected_facet = (
        AGENT_RUN_FUNCTION_TOOLS_WORKER_HANDLER_FACET_ID
        if function_tools
        else AGENT_RUN_SEQUENTIAL_WORKER_HANDLER_FACET_ID
    )
    if (
        exact.schema_id != expected_facet
        or exact.host_derived_tool_leaf_requirements != function_tools
    ):
        raise ValueError("sequential agent worker handler facet id is invalid.")
    if exact.schema_version != (2 if function_tools else 1):
        raise ValueError("sequential agent worker handler schema version is invalid.")
    if declaration != exact or declaration.payload != exact.payload:
        raise ValueError("sequential worker declaration is invalid.")
    return exact


def rematerialize_provider(
    provider: ActiveCapabilityProviderDescriptor,
) -> ActiveCapabilityProviderDescriptor:
    if type(provider) is not ActiveCapabilityProviderDescriptor:
        raise TypeError("sequential worker provider declaration is malformed.")
    exact = ActiveCapabilityProviderDescriptor(
        provider_id=object.__getattribute__(provider, "provider_id"),
        provider_plugin_id=object.__getattribute__(provider, "provider_plugin_id"),
        capability_name=object.__getattribute__(provider, "capability_name"),
        risk_class=object.__getattribute__(provider, "risk_class"),
    )
    if exact != provider:
        raise ValueError("sequential worker provider declaration is invalid.")
    return exact


def rematerialize_requirement(
    requirement: AgentRunSequentialRuntimeRequirementDescriptor,
) -> AgentRunSequentialRuntimeRequirementDescriptor:
    if type(requirement) is not AgentRunSequentialRuntimeRequirementDescriptor:
        raise TypeError("sequential runtime requirement is malformed.")
    exact = AgentRunSequentialRuntimeRequirementDescriptor(
        provider_id=requirement.provider_id,
        provider_plugin_id=requirement.provider_plugin_id,
        execution_profile=requirement.execution_profile,
    )
    if exact != requirement:
        raise ValueError("sequential runtime requirement is invalid.")
    return exact


def rematerialize_recipe(
    recipe: AgentRunSequentialWorkerLaunchRecipe,
) -> AgentRunSequentialWorkerLaunchRecipe:
    return rematerialize_agent_run_sequential_worker_launch_recipe(recipe)


def _verified_runtime_modules(
    activated: ActivatedPluginManifest,
    *,
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot | None,
) -> tuple[tuple[str, ...], frozenset[str]]:
    if type(runtime_artifact_snapshot) is not PluginRuntimeArtifactSnapshot:
        raise AgentRunSequentialWorkerFacetValidationError(
            "sequential agent worker requires an exact runtime artifact snapshot."
        )
    try:
        artifact_paths = validate_runtime_artifact_paths(
            tuple(artifact.path for artifact in runtime_artifact_snapshot.artifacts)
        )
        content_paths = validate_runtime_artifact_paths(
            tuple(path for path, _content in runtime_artifact_snapshot.contents)
        )
        modules = frozenset(runtime_artifact_module_records(runtime_artifact_snapshot))
    except Exception as exc:
        raise AgentRunSequentialWorkerFacetValidationError(
            "sequential agent worker runtime artifact snapshot is malformed."
        ) from exc
    if (
        runtime_artifact_snapshot.plugin_id != activated.plugin_id
        or runtime_artifact_snapshot.runtime_artifact_revision
        != activated.runtime_artifact_revision
        or artifact_paths != activated.manifest.runtime_artifacts
        or content_paths != artifact_paths
    ):
        raise AgentRunSequentialWorkerFacetValidationError(
            "sequential agent worker runtime artifact snapshot does not match activation."
        )
    return artifact_paths, modules


def typed_agent_run_sequential_worker_declarations_from_context(
    context: RuntimeRegistrationContext,
    *,
    providers: Iterable[ActiveCapabilityProviderDescriptor],
    handlers: Iterable[ProviderHandlerReference],
) -> tuple[tuple[AgentRunSequentialWorkerHandlerDeclaration, ...], str | None]:
    providers_by_id: dict[str, list[ActiveCapabilityProviderDescriptor]] = {}
    for provider in providers:
        providers_by_id.setdefault(provider.provider_id, []).append(provider)
    handlers_by_id: dict[str, list[ProviderHandlerReference]] = {}
    for handler in handlers:
        handlers_by_id.setdefault(handler.provider_id, []).append(handler)

    declarations: list[AgentRunSequentialWorkerHandlerDeclaration] = []
    seen_handler_keys: set[tuple[str, str]] = set()
    for index, staged in enumerate(context.agent_run_sequential_worker_declarations):
        try:
            declaration = rematerialize_declaration(staged)
        except (AttributeError, TypeError, ValueError) as exc:
            return (), f"invalid sequential agent worker declaration at index {index}: {exc}"
        if declaration.provider_plugin_id != context.plugin_id:
            return (), "sequential agent worker plugin id does not match loaded plugin"
        matching_providers = tuple(
            provider
            for provider in providers_by_id.get(declaration.provider_id, ())
            if provider.provider_plugin_id == context.plugin_id
        )
        if len(matching_providers) != 1:
            return (), (
                "sequential agent worker declaration has no unique same-plugin provider: "
                f"{declaration.provider_id}."
            )
        provider = matching_providers[0]
        if provider.capability_name != AGENT_RUN_CAPABILITY_NAME:
            return (), (
                "sequential agent worker provider must provide agent.run: "
                f"{declaration.provider_id}."
            )
        if provider.risk_class is not RiskClass.HIGH:
            return (), f"agent.run provider risk class must be high: {declaration.provider_id}."
        matching_handlers = tuple(
            handler
            for handler in handlers_by_id.get(declaration.provider_id, ())
            if handler.provider_plugin_id == context.plugin_id
            and handler.capability_name == AGENT_RUN_CAPABILITY_NAME
        )
        if matching_handlers:
            return (), (
                "sequential agent worker provider cannot have an in-process handler: "
                f"{declaration.provider_id}."
            )
        handler_key = (declaration.provider_id, declaration.execution_profile)
        if handler_key in seen_handler_keys:
            return (), (
                "sequential agent worker handler is already declared for execution profile: "
                f"{declaration.provider_id} / {declaration.execution_profile}."
            )
        seen_handler_keys.add(handler_key)
        declarations.append(declaration)
    return tuple(declarations), None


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

    seen_requirement_keys: set[tuple[str, str]] = set()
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
        if requirement.execution_profile not in AGENT_RUN_LIVE_SINGLE_MOVE_EXECUTION_PROFILES:
            return (), (
                "invalid agent run model requirement at index "
                f"{index}: execution profile is unavailable for live registration"
            )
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
        requirement_key = (requirement.provider_id, requirement.execution_profile)
        if requirement_key in seen_requirement_keys:
            return (), (
                "agent run model requirement is already declared for execution profile: "
                f"{requirement.provider_id} / {requirement.execution_profile}."
            )
        seen_requirement_keys.add(requirement_key)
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
    sequential_worker_facets: Iterable[AgentRunSequentialWorkerRuntimeFacet] = (),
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
    sequential_worker_facets = tuple(sequential_worker_facets)
    sequential_provider_ids = {facet.provider_id for facet in sequential_worker_facets}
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
        if provider.provider_id in sequential_provider_ids:
            if matching_handlers:
                return (
                    "sequential agent worker provider cannot have an in-process handler: "
                    f"{provider.provider_id}."
                )
            continue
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
    if (memory_aware_requirement_provider_ids or sequential_provider_ids) and (
        not activated.manifest.runtime_artifacts or activated.runtime_artifact_revision is None
    ):
        return (
            "advanced agent.run provider requires declared activated runtime artifacts "
            "and a runtime artifact revision"
        )
    legacy_overlapping_provider_ids = sorted(
        model_requirement_provider_ids & memory_aware_requirement_provider_ids
    )
    if legacy_overlapping_provider_ids:
        return (
            "agent.run provider declares both model-only and Memory-aware requirements: "
            f"{legacy_overlapping_provider_ids[0]}."
        )
    profile_provider_sets = (
        model_requirement_provider_ids,
        memory_aware_requirement_provider_ids,
        sequential_provider_ids,
    )
    overlapping_provider_ids = sorted(
        provider_id
        for provider_id in set().union(*profile_provider_sets)
        if sum(provider_id in provider_ids for provider_ids in profile_provider_sets) > 1
    )
    if overlapping_provider_ids:
        return (
            "agent.run provider declares multiple runtime requirements: "
            f"{overlapping_provider_ids[0]}."
        )
    requirement_provider_ids = (
        model_requirement_provider_ids
        | memory_aware_requirement_provider_ids
        | sequential_provider_ids
    )
    missing_provider_ids = sorted(
        provider.provider_id
        for provider in agent_providers
        if provider.provider_id not in requirement_provider_ids
    )
    if missing_provider_ids:
        if not memory_aware_requirement_provider_ids and not sequential_provider_ids:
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

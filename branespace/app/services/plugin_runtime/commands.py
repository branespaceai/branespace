from __future__ import annotations

import importlib
import sys
import threading
from collections.abc import Iterable, Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any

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
from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.model_inference_authority import (
    DATA_EGRESS_CLASS_DELEGATED,
    PROVIDER_CLASS_COMPOSITE_MODEL,
)
from branespace.kernel.domain.model_inference_composites import (
    MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE,
    ModelInferenceCompositeValidationError,
    ModelInferenceDownstreamProviderRequirementDescriptor,
)
from branespace.kernel.domain.permissions import RiskClass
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

from .dtos import (
    PLUGIN_RUNTIME_OBSERVATION_EVENT_SOURCE,
    PLUGIN_RUNTIME_OBSERVATION_RECORDED_EVENT_TYPE,
    ActivatedPluginManifestDigest,
    ActiveProviderInspectionResult,
    AppLifecycleHookDescriptor,
    AppLifecycleHookInspectionResult,
    ModelInferenceProviderAuthorityDescriptor,
    PluginRuntimeInspectionResult,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    PluginRuntimeObservationResult,
    ProviderHandler,
    ProviderHandlerReference,
    require_non_empty,
    validate_app_lifecycle_signal,
)
from .lifecycle import AppLifecycleHookHandler, AppLifecycleHookHandlerReference

_PLUGIN_RUNTIME_IMPORT_LOCK = threading.RLock()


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
    _model_inference_authorities: list[ModelInferenceProviderAuthorityDescriptor] = field(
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
    def model_inference_authorities(
        self,
    ) -> tuple[ModelInferenceProviderAuthorityDescriptor, ...]:
        return tuple(self._model_inference_authorities)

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
            handler_ref = ProviderHandlerReference(
                provider_id=descriptor.provider_id,
                provider_plugin_id=descriptor.provider_plugin_id,
                capability_name=descriptor.capability_name,
                handler=handler,
            )
        self._provider_descriptors.append(descriptor)
        if handler_ref is not None:
            self._provider_handlers.append(handler_ref)

    def declare_model_inference_authority(
        self,
        *,
        provider_id: str,
        provider_class: str,
        data_egress_class: str,
        connection_type_id: str | None = None,
    ) -> None:
        normalized_provider_id = require_non_empty("provider_id", provider_id)
        if not any(
            descriptor.provider_id == normalized_provider_id
            and descriptor.provider_plugin_id == self.plugin_id
            for descriptor in self._provider_descriptors
        ):
            raise ValueError("model inference authority provider is not registered.")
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
        try:
            requirement = AgentRunModelRequirementDescriptor(
                provider_id=normalized_provider_id,
                provider_plugin_id=self.plugin_id,
                execution_profile=execution_profile,
            )
        except (TypeError, ValueError) as exc:
            raise CapabilityRegistrationError(str(exc)) from exc
        self._agent_run_model_requirements.append(requirement)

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


def rematerialize_provider_handler_reference(
    handler: ProviderHandlerReference,
) -> ProviderHandlerReference:
    return ProviderHandlerReference(
        provider_id=handler.provider_id,
        provider_plugin_id=handler.provider_plugin_id,
        capability_name=handler.capability_name,
        handler=handler.handler,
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
    agent_run_model_requirements: tuple[AgentRunModelRequirementDescriptor, ...] = ()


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
    model_inference_authorities: tuple[ModelInferenceProviderAuthorityDescriptor, ...] = ()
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

    @classmethod
    def empty(cls) -> PluginRuntimeLoadingResult:
        return cls(plugin_results=(), active_capabilities=ActiveCapabilityRegistry())

    @property
    def provider_handler_count(self) -> int:
        return len(self.provider_handlers)


def runtime_inspection_from_loading_result(
    result: PluginRuntimeLoadingResult,
    *,
    source_roots: Iterable[Path],
) -> PluginRuntimeInspectionResult:
    source_roots = tuple(source_roots)
    provider_handlers_by_id = {handler.provider_id: handler for handler in result.provider_handlers}
    return PluginRuntimeInspectionResult(
        source_roots=source_roots,
        source_error_count=result.source_error_count,
        source_conflict_count=result.source_conflict_count,
        lifecycle_error=result.lifecycle_error,
        activation_error=result.activation_error,
        plugin_results=result.plugin_results,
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
    )


def count_plugin_results(
    plugin_results: Iterable[PluginRuntimeLoadResult],
    state: PluginRuntimeLoadState,
) -> int:
    return sum(1 for result in plugin_results if result.state is state)


def active_provider_inspection_result(
    descriptor: ActiveCapabilityProviderDescriptor,
    *,
    handler: ProviderHandlerReference | None = None,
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
        ) = load_runtime_contribution(activated)
        plugin_results.append(plugin_result)
        if active_plugin is not None:
            contributions.append(
                RuntimeContribution(
                    plugin_result=plugin_result,
                    active_plugin=active_plugin,
                    provider_descriptors=provider_descriptors,
                    provider_handlers=provider_handlers,
                    model_inference_authorities=model_inference_authorities,
                    model_inference_downstream_requirements=(
                        model_inference_downstream_requirements
                    ),
                    app_lifecycle_hook_descriptors=app_lifecycle_hook_descriptors,
                    app_lifecycle_hook_handlers=app_lifecycle_hook_handlers,
                    agent_run_model_requirements=agent_run_model_requirements,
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
    ) = publish_runtime_contributions(
        plugin_results=plugin_results,
        active_plugins=active_plugins,
        contributions=contributions,
    )

    return PluginRuntimeLoadingResult(
        plugin_results=tuple(plugin_results),
        active_capabilities=active_capabilities,
        activated_manifest_digests=tuple(
            ActivatedPluginManifestDigest(
                plugin_id=activated.plugin_id,
                manifest_digest=activated.manifest_digest,
            )
            for activated in activated_plugins
        ),
        provider_handlers=provider_handlers,
        model_inference_authorities=model_inference_authorities,
        model_inference_downstream_requirements=model_inference_downstream_requirements,
        agent_run_model_requirements=agent_run_model_requirements,
        app_lifecycle_hooks=app_lifecycle_hooks,
        app_lifecycle_hook_handlers=app_lifecycle_hook_handlers,
        source_error_count=len(discovery.errors),
        source_conflict_count=len(discovery.conflicts),
        lifecycle_error=lifecycle_error,
        activation_error=activation_error,
    )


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
def isolated_runtime_modules(module_name: str, *, manifest_path: str):
    plugin_dir = Path(manifest_path).parent.resolve()
    module_parts = module_name.split(".")
    module_prefixes = {".".join(module_parts[:index]) for index in range(1, len(module_parts) + 1)}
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


def run_runtime_entrypoint(
    entrypoint: str,
    *,
    manifest_path: str,
    context: RuntimeRegistrationContext,
) -> None:
    module_name, separator, attribute_name = entrypoint.partition(":")
    if separator != ":" or not module_name or not attribute_name:
        raise RuntimeEntrypointImportError("python entrypoint must use module:attribute format")
    plugin_module_path = resolve_plugin_local_module_path(
        module_name,
        plugin_dir=Path(manifest_path).parent,
    )
    if plugin_module_path is None:
        raise RuntimeEntrypointImportError(
            "runtime entrypoint module "
            f"{module_name!r} is not under activated plugin directory "
            f"{Path(manifest_path).parent}"
        )
    plugin_dir = Path(manifest_path).parent
    parent_package_error = plugin_local_parent_package_error(
        module_name,
        expected_path=plugin_module_path,
        plugin_dir=plugin_dir,
    )
    if parent_package_error is not None:
        raise RuntimeEntrypointImportError(parent_package_error)
    with (
        _PLUGIN_RUNTIME_IMPORT_LOCK,
        isolated_runtime_modules(module_name, manifest_path=manifest_path),
        plugin_import_path(manifest_path),
    ):
        try:
            module: ModuleType = importlib.import_module(module_name)
            origin_error = imported_module_origin_error(
                module_name,
                module,
                expected_path=plugin_module_path,
                plugin_dir=plugin_dir,
            )
            if origin_error is not None:
                raise RuntimeEntrypointImportError(origin_error)
            target = module
            for part in attribute_name.split("."):
                target = getattr(target, part)
            if not callable(target):
                raise RuntimeError("python runtime entrypoint is not callable")
        except RuntimeEntrypointImportError:
            raise
        except Exception as exc:
            raise RuntimeEntrypointImportError(str(exc)) from exc
        target(context)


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
    except FileNotFoundError:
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

    module_file = getattr(module, "__file__", None)
    if module_file is None:
        origin = "no module __file__"
    else:
        try:
            origin = str(Path(module_file).resolve(strict=True))
        except FileNotFoundError:
            origin = str(module_file)
    return (
        "runtime entrypoint module "
        f"{module_name!r} imported from {origin}, expected plugin-local file "
        f"{expected_path.resolve()} under activated plugin directory {plugin_dir}"
    )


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
]:
    provider_validation_failures = provider_validation_failures_for(
        contributions,
        active_plugins=active_plugins,
    )
    for plugin_id, detail in provider_handler_validation_failures_for(contributions).items():
        provider_validation_failures.setdefault(plugin_id, detail)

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
    except CapabilityRegistrationError as exc:
        active_capabilities = ActiveCapabilityRegistry()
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


def typed_provider_descriptors_from_context(
    context: RuntimeRegistrationContext,
) -> tuple[tuple[ActiveCapabilityProviderDescriptor, ...], str | None]:
    providers: list[ActiveCapabilityProviderDescriptor] = []
    for index, provider in enumerate(context.provider_descriptors):
        if not isinstance(provider, ActiveCapabilityProviderDescriptor):
            return (), malformed_provider_descriptor_detail(index, provider)
        providers.append(provider)
    return tuple(providers), None


def typed_provider_handlers_from_context(
    context: RuntimeRegistrationContext,
) -> tuple[tuple[ProviderHandlerReference, ...], str | None]:
    handlers: list[ProviderHandlerReference] = []
    for index, handler in enumerate(context.provider_handlers):
        if not isinstance(handler, ProviderHandlerReference):
            return (), malformed_provider_handler_detail(index, handler)
        handlers.append(handler)
    return tuple(handlers), None


def typed_model_inference_authorities_from_context(
    context: RuntimeRegistrationContext,
    *,
    providers: Iterable[ActiveCapabilityProviderDescriptor],
) -> tuple[tuple[ModelInferenceProviderAuthorityDescriptor, ...], str | None]:
    authorities: list[ModelInferenceProviderAuthorityDescriptor] = []
    provider_ids = {
        provider.provider_id
        for provider in providers
        if provider.provider_plugin_id == context.plugin_id
    }
    seen_provider_ids: set[str] = set()
    for index, authority in enumerate(context.model_inference_authorities):
        if not isinstance(authority, ModelInferenceProviderAuthorityDescriptor):
            return (), malformed_model_inference_authority_detail(index, authority)
        if authority.provider_plugin_id != context.plugin_id:
            return (), "model inference authority plugin id does not match loaded plugin"
        if authority.provider_id not in provider_ids:
            return (), (
                "model inference authority has no matching provider descriptor: "
                f"{authority.provider_id}."
            )
        if authority.provider_id in seen_provider_ids:
            return (), (f"model inference authority is already declared: {authority.provider_id}.")
        seen_provider_ids.add(authority.provider_id)
        authorities.append(authority)
    return tuple(authorities), None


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

    requirement_provider_ids = {requirement.provider_id for requirement in requirements}
    missing_provider_ids = sorted(
        provider.provider_id
        for provider in agent_providers
        if provider.provider_id not in requirement_provider_ids
    )
    if missing_provider_ids:
        return (
            "agent.run provider lacks required model requirement declaration: "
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


def malformed_model_inference_authority_detail(index: int, authority: Any) -> str:
    return (
        "malformed model inference authority at index "
        f"{index}: expected ModelInferenceProviderAuthorityDescriptor, "
        f"got {type(authority).__name__}"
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
        )

    context = RuntimeRegistrationContext(plugin_id=activated.plugin_id)
    try:
        run_runtime_entrypoint(
            entrypoint,
            manifest_path=activated.manifest_path,
            context=context,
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
        )
    except (
        AgentRunContractValidationError,
        CapabilityRegistrationError,
        ModelInferenceCompositeValidationError,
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
        )
    except Exception as exc:
        return (
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_ENTRYPOINT,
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
                sorted(handler.provider_id for handler in provider_handlers)
            ),
        ),
        active_plugin,
        provider_descriptors,
        provider_handlers,
        model_inference_authorities,
        model_inference_downstream_requirements,
        context.app_lifecycle_hook_descriptors,
        context.app_lifecycle_hook_handlers,
        agent_run_model_requirements,
    )

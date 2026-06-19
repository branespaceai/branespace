from __future__ import annotations

import importlib
import sys
from collections.abc import Callable, Iterable
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType

from branespace.app.runtime.plugin_sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.services.plugins.queries import (
    activation_statuses_for_home,
    lifecycle_records_for_home,
)
from branespace.bootstrap.home.paths import resolve_home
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

from .dtos import PluginRuntimeLoadResult, PluginRuntimeLoadState


@dataclass(frozen=True)
class RuntimeRegistrationContext:
    plugin_id: str
    _provider_descriptors: list[ActiveCapabilityProviderDescriptor] = field(
        default_factory=list,
        init=False,
    )

    @property
    def provider_descriptors(self) -> tuple[ActiveCapabilityProviderDescriptor, ...]:
        return tuple(self._provider_descriptors)

    def provide_capability(
        self,
        *,
        provider_id: str,
        capability_name: str,
        risk_class: RiskClass | str,
    ) -> None:
        self._provider_descriptors.append(
            ActiveCapabilityProviderDescriptor(
                provider_id=provider_id,
                provider_plugin_id=self.plugin_id,
                capability_name=capability_name,
                risk_class=risk_class,
            )
        )


RuntimeEntrypoint = Callable[[RuntimeRegistrationContext], object]


@dataclass(frozen=True)
class PluginRuntimeLoadingResult:
    plugin_results: tuple[PluginRuntimeLoadResult, ...]
    active_capabilities: ActiveCapabilityRegistry
    source_error_count: int = 0
    source_conflict_count: int = 0
    lifecycle_error: str | None = None
    activation_error: str | None = None

    @classmethod
    def empty(cls) -> PluginRuntimeLoadingResult:
        return cls(plugin_results=(), active_capabilities=ActiveCapabilityRegistry())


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

    activated_by_plugin_id = {record.plugin_id: record for record in activated_plugins}
    plugin_results: list[PluginRuntimeLoadResult] = []
    active_plugins: list[ActivePluginDescriptor] = []
    providers: list[ActiveCapabilityProviderDescriptor] = []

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

        plugin_result, active_plugin, provider_descriptors = load_runtime_contribution(activated)
        plugin_results.append(plugin_result)
        if active_plugin is not None:
            active_plugins.append(active_plugin)
            providers.extend(provider_descriptors)

    try:
        active_capabilities = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=active_plugins,
            providers=providers,
        )
    except CapabilityRegistrationError as exc:
        active_capabilities = ActiveCapabilityRegistry()
        plugin_results = [
            PluginRuntimeLoadResult(
                plugin_id=result.plugin_id,
                state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION
                if result.state is PluginRuntimeLoadState.LOADED
                else result.state,
                detail=str(exc) if result.state is PluginRuntimeLoadState.LOADED else result.detail,
                provider_ids=(),
            )
            for result in plugin_results
        ]

    return PluginRuntimeLoadingResult(
        plugin_results=tuple(plugin_results),
        active_capabilities=active_capabilities,
        source_error_count=len(discovery.errors),
        source_conflict_count=len(discovery.conflicts),
        lifecycle_error=lifecycle_error,
        activation_error=activation_error,
    )


@contextmanager
def plugin_import_path(manifest_path: str):
    plugin_dir = str(Path(manifest_path).parent)
    sys.path.insert(0, plugin_dir)
    try:
        yield
    finally:
        with suppress(ValueError):
            sys.path.remove(plugin_dir)


@contextmanager
def isolated_entrypoint_modules(module_name: str):
    module_parts = module_name.split(".")
    module_prefixes = {
        ".".join(module_parts[:index])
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
            if name in module_prefixes or name.startswith(module_prefix_dots):
                sys.modules.pop(name, None)
        sys.modules.update(previous_modules)


def load_entrypoint(entrypoint: str, *, manifest_path: str) -> RuntimeEntrypoint:
    module_name, separator, attribute_name = entrypoint.partition(":")
    if separator != ":" or not module_name or not attribute_name:
        raise RuntimeError("python entrypoint must use module:attribute format")
    with isolated_entrypoint_modules(module_name):
        with plugin_import_path(manifest_path):
            module: ModuleType = importlib.import_module(module_name)
        target = module
        for part in attribute_name.split("."):
            target = getattr(target, part)
        if not callable(target):
            raise RuntimeError("python runtime entrypoint is not callable")
        return target


def load_runtime_contribution(
    activated: ActivatedPluginManifest,
) -> tuple[
    PluginRuntimeLoadResult,
    ActivePluginDescriptor | None,
    tuple[ActiveCapabilityProviderDescriptor, ...],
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
        )

    try:
        runtime_entrypoint = load_entrypoint(entrypoint, manifest_path=activated.manifest_path)
    except Exception as exc:
        return (
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_IMPORT,
                detail=str(exc),
            ),
            None,
            (),
        )

    context = RuntimeRegistrationContext(plugin_id=activated.plugin_id)
    try:
        runtime_entrypoint(context)
    except CapabilityRegistrationError as exc:
        return (
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                detail=str(exc),
            ),
            None,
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
        )

    active_plugin = ActivePluginDescriptor(
        plugin_id=activated.plugin_id,
        required_capabilities=activated.manifest.capabilities.requires,
    )
    provider_descriptors = context.provider_descriptors
    return (
        PluginRuntimeLoadResult(
            plugin_id=activated.plugin_id,
            state=PluginRuntimeLoadState.LOADED,
            detail="runtime loaded",
            provider_ids=tuple(sorted(provider.provider_id for provider in provider_descriptors)),
        ),
        active_plugin,
        provider_descriptors,
    )

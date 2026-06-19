from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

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

        plugin_results.append(runtime_result_for_activated_without_import(activated))

    return PluginRuntimeLoadingResult(
        plugin_results=tuple(plugin_results),
        active_capabilities=ActiveCapabilityRegistry(),
        source_error_count=len(discovery.errors),
        source_conflict_count=len(discovery.conflicts),
        lifecycle_error=lifecycle_error,
        activation_error=activation_error,
    )


def runtime_result_for_activated_without_import(
    activated: ActivatedPluginManifest,
) -> PluginRuntimeLoadResult:
    if "python" not in activated.manifest.entrypoints:
        return PluginRuntimeLoadResult(
            plugin_id=activated.plugin_id,
            state=PluginRuntimeLoadState.SKIPPED_NO_RUNTIME_ENTRYPOINT,
            detail="activated plugin has no python runtime entrypoint",
        )
    return PluginRuntimeLoadResult(
        plugin_id=activated.plugin_id,
        state=PluginRuntimeLoadState.SKIPPED_NO_RUNTIME_ENTRYPOINT,
        detail="runtime import is not implemented yet",
    )

from __future__ import annotations

from dataclasses import dataclass, field

from branespace.app.services.plugin_runtime.dtos import PluginRuntimeLoadResult
from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
)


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

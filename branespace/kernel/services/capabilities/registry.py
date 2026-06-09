from __future__ import annotations

from collections.abc import Iterable

from branespace.kernel.domain.plugins import PluginManifest


class CapabilityRegistryError(ValueError):
    """Base error for capability registry failures."""


class CapabilityRegistrationError(CapabilityRegistryError):
    """Raised when capability declarations cannot be registered safely."""


class CapabilityNotFoundError(CapabilityRegistryError):
    """Raised when no provider is registered for a capability."""


class CapabilityAmbiguityError(CapabilityRegistryError):
    """Raised when a single-provider lookup finds multiple providers."""


class CapabilityRegistry:
    def __init__(self) -> None:
        self._plugin_ids: set[str] = set()
        self._providers_by_capability: dict[str, set[str]] = {}
        self._requirements_by_capability: dict[str, set[str]] = {}
        self._provided_by_plugin: dict[str, set[str]] = {}
        self._required_by_plugin: dict[str, set[str]] = {}

    @classmethod
    def from_manifests(cls, manifests: Iterable[PluginManifest]) -> CapabilityRegistry:
        registry = cls()
        for manifest in manifests:
            registry.register_manifest(manifest)
        return registry

    def register_manifest(self, manifest: PluginManifest) -> None:
        if manifest.id in self._plugin_ids:
            raise CapabilityRegistrationError(f"plugin is already registered: {manifest.id}.")

        self._plugin_ids.add(manifest.id)
        self._provided_by_plugin[manifest.id] = set(manifest.capabilities.provides)
        self._required_by_plugin[manifest.id] = set(manifest.capabilities.requires)

        for capability_name in manifest.capabilities.provides:
            self._providers_by_capability.setdefault(capability_name, set()).add(manifest.id)

        for capability_name in manifest.capabilities.requires:
            self._requirements_by_capability.setdefault(capability_name, set()).add(manifest.id)

    def providers_for(self, capability_name: str) -> tuple[str, ...]:
        return sorted_tuple(self._providers_by_capability.get(capability_name, ()))

    def provider_for(self, capability_name: str) -> str:
        providers = self.providers_for(capability_name)
        if not providers:
            raise CapabilityNotFoundError(
                f"no provider registered for capability: {capability_name}."
            )
        if len(providers) > 1:
            raise CapabilityAmbiguityError(
                f"multiple providers registered for capability: {capability_name}."
            )
        return providers[0]

    def required_by(self, capability_name: str) -> tuple[str, ...]:
        return sorted_tuple(self._requirements_by_capability.get(capability_name, ()))

    def provided_by_plugin(self, plugin_id: str) -> tuple[str, ...]:
        return sorted_tuple(self._provided_by_plugin.get(plugin_id, ()))

    def required_by_plugin(self, plugin_id: str) -> tuple[str, ...]:
        return sorted_tuple(self._required_by_plugin.get(plugin_id, ()))


def sorted_tuple(values: Iterable[str]) -> tuple[str, ...]:
    return tuple(sorted(values))

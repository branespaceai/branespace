from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.domain.plugins import PluginManifest


class ActiveCapabilityRegistryError(ValueError):
    """Base error for active capability registry failures."""


class CapabilityRegistrationError(ActiveCapabilityRegistryError):
    """Raised when capability declarations cannot be registered safely."""


class CapabilityNotFoundError(ActiveCapabilityRegistryError):
    """Raised when no provider is registered for a capability."""


class CapabilityAmbiguityError(ActiveCapabilityRegistryError):
    """Raised when a single-provider lookup finds multiple providers."""


@dataclass(frozen=True)
class CapabilityDescriptor:
    name: str
    provider_plugin_id: str
    risk_class: RiskClass | str

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", require_non_empty("name", self.name))
        object.__setattr__(
            self,
            "provider_plugin_id",
            require_non_empty("provider_plugin_id", self.provider_plugin_id),
        )
        object.__setattr__(self, "risk_class", validate_risk_class(self.risk_class))


class ActiveCapabilityRegistry:
    def __init__(self) -> None:
        self._plugin_ids: set[str] = set()
        self._providers_by_capability: dict[str, set[str]] = {}
        self._descriptors_by_capability: dict[str, set[CapabilityDescriptor]] = {}
        self._requirements_by_capability: dict[str, set[str]] = {}
        self._provided_by_plugin: dict[str, set[str]] = {}
        self._required_by_plugin: dict[str, set[str]] = {}

    @classmethod
    def from_active_manifests(
        cls,
        manifests: Iterable[PluginManifest],
    ) -> ActiveCapabilityRegistry:
        registry = cls()
        for manifest in manifests:
            registry.register_active_manifest(manifest)
        return registry

    def register_active_manifest(self, manifest: PluginManifest) -> None:
        if manifest.id in self._plugin_ids:
            raise CapabilityRegistrationError(f"plugin is already registered: {manifest.id}.")

        self._plugin_ids.add(manifest.id)
        self._provided_by_plugin[manifest.id] = {
            capability.name for capability in manifest.capabilities.provides
        }
        self._required_by_plugin[manifest.id] = set(manifest.capabilities.requires)

        for provided_capability in manifest.capabilities.provides:
            capability_name = provided_capability.name
            descriptor = CapabilityDescriptor(
                name=capability_name,
                provider_plugin_id=manifest.id,
                risk_class=provided_capability.risk_class,
            )
            self._providers_by_capability.setdefault(capability_name, set()).add(manifest.id)
            self._descriptors_by_capability.setdefault(capability_name, set()).add(descriptor)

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

    def descriptors_for(self, capability_name: str) -> tuple[CapabilityDescriptor, ...]:
        return tuple(
            sorted(
                self._descriptors_by_capability.get(capability_name, ()),
                key=lambda descriptor: descriptor.provider_plugin_id,
            )
        )

    def descriptor_for(self, capability_name: str) -> CapabilityDescriptor:
        descriptors = self.descriptors_for(capability_name)
        if not descriptors:
            raise CapabilityNotFoundError(
                f"no provider registered for capability: {capability_name}."
            )
        if len(descriptors) > 1:
            raise CapabilityAmbiguityError(
                f"multiple providers registered for capability: {capability_name}."
            )
        return descriptors[0]

    def required_by(self, capability_name: str) -> tuple[str, ...]:
        return sorted_tuple(self._requirements_by_capability.get(capability_name, ()))

    def has_plugin(self, plugin_id: str) -> bool:
        return plugin_id in self._plugin_ids

    def provided_by_plugin(self, plugin_id: str) -> tuple[str, ...]:
        return sorted_tuple(self._provided_by_plugin.get(plugin_id, ()))

    def required_by_plugin(self, plugin_id: str) -> tuple[str, ...]:
        return sorted_tuple(self._required_by_plugin.get(plugin_id, ()))

    def plugin_requires(self, plugin_id: str, capability_name: str) -> bool:
        return capability_name in self._required_by_plugin.get(plugin_id, ())


def sorted_tuple(values: Iterable[str]) -> tuple[str, ...]:
    return tuple(sorted(values))


def require_non_empty(field_name: str, value: str) -> str:
    if not isinstance(value, str):
        raise CapabilityRegistrationError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise CapabilityRegistrationError(f"{field_name} must not be empty or padded.")
    return value


def validate_risk_class(value: RiskClass | str) -> RiskClass:
    if isinstance(value, RiskClass):
        return value
    if isinstance(value, str):
        try:
            return RiskClass(value)
        except ValueError as exc:
            raise CapabilityRegistrationError("risk_class is not supported.") from exc
    raise CapabilityRegistrationError("risk_class must be a string.")

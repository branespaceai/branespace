from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from branespace.kernel.domain.governance.permissions import RiskClass


class ActiveCapabilityRegistryError(ValueError):
    """Base error for active capability registry failures."""


class CapabilityRegistrationError(ActiveCapabilityRegistryError):
    """Raised when capability declarations cannot be registered safely."""


class CapabilityNotFoundError(ActiveCapabilityRegistryError):
    """Raised when no provider is registered for a capability."""


class CapabilityAmbiguityError(ActiveCapabilityRegistryError):
    """Raised when a single-provider lookup finds multiple providers."""


@dataclass(frozen=True)
class ActiveCapabilityProviderDescriptor:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    risk_class: RiskClass | str

    def __post_init__(self) -> None:
        object.__setattr__(self, "provider_id", require_non_empty("provider_id", self.provider_id))
        object.__setattr__(
            self,
            "provider_plugin_id",
            require_non_empty("provider_plugin_id", self.provider_plugin_id),
        )
        if self.provider_id == self.provider_plugin_id:
            raise CapabilityRegistrationError(
                "provider_id must be distinct from provider_plugin_id."
            )
        object.__setattr__(
            self,
            "capability_name",
            require_non_empty("capability_name", self.capability_name),
        )
        object.__setattr__(self, "risk_class", validate_risk_class(self.risk_class))


@dataclass(frozen=True)
class ActivePluginDescriptor:
    plugin_id: str
    required_capabilities: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "plugin_id", require_non_empty("plugin_id", self.plugin_id))
        requirements = tuple(
            require_non_empty("required_capability", capability_name)
            for capability_name in self.required_capabilities
        )
        if len(requirements) != len(set(requirements)):
            raise CapabilityRegistrationError("required capabilities must not contain duplicates.")
        if "agent.run.tool_use" in requirements:
            raise CapabilityRegistrationError("agent.run.tool_use is a providerless host gate.")
        object.__setattr__(self, "required_capabilities", tuple(sorted(requirements)))


class ActiveCapabilityRegistry:
    def __init__(self) -> None:
        self._sealed = False
        self._plugin_ids: set[str] = set()
        self._provider_ids: set[str] = set()
        self._providers_by_capability: dict[str, set[str]] = {}
        self._descriptors_by_capability: dict[str, set[ActiveCapabilityProviderDescriptor]] = {}
        self._requirements_by_capability: dict[str, set[str]] = {}
        self._provided_by_plugin: dict[str, set[str]] = {}
        self._required_by_plugin: dict[str, set[str]] = {}

    @classmethod
    def from_descriptors(
        cls,
        *,
        active_plugins: Iterable[ActivePluginDescriptor],
        providers: Iterable[ActiveCapabilityProviderDescriptor],
    ) -> ActiveCapabilityRegistry:
        registry = cls()
        for active_plugin in active_plugins:
            registry.register_active_plugin(active_plugin)
        for provider in providers:
            registry.register_provider(provider)
        return registry

    def seal(self) -> None:
        self._sealed = True

    @property
    def sealed(self) -> bool:
        return self._sealed

    def register_active_plugin(self, descriptor: ActivePluginDescriptor) -> None:
        self._require_mutable()
        if descriptor.plugin_id in self._plugin_ids:
            raise CapabilityRegistrationError(
                f"plugin is already registered: {descriptor.plugin_id}."
            )
        if descriptor.plugin_id in self._provider_ids:
            raise CapabilityRegistrationError(
                f"plugin id conflicts with registered provider: {descriptor.plugin_id}."
            )

        self._plugin_ids.add(descriptor.plugin_id)
        self._provided_by_plugin[descriptor.plugin_id] = set()
        self._required_by_plugin[descriptor.plugin_id] = set(descriptor.required_capabilities)

        for capability_name in descriptor.required_capabilities:
            self._requirements_by_capability.setdefault(capability_name, set()).add(
                descriptor.plugin_id
            )

    def register_provider(self, descriptor: ActiveCapabilityProviderDescriptor) -> None:
        self._require_mutable()
        if descriptor.capability_name == "agent.run.tool_use":
            raise CapabilityRegistrationError("agent.run.tool_use is a providerless host gate.")
        if descriptor.provider_plugin_id not in self._plugin_ids:
            raise CapabilityRegistrationError(
                "provider plugin must be registered before its providers."
            )
        if descriptor.provider_id in self._provider_ids:
            raise CapabilityRegistrationError(
                f"provider is already registered: {descriptor.provider_id}."
            )
        if descriptor.provider_id in self._plugin_ids:
            raise CapabilityRegistrationError(
                f"provider id conflicts with active plugin: {descriptor.provider_id}."
            )

        self._provider_ids.add(descriptor.provider_id)
        self._providers_by_capability.setdefault(descriptor.capability_name, set()).add(
            descriptor.provider_id
        )
        self._descriptors_by_capability.setdefault(descriptor.capability_name, set()).add(
            descriptor
        )
        self._provided_by_plugin.setdefault(descriptor.provider_plugin_id, set()).add(
            descriptor.capability_name
        )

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

    def descriptors_for(
        self,
        capability_name: str,
    ) -> tuple[ActiveCapabilityProviderDescriptor, ...]:
        return tuple(
            sorted(
                self._descriptors_by_capability.get(capability_name, ()),
                key=lambda descriptor: descriptor.provider_id,
            )
        )

    def descriptors(self) -> tuple[ActiveCapabilityProviderDescriptor, ...]:
        return tuple(
            sorted(
                (
                    descriptor
                    for descriptors in self._descriptors_by_capability.values()
                    for descriptor in descriptors
                ),
                key=lambda descriptor: (
                    descriptor.capability_name,
                    descriptor.provider_id,
                    descriptor.provider_plugin_id,
                ),
            )
        )

    def descriptor_for(self, capability_name: str) -> ActiveCapabilityProviderDescriptor:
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

    def _require_mutable(self) -> None:
        if self._sealed:
            raise CapabilityRegistrationError("active capability registry is sealed.")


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
        if value != value.strip() or not value:
            raise CapabilityRegistrationError("risk_class must not be empty or padded.")
        try:
            return RiskClass(value)
        except ValueError as exc:
            raise CapabilityRegistrationError("risk_class is not supported.") from exc
    raise CapabilityRegistrationError("risk_class must be a string.")

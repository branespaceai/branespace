"""Fresh routing and binding registries with one provider per active plugin."""

from dataclasses import dataclass

from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)


@dataclass(frozen=True)
class ProviderSpec:
    provider_id: str
    plugin_id: str
    capability: str
    risk_class: RiskClass = RiskClass.LOW


def registry_with(*providers: ProviderSpec) -> ActiveCapabilityRegistry:
    return ActiveCapabilityRegistry.from_descriptors(
        active_plugins=[
            ActivePluginDescriptor(plugin_id=provider.plugin_id) for provider in providers
        ],
        providers=[
            ActiveCapabilityProviderDescriptor(
                provider_id=provider.provider_id,
                provider_plugin_id=provider.plugin_id,
                capability_name=provider.capability,
                risk_class=provider.risk_class,
            )
            for provider in providers
        ],
    )

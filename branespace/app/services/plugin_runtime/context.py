from __future__ import annotations

from dataclasses import dataclass, field

from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)


@dataclass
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

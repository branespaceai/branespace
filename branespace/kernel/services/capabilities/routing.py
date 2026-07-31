from __future__ import annotations

from branespace.kernel.domain.capabilities.capability_routing import (
    CapabilityRouteDecision,
    CapabilityRouteProvider,
    CapabilityRouteRequest,
    CapabilityRouteState,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
)


class CapabilityRoutePolicy:
    def __init__(self, registry: ActiveCapabilityRegistry) -> None:
        self._registry = registry

    def decide(self, request: CapabilityRouteRequest) -> CapabilityRouteDecision:
        providers = tuple(
            route_provider(descriptor)
            for descriptor in self._registry.descriptors_for(request.capability_name)
        )
        provider_count = len(providers)

        if request.provider_id is not None:
            requested_descriptor = self._descriptor_for_provider_id(request.provider_id)
            if requested_descriptor is None:
                return CapabilityRouteDecision(
                    state=CapabilityRouteState.INVALID_PROVIDER,
                    reason="requested provider is not active.",
                    capability_name=request.capability_name,
                    requested_provider_id=request.provider_id,
                    provider_count=provider_count,
                    selected_provider=None,
                    providers=providers,
                )
            if requested_descriptor.capability_name != request.capability_name:
                return CapabilityRouteDecision(
                    state=CapabilityRouteState.CAPABILITY_MISMATCH,
                    reason="requested provider does not provide requested capability.",
                    capability_name=request.capability_name,
                    requested_provider_id=request.provider_id,
                    provider_count=provider_count,
                    selected_provider=None,
                    providers=providers,
                )
            selected_provider = route_provider(requested_descriptor)
            return CapabilityRouteDecision(
                state=CapabilityRouteState.SELECTED,
                reason="explicit provider matched capability.",
                capability_name=request.capability_name,
                requested_provider_id=request.provider_id,
                provider_count=provider_count,
                selected_provider=selected_provider,
                providers=providers,
            )

        if provider_count == 0:
            return CapabilityRouteDecision(
                state=CapabilityRouteState.NONE,
                reason="capability has no active providers.",
                capability_name=request.capability_name,
                requested_provider_id=None,
                provider_count=0,
                selected_provider=None,
                providers=providers,
            )
        if provider_count == 1:
            return CapabilityRouteDecision(
                state=CapabilityRouteState.SELECTED,
                reason="exactly one provider matched capability.",
                capability_name=request.capability_name,
                requested_provider_id=None,
                provider_count=1,
                selected_provider=providers[0],
                providers=providers,
            )
        return CapabilityRouteDecision(
            state=CapabilityRouteState.AMBIGUOUS,
            reason="capability has multiple active providers.",
            capability_name=request.capability_name,
            requested_provider_id=None,
            provider_count=provider_count,
            selected_provider=None,
            providers=providers,
        )

    def _descriptor_for_provider_id(
        self,
        provider_id: str,
    ) -> ActiveCapabilityProviderDescriptor | None:
        for descriptor in self._registry.descriptors():
            if descriptor.provider_id == provider_id:
                return descriptor
        return None


def route_provider(
    descriptor: ActiveCapabilityProviderDescriptor,
) -> CapabilityRouteProvider:
    return CapabilityRouteProvider(
        provider_id=descriptor.provider_id,
        provider_plugin_id=descriptor.provider_plugin_id,
        capability_name=descriptor.capability_name,
        risk_class=descriptor.risk_class.value,
    )

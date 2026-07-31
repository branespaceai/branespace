from __future__ import annotations

from collections.abc import Iterable

from branespace.kernel.domain.capabilities.capability_binding import (
    CapabilityBindingPlan,
    CapabilityBindingPlanState,
    CapabilityRoleBinding,
    CapabilityRoleBindingProvider,
    CapabilityRoleBindingRequirement,
    CapabilityRoleBindingState,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
)


class CapabilityBindingPolicy:
    """Plan explicit singleton-role selections for inspection only.

    A ready plan neither grants permission nor authorizes provider execution.
    Operation commands must perform their own exact binding, policy, and
    authority checks at execution time.
    """

    def __init__(self, registry: ActiveCapabilityRegistry) -> None:
        self._registry = registry

    def plan(
        self,
        requirements: Iterable[CapabilityRoleBindingRequirement],
    ) -> CapabilityBindingPlan:
        bindings = tuple(self._bind_requirement(requirement) for requirement in requirements)
        blocked = any(
            binding.state
            not in (
                CapabilityRoleBindingState.SELECTED,
                CapabilityRoleBindingState.OMITTED,
            )
            for binding in bindings
        )
        if blocked:
            return CapabilityBindingPlan(
                state=CapabilityBindingPlanState.BLOCKED,
                reason="one or more capability roles could not be bound.",
                bindings=bindings,
            )
        return CapabilityBindingPlan(
            state=CapabilityBindingPlanState.READY,
            reason="all required capability roles are bound.",
            bindings=bindings,
        )

    def _bind_requirement(
        self,
        requirement: CapabilityRoleBindingRequirement,
    ) -> CapabilityRoleBinding:
        providers = tuple(
            binding_provider(descriptor)
            for descriptor in self._registry.descriptors_for(requirement.capability_name)
        )
        provider_count = len(providers)

        if requirement.provider_id is not None:
            requested_descriptor = self._descriptor_for_provider_id(requirement.provider_id)
            if requested_descriptor is None:
                return CapabilityRoleBinding(
                    state=CapabilityRoleBindingState.INVALID_PROVIDER,
                    reason="requested provider is not active.",
                    capability_name=requirement.capability_name,
                    required=requirement.required,
                    requested_provider_id=requirement.provider_id,
                    provider_count=provider_count,
                    selected_provider=None,
                    providers=providers,
                )
            if requested_descriptor.capability_name != requirement.capability_name:
                return CapabilityRoleBinding(
                    state=CapabilityRoleBindingState.CAPABILITY_MISMATCH,
                    reason="requested provider does not provide requested capability.",
                    capability_name=requirement.capability_name,
                    required=requirement.required,
                    requested_provider_id=requirement.provider_id,
                    provider_count=provider_count,
                    selected_provider=None,
                    providers=providers,
                )
            selected_provider = binding_provider(requested_descriptor)
            return CapabilityRoleBinding(
                state=CapabilityRoleBindingState.SELECTED,
                reason="explicit provider matched capability.",
                capability_name=requirement.capability_name,
                required=requirement.required,
                requested_provider_id=requirement.provider_id,
                provider_count=provider_count,
                selected_provider=selected_provider,
                providers=providers,
            )

        if not requirement.required:
            return CapabilityRoleBinding(
                state=CapabilityRoleBindingState.OMITTED,
                reason="optional capability role was not explicitly bound.",
                capability_name=requirement.capability_name,
                required=False,
                requested_provider_id=None,
                provider_count=provider_count,
                selected_provider=None,
                providers=providers,
            )
        if provider_count == 0:
            return CapabilityRoleBinding(
                state=CapabilityRoleBindingState.MISSING_REQUIRED,
                reason="required capability role has no active providers.",
                capability_name=requirement.capability_name,
                required=True,
                requested_provider_id=None,
                provider_count=0,
                selected_provider=None,
                providers=providers,
            )
        if provider_count == 1:
            return CapabilityRoleBinding(
                state=CapabilityRoleBindingState.UNBOUND_REQUIRED,
                reason="required capability role has available providers but no binding.",
                capability_name=requirement.capability_name,
                required=True,
                requested_provider_id=None,
                provider_count=provider_count,
                selected_provider=None,
                providers=providers,
            )
        return CapabilityRoleBinding(
            state=CapabilityRoleBindingState.AMBIGUOUS,
            reason="required capability role has multiple providers.",
            capability_name=requirement.capability_name,
            required=True,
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


def binding_provider(
    descriptor: ActiveCapabilityProviderDescriptor,
) -> CapabilityRoleBindingProvider:
    return CapabilityRoleBindingProvider(
        provider_id=descriptor.provider_id,
        provider_plugin_id=descriptor.provider_plugin_id,
        capability_name=descriptor.capability_name,
        risk_class=descriptor.risk_class.value,
    )

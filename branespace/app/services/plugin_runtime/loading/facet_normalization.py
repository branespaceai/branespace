"""Callback-free normalization of staged process-local runtime facets."""

from __future__ import annotations

from collections.abc import Iterable

from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    COMPUTER_EXECUTE_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)

from ..facets.computer_facets import (
    ComputerResourceResolverReference,
    rematerialize_computer_resource_resolver_reference,
)
from ..mounted.lifecycle import AppLifecycleHookHandlerReference
from .dtos import (
    AppLifecycleHookDescriptor,
    MemoryActiveGenerationPinResolverReference,
    ProviderHandlerReference,
)
from .registration import (
    _MEMORY_ACTIVE_GENERATION_PIN_CAPABILITIES,
    RuntimeRegistrationContext,
)


def typed_computer_resource_resolvers_from_context(
    context: RuntimeRegistrationContext,
    *,
    providers: Iterable[ActiveCapabilityProviderDescriptor],
) -> tuple[tuple[ComputerResourceResolverReference, ...], str | None]:
    try:
        staged_resolvers = context.computer_resource_resolvers
    except Exception:
        return (), "computer resource resolver declarations could not be read"

    computer_providers_by_id: dict[str, list[ActiveCapabilityProviderDescriptor]] = {}
    for provider in providers:
        if (
            provider.provider_plugin_id == context.plugin_id
            and provider.capability_name == COMPUTER_EXECUTE_CAPABILITY_NAME
        ):
            computer_providers_by_id.setdefault(provider.provider_id, []).append(provider)

    resolvers: list[ComputerResourceResolverReference] = []
    seen_provider_ids: set[str] = set()
    for index, staged_resolver in enumerate(staged_resolvers):
        if type(staged_resolver) is not ComputerResourceResolverReference:
            return (
                (),
                "malformed computer resource resolver at index "
                f"{index}: expected ComputerResourceResolverReference, "
                f"got {type(staged_resolver).__name__}",
            )
        try:
            resolver = rematerialize_computer_resource_resolver_reference(staged_resolver)
        except (AttributeError, TypeError, ValueError) as exc:
            return (), f"invalid computer resource resolver at index {index}: {exc}"
        if (
            resolver.provider_id != object.__getattribute__(staged_resolver, "provider_id")
            or resolver.provider_plugin_id
            != object.__getattribute__(staged_resolver, "provider_plugin_id")
            or resolver.capability_name
            != object.__getattribute__(staged_resolver, "capability_name")
            or resolver.resolver is not object.__getattribute__(staged_resolver, "resolver")
        ):
            return (), f"invalid computer resource resolver at index {index}."
        if resolver.provider_plugin_id != context.plugin_id:
            return (), "computer resource resolver plugin id does not match loaded plugin"
        matching_providers = computer_providers_by_id.get(resolver.provider_id, ())
        if len(matching_providers) != 1:
            return (), (
                "computer resource resolver has no unique matching computer.execute provider: "
                f"{resolver.provider_id}."
            )
        provider = matching_providers[0]
        if resolver.capability_name != provider.capability_name:
            return (), (
                "computer resource resolver capability does not match provider: "
                f"{resolver.provider_id}."
            )
        if provider.risk_class is not COMPUTER_EXECUTE_REQUIRED_RISK_CLASS:
            return (), (
                "computer.execute provider must be registered at critical risk: "
                f"{resolver.provider_id}."
            )
        if resolver.provider_id in seen_provider_ids:
            return (), (f"computer resource resolver is already declared: {resolver.provider_id}.")
        seen_provider_ids.add(resolver.provider_id)
        resolvers.append(resolver)

    missing_provider_ids = sorted(set(computer_providers_by_id) - seen_provider_ids)
    if missing_provider_ids:
        return (), (
            "computer.execute provider lacks a computer resource resolver: "
            f"{missing_provider_ids[0]}."
        )
    return tuple(resolvers), None


def typed_memory_active_generation_pin_resolvers_from_context(
    context: RuntimeRegistrationContext,
    *,
    providers: Iterable[ActiveCapabilityProviderDescriptor],
    handlers: Iterable[ProviderHandlerReference],
) -> tuple[tuple[MemoryActiveGenerationPinResolverReference, ...], str | None]:
    try:
        staged_resolvers = context.memory_active_generation_pin_resolvers
    except Exception:
        return (), "Memory active-generation pin resolver declarations could not be read"

    providers_by_id: dict[str, list[ActiveCapabilityProviderDescriptor]] = {}
    for provider in providers:
        if (
            provider.provider_plugin_id == context.plugin_id
            and provider.capability_name in _MEMORY_ACTIVE_GENERATION_PIN_CAPABILITIES
        ):
            providers_by_id.setdefault(provider.provider_id, []).append(provider)
    handlers_by_id: dict[str, list[ProviderHandlerReference]] = {}
    for handler in handlers:
        if (
            handler.provider_plugin_id == context.plugin_id
            and handler.capability_name in _MEMORY_ACTIVE_GENERATION_PIN_CAPABILITIES
        ):
            handlers_by_id.setdefault(handler.provider_id, []).append(handler)

    resolvers: list[MemoryActiveGenerationPinResolverReference] = []
    seen_provider_ids: set[str] = set()
    for index, staged_resolver in enumerate(staged_resolvers):
        if type(staged_resolver) is not MemoryActiveGenerationPinResolverReference:
            return (
                (),
                (
                    "malformed Memory active-generation pin resolver at index "
                    f"{index}: expected MemoryActiveGenerationPinResolverReference, "
                    f"got {type(staged_resolver).__name__}"
                ),
            )
        try:
            resolver = MemoryActiveGenerationPinResolverReference(
                provider_id=object.__getattribute__(staged_resolver, "provider_id"),
                provider_plugin_id=object.__getattribute__(
                    staged_resolver,
                    "provider_plugin_id",
                ),
                capability_name=object.__getattribute__(
                    staged_resolver,
                    "capability_name",
                ),
                resolver=object.__getattribute__(staged_resolver, "resolver"),
            )
        except (AttributeError, TypeError, ValueError) as exc:
            return (
                (),
                f"invalid Memory active-generation pin resolver at index {index}: {exc}",
            )
        if (
            resolver.provider_id != object.__getattribute__(staged_resolver, "provider_id")
            or resolver.provider_plugin_id
            != object.__getattribute__(staged_resolver, "provider_plugin_id")
            or resolver.capability_name
            != object.__getattribute__(staged_resolver, "capability_name")
            or resolver.resolver is not object.__getattribute__(staged_resolver, "resolver")
        ):
            return (), f"invalid Memory active-generation pin resolver at index {index}."
        if resolver.provider_plugin_id != context.plugin_id:
            return (
                (),
                "Memory active-generation pin resolver plugin id does not match loaded plugin",
            )
        matching_providers = providers_by_id.get(resolver.provider_id, ())
        if len(matching_providers) != 1:
            return (
                (),
                (
                    "Memory active-generation pin resolver has no unique matching Memory "
                    f"provider: {resolver.provider_id}."
                ),
            )
        provider = matching_providers[0]
        if resolver.capability_name != provider.capability_name:
            return (
                (),
                (
                    "Memory active-generation pin resolver capability does not match provider: "
                    f"{resolver.provider_id}."
                ),
            )
        if provider.risk_class is not RiskClass.HIGH:
            return (
                (),
                (
                    "Memory active-generation pin provider must be registered at high risk: "
                    f"{resolver.provider_id}."
                ),
            )
        matching_handlers = handlers_by_id.get(resolver.provider_id, ())
        if len(matching_handlers) != 1:
            return (
                (),
                (
                    "Memory active-generation pin provider has no unique matching handler: "
                    f"{resolver.provider_id}."
                ),
            )
        if not matching_handlers[0].accepts_context:
            return (
                (),
                (
                    "Memory active-generation pin provider handler must accept context: "
                    f"{resolver.provider_id}."
                ),
            )
        if resolver.provider_id in seen_provider_ids:
            return (
                (),
                (
                    "Memory active-generation pin resolver is already declared: "
                    f"{resolver.provider_id}."
                ),
            )
        seen_provider_ids.add(resolver.provider_id)
        resolvers.append(resolver)
    return tuple(resolvers), None


def typed_app_lifecycle_contributions_from_context(
    context: RuntimeRegistrationContext,
    *,
    plugin_id: str,
) -> tuple[
    tuple[AppLifecycleHookDescriptor, ...],
    tuple[AppLifecycleHookHandlerReference, ...],
    str | None,
]:
    try:
        staged_descriptors = context.app_lifecycle_hook_descriptors
        staged_handlers = context.app_lifecycle_hook_handlers
    except Exception:
        return (), (), "app lifecycle declarations could not be read"

    descriptors: list[AppLifecycleHookDescriptor] = []
    descriptors_by_id: dict[str, AppLifecycleHookDescriptor] = {}
    for index, descriptor in enumerate(staged_descriptors):
        if type(descriptor) is not AppLifecycleHookDescriptor:
            return (), (), f"malformed app lifecycle descriptor at index {index}"
        try:
            exact = AppLifecycleHookDescriptor(
                hook_id=object.__getattribute__(descriptor, "hook_id"),
                hook_plugin_id=object.__getattribute__(descriptor, "hook_plugin_id"),
                signal_name=object.__getattribute__(descriptor, "signal_name"),
            )
        except (AttributeError, TypeError, ValueError) as exc:
            return (), (), f"invalid app lifecycle descriptor at index {index}: {exc}"
        if exact.hook_plugin_id != plugin_id:
            return (), (), "app lifecycle descriptor plugin id does not match loaded plugin"
        if exact.hook_id in descriptors_by_id:
            return (), (), f"app lifecycle hook id is already registered: {exact.hook_id}."
        descriptors_by_id[exact.hook_id] = exact
        descriptors.append(exact)

    handlers: list[AppLifecycleHookHandlerReference] = []
    handled_hook_ids: set[str] = set()
    for index, handler in enumerate(staged_handlers):
        if type(handler) is not AppLifecycleHookHandlerReference:
            return (), (), f"malformed app lifecycle handler at index {index}"
        try:
            exact = AppLifecycleHookHandlerReference(
                hook_id=object.__getattribute__(handler, "hook_id"),
                hook_plugin_id=object.__getattribute__(handler, "hook_plugin_id"),
                signal_name=object.__getattribute__(handler, "signal_name"),
                handler=object.__getattribute__(handler, "handler"),
            )
        except (AttributeError, TypeError, ValueError) as exc:
            return (), (), f"invalid app lifecycle handler at index {index}: {exc}"
        descriptor = descriptors_by_id.get(exact.hook_id)
        if descriptor is None:
            return (), (), f"app lifecycle handler has no descriptor: {exact.hook_id}."
        if (
            exact.hook_plugin_id != descriptor.hook_plugin_id
            or exact.signal_name != descriptor.signal_name
        ):
            return (), (), f"app lifecycle handler does not match descriptor: {exact.hook_id}."
        if exact.hook_id in handled_hook_ids:
            return (), (), f"app lifecycle handler is already registered: {exact.hook_id}."
        handled_hook_ids.add(exact.hook_id)
        handlers.append(exact)
    return tuple(descriptors), tuple(handlers), None

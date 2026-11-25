from __future__ import annotations

import inspect
from collections.abc import Iterable
from types import CodeType, FunctionType
from typing import Any, Protocol

from branespace.app.runtime.computer.recipe import (
    validate_computer_execution_handler,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
)
from branespace.kernel.domain.construction_flows.primitives import (
    CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
    CONSTRUCTION_TRANSFORM_REQUIRED_RISK_CLASS,
)
from branespace.kernel.services.capabilities.provider_contracts import (
    ProviderContractClaim,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    CapabilityRegistrationError,
)

from .dtos import (
    ProviderContractSidecarResult,
    ProviderHandler,
    ProviderHandlerReference,
)

_FORBIDDEN_FUNCTION_FLAGS = inspect.CO_ASYNC_GENERATOR | inspect.CO_COROUTINE | inspect.CO_GENERATOR
_VARIABLE_ARGUMENT_FLAGS = inspect.CO_VARARGS | inspect.CO_VARKEYWORDS
_MISSING = object()


class ProviderRegistrationView(Protocol):
    @property
    def provider_descriptors(self) -> tuple[ActiveCapabilityProviderDescriptor, ...]: ...

    @property
    def provider_handlers(self) -> tuple[ProviderHandlerReference, ...]: ...

    @property
    def provider_contract_claims(self) -> tuple[ProviderContractClaim, ...]: ...


def build_construction_operator_registration(
    *,
    plugin_id: str,
    provider_id: str,
    steward_plugin_id: str,
    contract_id: str,
    contract_digest: str,
    handler: ProviderHandler,
    provider_descriptors: Iterable[ActiveCapabilityProviderDescriptor],
    provider_handlers: Iterable[ProviderHandlerReference],
    provider_contract_claims: Iterable[ProviderContractClaim],
) -> tuple[
    ActiveCapabilityProviderDescriptor,
    ProviderHandlerReference,
    ProviderContractClaim,
]:
    descriptor = ActiveCapabilityProviderDescriptor(
        provider_id=provider_id,
        provider_plugin_id=plugin_id,
        capability_name=CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
        risk_class=CONSTRUCTION_TRANSFORM_REQUIRED_RISK_CLASS,
    )
    try:
        validate_construction_operator_handler(handler)
        handler_reference = ProviderHandlerReference(
            provider_id=descriptor.provider_id,
            provider_plugin_id=descriptor.provider_plugin_id,
            capability_name=descriptor.capability_name,
            handler=handler,
        )
    except (TypeError, ValueError) as exc:
        raise CapabilityRegistrationError(str(exc)) from exc
    claim = ProviderContractClaim(
        provider_id=descriptor.provider_id,
        steward_plugin_id=steward_plugin_id,
        contract_id=contract_id,
        contract_digest=contract_digest,
    )

    if any(existing.provider_id == descriptor.provider_id for existing in provider_descriptors):
        raise CapabilityRegistrationError("construction operator provider is already registered.")
    if any(existing.provider_id == descriptor.provider_id for existing in provider_handlers) or any(
        existing.provider_id == descriptor.provider_id for existing in provider_contract_claims
    ):
        raise CapabilityRegistrationError(
            "construction operator provider registration state is not empty."
        )
    return descriptor, handler_reference, claim


def validate_construction_operator_handler(handler: Any) -> None:
    """Require the raw plugin callback admitted by ADR-141."""

    _validate_construction_operator_handler(handler, allow_retained_wrapper=False)


def validate_published_construction_operator_handler(handler: Any) -> None:
    """Validate a callback after the host may have retained its import scope."""

    _validate_construction_operator_handler(handler, allow_retained_wrapper=True)


def staged_construction_operator_validation_error(
    *,
    plugin_id: str,
    providers: Iterable[ActiveCapabilityProviderDescriptor],
    handlers: Iterable[ProviderHandlerReference],
    claims: Iterable[ProviderContractClaim],
) -> str | None:
    construction_providers = tuple(
        provider
        for provider in providers
        if provider.capability_name == CONSTRUCTION_TRANSFORM_CAPABILITY_NAME
    )
    if not construction_providers:
        return None

    handler_snapshot = tuple(handlers)
    claim_snapshot = tuple(claims)
    for provider in construction_providers:
        if provider.provider_plugin_id != plugin_id:
            return "construction operator plugin id does not match loaded plugin"
        if provider.risk_class is not CONSTRUCTION_TRANSFORM_REQUIRED_RISK_CLASS:
            return "construction.transform provider must be registered at high risk"

        matching_handlers = tuple(
            handler
            for handler in handler_snapshot
            if handler.provider_id == provider.provider_id
            and handler.provider_plugin_id == plugin_id
            and handler.capability_name == CONSTRUCTION_TRANSFORM_CAPABILITY_NAME
        )
        if len(matching_handlers) != 1:
            return "construction operator must register exactly one handler"
        if matching_handlers[0].accepts_context:
            return "construction operator handler must be contextless"
        try:
            validate_construction_operator_handler(matching_handlers[0].handler)
        except TypeError:
            return "construction operator handler does not have the required exact shape"

        matching_claims = tuple(
            claim for claim in claim_snapshot if claim.provider_id == provider.provider_id
        )
        if len(matching_claims) != 1:
            return "construction operator must declare exactly one provider contract claim"
    return None


def construction_operator_publication_validation_error(
    *,
    plugin_id: str,
    providers: Iterable[ActiveCapabilityProviderDescriptor],
    handlers: Iterable[ProviderHandlerReference],
    sidecars: Iterable[ProviderContractSidecarResult],
) -> str | None:
    construction_providers = tuple(
        provider
        for provider in providers
        if provider.capability_name == CONSTRUCTION_TRANSFORM_CAPABILITY_NAME
    )
    if not construction_providers:
        return None

    handler_snapshot = tuple(handlers)
    sidecar_snapshot = tuple(sidecars)
    for provider in construction_providers:
        if provider.provider_plugin_id != plugin_id:
            return "construction operator plugin id does not match loaded plugin"
        if provider.risk_class is not CONSTRUCTION_TRANSFORM_REQUIRED_RISK_CLASS:
            return "construction.transform provider must be registered at high risk"

        matching_handlers = tuple(
            handler
            for handler in handler_snapshot
            if handler.provider_id == provider.provider_id
            and handler.provider_plugin_id == plugin_id
            and handler.capability_name == CONSTRUCTION_TRANSFORM_CAPABILITY_NAME
        )
        if len(matching_handlers) != 1:
            return "construction operator must publish exactly one handler"
        if matching_handlers[0].accepts_context:
            return "construction operator handler must be contextless"
        try:
            validate_published_construction_operator_handler(matching_handlers[0].handler)
        except TypeError:
            return "construction operator handler does not have the required exact shape"

        provider_sidecars = tuple(
            sidecar for sidecar in sidecar_snapshot if sidecar.provider_id == provider.provider_id
        )
        if len(provider_sidecars) != 1:
            return "construction operator must publish exactly one matching contract sidecar"
        sidecar = provider_sidecars[0]
        if (
            sidecar.provider_plugin_id != plugin_id
            or sidecar.capability_name != CONSTRUCTION_TRANSFORM_CAPABILITY_NAME
        ):
            return "construction operator contract sidecar does not match its provider"

    construction_provider_ids = {provider.provider_id for provider in construction_providers}
    if any(
        sidecar.capability_name == CONSTRUCTION_TRANSFORM_CAPABILITY_NAME
        and sidecar.provider_id not in construction_provider_ids
        for sidecar in sidecar_snapshot
    ):
        return "construction operator sidecar has no matching provider"
    return None


def _validate_construction_operator_handler(
    handler: Any,
    *,
    allow_retained_wrapper: bool,
) -> None:
    if type(handler) is not FunctionType:
        raise TypeError("construction operator handler must be an exact Python function.")
    _validate_sync_function(handler, require_exact_call_shape=False)

    wrapped = inspect.getattr_static(handler, "__wrapped__", _MISSING)
    if wrapped is _MISSING:
        _validate_sync_function(handler, require_exact_call_shape=True)
        return
    if not allow_retained_wrapper or type(wrapped) is not FunctionType:
        raise TypeError("construction operator handler must have one exact calling convention.")
    if inspect.getattr_static(wrapped, "__wrapped__", _MISSING) is not _MISSING:
        raise TypeError("construction operator handler wrapper chain is not supported.")
    _validate_sync_function(wrapped, require_exact_call_shape=True)


def _validate_sync_function(
    function: FunctionType,
    *,
    require_exact_call_shape: bool,
) -> None:
    if inspect.getattr_static(function, "__signature__", _MISSING) is not _MISSING:
        raise TypeError("construction operator handler signature must not be synthesized.")
    code = function.__code__
    if type(code) is not CodeType or code.co_flags & _FORBIDDEN_FUNCTION_FLAGS:
        raise TypeError("construction operator handler must be synchronous.")
    if not require_exact_call_shape:
        return
    if (
        function.__defaults__ is not None
        or function.__kwdefaults__ is not None
        or code.co_argcount != 1
        or code.co_kwonlyargcount != 0
        or code.co_flags & _VARIABLE_ARGUMENT_FLAGS
    ):
        raise TypeError(
            "construction operator handler must accept exactly one positional argument."
        )


def rematerialize_provider_handler_reference(
    handler: ProviderHandlerReference,
    *,
    provider: ActiveCapabilityProviderDescriptor | None = None,
) -> ProviderHandlerReference:
    identity = handler if provider is None else provider
    return ProviderHandlerReference(
        provider_id=object.__getattribute__(identity, "provider_id"),
        provider_plugin_id=object.__getattribute__(identity, "provider_plugin_id"),
        capability_name=object.__getattribute__(identity, "capability_name"),
        handler=object.__getattribute__(handler, "handler"),
        model_request_preparer=object.__getattribute__(handler, "model_request_preparer"),
        static_model_context=object.__getattribute__(handler, "static_model_context"),
    )


def typed_provider_descriptors_from_context(
    context: ProviderRegistrationView,
) -> tuple[tuple[ActiveCapabilityProviderDescriptor, ...], str | None]:
    try:
        staged_providers = context.provider_descriptors
    except Exception:
        return (), "provider descriptor declarations could not be read"
    providers: list[ActiveCapabilityProviderDescriptor] = []
    for index, provider in enumerate(staged_providers):
        if type(provider) is not ActiveCapabilityProviderDescriptor:
            return (), malformed_provider_descriptor_detail(index, provider)
        try:
            providers.append(
                ActiveCapabilityProviderDescriptor(
                    provider_id=object.__getattribute__(provider, "provider_id"),
                    provider_plugin_id=object.__getattribute__(provider, "provider_plugin_id"),
                    capability_name=object.__getattribute__(provider, "capability_name"),
                    risk_class=object.__getattribute__(provider, "risk_class"),
                )
            )
        except (AttributeError, TypeError, ValueError) as exc:
            return (), f"invalid provider descriptor at index {index}: {exc}"
    return tuple(providers), None


def typed_provider_handlers_from_context(
    context: ProviderRegistrationView,
) -> tuple[tuple[ProviderHandlerReference, ...], str | None]:
    try:
        staged_handlers = context.provider_handlers
    except Exception:
        return (), "provider handler declarations could not be read"
    handlers: list[ProviderHandlerReference] = []
    for index, handler in enumerate(staged_handlers):
        if type(handler) is not ProviderHandlerReference:
            return (), malformed_provider_handler_detail(index, handler)
        try:
            exact_handler = rematerialize_provider_handler_reference(handler)
            if exact_handler.capability_name == COMPUTER_EXECUTE_CAPABILITY_NAME:
                validate_computer_execution_handler(exact_handler.handler)
            handlers.append(exact_handler)
        except (AttributeError, TypeError, ValueError) as exc:
            return (), f"invalid provider handler at index {index}: {exc}"
    return tuple(handlers), None


def typed_provider_contract_claims_from_context(
    context: ProviderRegistrationView,
) -> tuple[tuple[ProviderContractClaim, ...], str | None]:
    try:
        staged_claims = context.provider_contract_claims
    except Exception:
        return (), "provider contract claim declarations could not be read"
    claims: list[ProviderContractClaim] = []
    for index, claim in enumerate(staged_claims):
        if type(claim) is not ProviderContractClaim:
            return (), malformed_provider_contract_claim_detail(index, claim)
        try:
            claims.append(
                ProviderContractClaim(
                    provider_id=object.__getattribute__(claim, "provider_id"),
                    steward_plugin_id=object.__getattribute__(claim, "steward_plugin_id"),
                    contract_id=object.__getattribute__(claim, "contract_id"),
                    contract_digest=object.__getattribute__(claim, "contract_digest"),
                )
            )
        except (AttributeError, TypeError, ValueError) as exc:
            return (), f"invalid provider contract claim at index {index}: {exc}"
    return tuple(claims), None


def malformed_provider_descriptor_detail(index: int, provider: Any) -> str:
    return (
        "malformed provider descriptor at index "
        f"{index}: expected ActiveCapabilityProviderDescriptor, "
        f"got {type(provider).__name__}"
    )


def malformed_provider_handler_detail(index: int, handler: Any) -> str:
    return (
        "malformed provider handler at index "
        f"{index}: expected ProviderHandlerReference, got {type(handler).__name__}"
    )


def malformed_provider_contract_claim_detail(index: int, claim: Any) -> str:
    return (
        "malformed provider contract claim at index "
        f"{index}: expected ProviderContractClaim, got {type(claim).__name__}"
    )

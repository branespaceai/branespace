from __future__ import annotations

import inspect
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, NoReturn, final

from branespace.kernel.domain.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
    COMPUTER_EXECUTE_REQUIRED_RISK_CLASS,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)
from branespace.kernel.services.plugins.activated_contracts import ActivatedPluginManifest

from .dtos import (
    ProviderContractSidecarResult,
    ProviderHandlerReference,
    require_non_empty,
    validate_sha256_digest,
)

ComputerResourceResolver = Callable[[], Any]

COMPUTER_EXECUTION_ACCEPTED_CONTRACT_IDENTITIES = frozenset(
    (
        (
            COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
            COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
        ),
        (
            COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
            COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
            COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST,
        ),
    )
)


class ComputerProviderRuntimeFacetValidationError(ValueError):
    """Raised when a computer provider cannot publish one exact runtime facet."""


@final
class ComputerResourceResolverReference:
    __slots__ = ("_capability_name", "_provider_id", "_provider_plugin_id", "_resolver")

    def __init__(
        self,
        *,
        provider_id: str,
        provider_plugin_id: str,
        capability_name: str,
        resolver: ComputerResourceResolver,
    ) -> None:
        normalized_provider_id = require_non_empty("provider_id", provider_id)
        normalized_plugin_id = require_non_empty("provider_plugin_id", provider_plugin_id)
        capability_name = require_non_empty("capability_name", capability_name)
        if capability_name != COMPUTER_EXECUTE_CAPABILITY_NAME:
            raise ValueError("computer resource resolver must provide computer.execute.")
        validate_computer_resource_resolver(resolver)
        object.__setattr__(self, "_provider_id", normalized_provider_id)
        object.__setattr__(self, "_provider_plugin_id", normalized_plugin_id)
        object.__setattr__(self, "_capability_name", capability_name)
        object.__setattr__(self, "_resolver", resolver)

    @property
    def provider_id(self) -> str:
        return self._provider_id

    @property
    def provider_plugin_id(self) -> str:
        return self._provider_plugin_id

    @property
    def capability_name(self) -> str:
        return self._capability_name

    @property
    def resolver(self) -> ComputerResourceResolver:
        return self._resolver

    def resolve(self) -> Any:
        return self.resolver()

    def __repr__(self) -> str:
        return "<Computer resource resolver reference>"

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError("computer resource resolver references are immutable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("computer resource resolver references are process-local.")

    def __copy__(self) -> NoReturn:
        raise TypeError("computer resource resolver references are process-local.")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError("computer resource resolver references are process-local.")


@dataclass(frozen=True, slots=True, repr=False)
class ComputerExecutionHandlerRegistration:
    """Identity evidence only; the parent process retains no computer handler here."""

    provider_id: str
    provider_plugin_id: str
    capability_name: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "provider_id",
            require_non_empty("provider_id", self.provider_id),
        )
        object.__setattr__(
            self,
            "provider_plugin_id",
            require_non_empty("provider_plugin_id", self.provider_plugin_id),
        )
        capability_name = require_non_empty("capability_name", self.capability_name)
        if capability_name != COMPUTER_EXECUTE_CAPABILITY_NAME:
            raise ValueError("computer execution handler must provide computer.execute.")
        object.__setattr__(self, "capability_name", capability_name)

    def __repr__(self) -> str:
        return "<Computer execution handler registration>"

    @property
    def accepts_context(self) -> bool:
        return True


@final
class ComputerProviderRuntimeFacet:
    __slots__ = (
        "_activated_manifest_digest",
        "_contract_sidecar",
        "_handler_registration",
        "_provider",
        "_resource_resolver",
        "_runtime_artifact_revision",
    )

    def __init__(
        self,
        *,
        provider: ActiveCapabilityProviderDescriptor,
        activated_manifest_digest: str,
        runtime_artifact_revision: str,
        contract_sidecar: ProviderContractSidecarResult,
        resource_resolver: ComputerResourceResolverReference,
        handler_registration: ComputerExecutionHandlerRegistration | None = None,
    ) -> None:
        if type(provider) is not ActiveCapabilityProviderDescriptor:
            raise TypeError("computer runtime facet provider declaration is malformed.")
        exact_provider = ActiveCapabilityProviderDescriptor(
            provider_id=object.__getattribute__(provider, "provider_id"),
            provider_plugin_id=object.__getattribute__(provider, "provider_plugin_id"),
            capability_name=object.__getattribute__(provider, "capability_name"),
            risk_class=object.__getattribute__(provider, "risk_class"),
        )
        if exact_provider != provider:
            raise ValueError("computer runtime facet provider declaration is invalid.")
        if exact_provider.capability_name != COMPUTER_EXECUTE_CAPABILITY_NAME:
            raise ValueError("computer runtime facet provider must provide computer.execute.")
        if exact_provider.risk_class is not COMPUTER_EXECUTE_REQUIRED_RISK_CLASS:
            raise ValueError("computer.execute provider must be registered at critical risk.")

        if type(resource_resolver) is not ComputerResourceResolverReference:
            raise TypeError("computer runtime facet resolver declaration is malformed.")
        resolver = rematerialize_computer_resource_resolver_reference(resource_resolver)
        if resolver_identity(resolver) != provider_identity(exact_provider):
            raise ValueError("computer resource resolver does not match its exact provider.")

        handler = handler_registration
        if handler is not None:
            if type(handler) is not ComputerExecutionHandlerRegistration:
                raise TypeError("computer execution handler evidence is malformed.")
            exact_handler = ComputerExecutionHandlerRegistration(
                provider_id=object.__getattribute__(handler, "provider_id"),
                provider_plugin_id=object.__getattribute__(handler, "provider_plugin_id"),
                capability_name=object.__getattribute__(handler, "capability_name"),
            )
            if exact_handler != handler or handler_identity(exact_handler) != provider_identity(
                exact_provider
            ):
                raise ValueError("computer execution handler does not match its exact provider.")

        if type(contract_sidecar) is not ProviderContractSidecarResult:
            raise TypeError("computer runtime facet contract sidecar is malformed.")
        sidecar = rematerialize_provider_contract_sidecar(contract_sidecar)
        if not is_accepted_computer_contract_sidecar(sidecar):
            raise ValueError("computer runtime facet contract sidecar is not accepted.")
        if (
            sidecar.provider_id,
            sidecar.provider_plugin_id,
            sidecar.capability_name,
        ) != provider_identity(exact_provider):
            raise ValueError("computer runtime facet sidecar does not match its exact provider.")

        manifest_digest = validate_sha256_digest(
            "activated_manifest_digest",
            activated_manifest_digest,
        )
        artifact_revision = validate_sha256_digest(
            "runtime_artifact_revision",
            runtime_artifact_revision,
        )
        if (
            sidecar.activated_manifest_digest != manifest_digest
            or sidecar.runtime_artifact_revision != artifact_revision
        ):
            raise ValueError(
                "computer runtime facet sidecar does not match its activated runtime artifact."
            )

        object.__setattr__(self, "_provider", exact_provider)
        object.__setattr__(self, "_resource_resolver", resolver)
        object.__setattr__(self, "_contract_sidecar", sidecar)
        object.__setattr__(self, "_activated_manifest_digest", manifest_digest)
        object.__setattr__(self, "_runtime_artifact_revision", artifact_revision)
        object.__setattr__(self, "_handler_registration", handler)

    @property
    def provider(self) -> ActiveCapabilityProviderDescriptor:
        return self._provider

    @property
    def activated_manifest_digest(self) -> str:
        return self._activated_manifest_digest

    @property
    def runtime_artifact_revision(self) -> str:
        return self._runtime_artifact_revision

    @property
    def contract_sidecar(self) -> ProviderContractSidecarResult:
        return self._contract_sidecar

    @property
    def resource_resolver(self) -> ComputerResourceResolverReference:
        return self._resource_resolver

    @property
    def handler_registration(self) -> ComputerExecutionHandlerRegistration | None:
        return self._handler_registration

    @property
    def provider_id(self) -> str:
        return self.provider.provider_id

    @property
    def provider_plugin_id(self) -> str:
        return self.provider.provider_plugin_id

    @property
    def capability_name(self) -> str:
        return self.provider.capability_name

    @property
    def handler_registered(self) -> bool:
        return self.handler_registration is not None

    def __repr__(self) -> str:
        return "<Computer provider runtime facet>"

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError("computer provider runtime facets are immutable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("computer provider runtime facets are process-local.")

    def __copy__(self) -> NoReturn:
        raise TypeError("computer provider runtime facets are process-local.")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError("computer provider runtime facets are process-local.")


def _declared_call(resolver_or_handler: Any) -> Any:
    return inspect.getattr_static(type(resolver_or_handler), "__call__", None)


def _reject_async_or_generator(value: Any, *, subject: str) -> None:
    declared_call = _declared_call(value)
    if inspect.iscoroutinefunction(value) or inspect.iscoroutinefunction(declared_call):
        raise TypeError(f"{subject} must be synchronous.")
    if inspect.isgeneratorfunction(value) or inspect.isgeneratorfunction(declared_call):
        raise TypeError(f"{subject} must not be a generator.")
    if inspect.isasyncgenfunction(value) or inspect.isasyncgenfunction(declared_call):
        raise TypeError(f"{subject} must not be an async generator.")


def validate_computer_resource_resolver(resolver: ComputerResourceResolver) -> None:
    if not callable(resolver):
        raise TypeError("computer resource resolver must be callable.")
    _reject_async_or_generator(resolver, subject="computer resource resolver")
    try:
        signature = inspect.signature(resolver)
    except (TypeError, ValueError) as exc:
        raise TypeError("computer resource resolver signature must be inspectable.") from exc
    if signature.parameters:
        raise TypeError("computer resource resolver must accept exactly zero arguments.")


def validate_computer_execution_handler(handler: Callable[..., Any]) -> None:
    if not callable(handler):
        raise TypeError("computer execution handler must be callable.")
    _reject_async_or_generator(handler, subject="computer execution handler")
    try:
        signature = inspect.signature(handler)
    except (TypeError, ValueError) as exc:
        raise TypeError("computer execution handler signature must be inspectable.") from exc
    parameters = tuple(signature.parameters.values())
    if len(parameters) != 2 or any(
        parameter.kind
        not in {
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        }
        or parameter.default is not inspect.Parameter.empty
        for parameter in parameters
    ):
        raise TypeError("computer execution handler must accept exactly request and context.")


def provider_identity(
    provider: ActiveCapabilityProviderDescriptor,
) -> tuple[str, str, str]:
    return (
        provider.provider_id,
        provider.provider_plugin_id,
        provider.capability_name,
    )


def resolver_identity(
    resolver: ComputerResourceResolverReference,
) -> tuple[str, str, str]:
    return (
        resolver.provider_id,
        resolver.provider_plugin_id,
        resolver.capability_name,
    )


def handler_identity(
    handler: ComputerExecutionHandlerRegistration | ProviderHandlerReference,
) -> tuple[str, str, str]:
    return (
        handler.provider_id,
        handler.provider_plugin_id,
        handler.capability_name,
    )


def rematerialize_computer_resource_resolver_reference(
    reference: ComputerResourceResolverReference,
) -> ComputerResourceResolverReference:
    return ComputerResourceResolverReference(
        provider_id=object.__getattribute__(reference, "provider_id"),
        provider_plugin_id=object.__getattribute__(reference, "provider_plugin_id"),
        capability_name=object.__getattribute__(reference, "capability_name"),
        resolver=object.__getattribute__(reference, "resolver"),
    )


def rematerialize_provider_contract_sidecar(
    sidecar: ProviderContractSidecarResult,
) -> ProviderContractSidecarResult:
    return ProviderContractSidecarResult(
        provider_id=object.__getattribute__(sidecar, "provider_id"),
        provider_plugin_id=object.__getattribute__(sidecar, "provider_plugin_id"),
        capability_name=object.__getattribute__(sidecar, "capability_name"),
        activated_manifest_digest=object.__getattribute__(
            sidecar,
            "activated_manifest_digest",
        ),
        runtime_artifact_revision=object.__getattribute__(
            sidecar,
            "runtime_artifact_revision",
        ),
        steward_plugin_id=object.__getattribute__(sidecar, "steward_plugin_id"),
        contract_id=object.__getattribute__(sidecar, "contract_id"),
        contract_digest=object.__getattribute__(sidecar, "contract_digest"),
    )


def is_accepted_computer_contract_sidecar(sidecar: ProviderContractSidecarResult) -> bool:
    return (
        sidecar.steward_plugin_id,
        sidecar.contract_id,
        sidecar.contract_digest,
    ) in COMPUTER_EXECUTION_ACCEPTED_CONTRACT_IDENTITIES


def materialize_computer_provider_runtime_facets(
    activated: ActivatedPluginManifest,
    *,
    providers: Iterable[ActiveCapabilityProviderDescriptor],
    handlers: Iterable[ProviderHandlerReference],
    resolvers: Iterable[ComputerResourceResolverReference],
    sidecars: Iterable[ProviderContractSidecarResult],
) -> tuple[ComputerProviderRuntimeFacet, ...]:
    handler_items = tuple(
        handler
        for handler in handlers
        if handler.capability_name == COMPUTER_EXECUTE_CAPABILITY_NAME
    )
    computer_providers = tuple(
        provider
        for provider in providers
        if provider.provider_plugin_id == activated.plugin_id
        and provider.capability_name == COMPUTER_EXECUTE_CAPABILITY_NAME
    )
    resolver_items = tuple(resolvers)
    if not computer_providers and not resolver_items and not handler_items:
        return ()
    if not activated.manifest.runtime_artifacts:
        raise ComputerProviderRuntimeFacetValidationError(
            "computer.execute providers require a declared runtime artifact set"
        )
    artifact_revision = activated.runtime_artifact_revision
    if artifact_revision is None:
        raise ComputerProviderRuntimeFacetValidationError(
            "computer.execute providers require an activated runtime artifact revision"
        )

    resolvers_by_provider_id: dict[str, list[ComputerResourceResolverReference]] = {}
    for resolver in resolver_items:
        resolvers_by_provider_id.setdefault(resolver.provider_id, []).append(resolver)
    handlers_by_provider_id: dict[str, list[ProviderHandlerReference]] = {}
    for handler in handler_items:
        handlers_by_provider_id.setdefault(handler.provider_id, []).append(handler)
    sidecar_items = tuple(sidecars)

    facets: list[ComputerProviderRuntimeFacet] = []
    for provider in computer_providers:
        if provider.risk_class is not COMPUTER_EXECUTE_REQUIRED_RISK_CLASS:
            raise ComputerProviderRuntimeFacetValidationError(
                f"computer.execute provider must be registered at critical risk: "
                f"{provider.provider_id}."
            )
        matching_resolvers = resolvers_by_provider_id.get(provider.provider_id, ())
        if len(matching_resolvers) != 1:
            raise ComputerProviderRuntimeFacetValidationError(
                "computer.execute provider must have exactly one resource resolver: "
                f"{provider.provider_id}."
            )
        resolver = matching_resolvers[0]
        if resolver_identity(resolver) != provider_identity(provider):
            raise ComputerProviderRuntimeFacetValidationError(
                "computer resource resolver does not match its exact provider: "
                f"{provider.provider_id}."
            )

        matching_handlers = handlers_by_provider_id.get(provider.provider_id, ())
        if len(matching_handlers) > 1:
            raise ComputerProviderRuntimeFacetValidationError(
                f"computer.execute provider handler is already registered: {provider.provider_id}."
            )
        handler_registration = None
        if matching_handlers:
            handler = matching_handlers[0]
            if handler_identity(handler) != provider_identity(provider):
                raise ComputerProviderRuntimeFacetValidationError(
                    "computer execution handler does not match its exact provider: "
                    f"{provider.provider_id}."
                )
            try:
                validate_computer_execution_handler(handler.handler)
            except TypeError as exc:
                raise ComputerProviderRuntimeFacetValidationError(str(exc)) from exc
            handler_registration = ComputerExecutionHandlerRegistration(
                provider_id=handler.provider_id,
                provider_plugin_id=handler.provider_plugin_id,
                capability_name=handler.capability_name,
            )

        matching_sidecars = tuple(
            sidecar
            for sidecar in sidecar_items
            if sidecar.provider_id == provider.provider_id
            and sidecar.provider_plugin_id == activated.plugin_id
            and sidecar.capability_name == COMPUTER_EXECUTE_CAPABILITY_NAME
            and is_accepted_computer_contract_sidecar(sidecar)
        )
        if len(matching_sidecars) != 1:
            raise ComputerProviderRuntimeFacetValidationError(
                "computer.execute provider requires exactly one accepted computer contract "
                f"sidecar: {provider.provider_id}."
            )
        sidecar = matching_sidecars[0]
        if (
            sidecar.activated_manifest_digest != activated.manifest_digest
            or sidecar.runtime_artifact_revision != artifact_revision
        ):
            raise ComputerProviderRuntimeFacetValidationError(
                "computer.execute provider contract sidecar does not match the activated "
                f"runtime artifact: {provider.provider_id}."
            )
        facets.append(
            ComputerProviderRuntimeFacet(
                provider=provider,
                activated_manifest_digest=activated.manifest_digest,
                runtime_artifact_revision=artifact_revision,
                contract_sidecar=sidecar,
                resource_resolver=resolver,
                handler_registration=handler_registration,
            )
        )

    computer_provider_ids = {provider.provider_id for provider in computer_providers}
    unbound_resolver_ids = sorted(
        resolver.provider_id
        for resolver in resolver_items
        if resolver.provider_id not in computer_provider_ids
    )
    if unbound_resolver_ids:
        raise ComputerProviderRuntimeFacetValidationError(
            "computer resource resolver has no unique matching computer.execute provider: "
            f"{unbound_resolver_ids[0]}."
        )
    unbound_handler_ids = sorted(
        handler.provider_id
        for handler in handler_items
        if handler.provider_id not in computer_provider_ids
    )
    if unbound_handler_ids:
        raise ComputerProviderRuntimeFacetValidationError(
            "computer execution handler has no unique matching computer.execute provider: "
            f"{unbound_handler_ids[0]}."
        )
    return tuple(facets)

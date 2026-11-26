from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, NoReturn, final

from branespace.app.runtime.computer.recipe import (
    ComputerSupervisorLaunchRecipe,
    rematerialize_computer_supervisor_launch_recipe,
    validate_computer_execution_handler,
    validate_computer_resource_resolver,
)
from branespace.app.runtime.plugins.artifacts import (
    PluginRuntimeArtifactSnapshot,
)
from branespace.kernel.domain.computer.resources.artifact_acquisition import (
    COMPUTER_ARTIFACT_ACQUISITION_CAPABILITY_NAME,
    COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_DIGEST,
    COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_ID,
    COMPUTER_ARTIFACT_ACQUISITION_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
    COMPUTER_EXECUTE_REQUIRED_RISK_CLASS,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
)
from branespace.kernel.domain.extensions.runtime_artifacts import (
    validate_runtime_artifact_paths,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)

from ..loading.dtos import (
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
        "_supervisor_launch_recipe",
    )

    def __init__(
        self,
        *,
        provider: ActiveCapabilityProviderDescriptor,
        activated_manifest_digest: str,
        runtime_artifact_revision: str,
        contract_sidecar: ProviderContractSidecarResult,
        resource_resolver: ComputerResourceResolverReference,
        supervisor_launch_recipe: ComputerSupervisorLaunchRecipe | None = None,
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

        recipe = supervisor_launch_recipe
        handler = None
        if recipe is not None:
            if type(recipe) is not ComputerSupervisorLaunchRecipe:
                raise TypeError("computer supervisor launch recipe is malformed.")
            exact_recipe = rematerialize_computer_supervisor_launch_recipe(recipe)
            if (
                launch_recipe_identity(exact_recipe) != provider_identity(exact_provider)
                or exact_recipe.activated_manifest_digest != manifest_digest
                or exact_recipe.runtime_artifact_revision != artifact_revision
                or exact_recipe.contract_sidecar_identity
                != (
                    sidecar.steward_plugin_id,
                    sidecar.contract_id,
                    sidecar.contract_digest,
                )
            ):
                raise ValueError(
                    "computer supervisor launch recipe does not match its exact runtime facet."
                )
            recipe = exact_recipe
            handler = ComputerExecutionHandlerRegistration(
                provider_id=exact_provider.provider_id,
                provider_plugin_id=exact_provider.provider_plugin_id,
                capability_name=exact_provider.capability_name,
            )

        object.__setattr__(self, "_provider", exact_provider)
        object.__setattr__(self, "_resource_resolver", resolver)
        object.__setattr__(self, "_contract_sidecar", sidecar)
        object.__setattr__(self, "_activated_manifest_digest", manifest_digest)
        object.__setattr__(self, "_runtime_artifact_revision", artifact_revision)
        object.__setattr__(self, "_handler_registration", handler)
        object.__setattr__(self, "_supervisor_launch_recipe", recipe)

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
    def supervisor_launch_recipe(self) -> ComputerSupervisorLaunchRecipe | None:
        return self._supervisor_launch_recipe

    @property
    def artifact_acquisition_provider_id(self) -> str | None:
        recipe = self._supervisor_launch_recipe
        return None if recipe is None else recipe.artifact_acquisition_provider_id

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


def launch_recipe_identity(
    recipe: ComputerSupervisorLaunchRecipe,
) -> tuple[str, str, str]:
    return (
        recipe.provider_id,
        recipe.provider_plugin_id,
        recipe.capability_name,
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
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot | None = None,
    runtime_entrypoint: str | None = None,
    artifact_acquisitions: tuple[Any, ...] = (),
) -> tuple[ComputerProviderRuntimeFacet, ...]:
    providers = tuple(providers)
    handlers = tuple(handlers)
    sidecars = tuple(sidecars)
    acquisition_ids = _acquisition_bindings(
        activated, artifact_acquisitions, providers, handlers, sidecars
    )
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
        supervisor_launch_recipe = None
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
        if matching_handlers:
            artifact_paths = verified_computer_runtime_artifact_paths(
                activated,
                runtime_artifact_snapshot=runtime_artifact_snapshot,
            )
            try:
                exact_entrypoint = require_non_empty("runtime_entrypoint", runtime_entrypoint)
            except ValueError as exc:
                raise ComputerProviderRuntimeFacetValidationError(str(exc)) from exc
            if exact_entrypoint != activated.manifest.entrypoints.get("python"):
                raise ComputerProviderRuntimeFacetValidationError(
                    "computer supervisor launch recipe entrypoint does not match the activated "
                    f"runtime: {provider.provider_id}."
                )
            try:
                supervisor_launch_recipe = ComputerSupervisorLaunchRecipe(
                    provider_id=provider.provider_id,
                    provider_plugin_id=provider.provider_plugin_id,
                    capability_name=provider.capability_name,
                    activated_manifest_digest=activated.manifest_digest,
                    runtime_artifact_revision=artifact_revision,
                    runtime_artifact_paths=artifact_paths,
                    runtime_entrypoint=exact_entrypoint,
                    steward_plugin_id=sidecar.steward_plugin_id,
                    contract_id=sidecar.contract_id,
                    contract_digest=sidecar.contract_digest,
                    artifact_acquisition_provider_id=(
                        acquisition_ids[provider.provider_id].acquisition_provider_id
                        if provider.provider_id in acquisition_ids
                        else None
                    ),
                    confined_posix_folder_reads=(
                        provider.provider_id in acquisition_ids
                        and acquisition_ids[provider.provider_id].confined_posix_folder_reads
                    ),
                )
            except (TypeError, ValueError) as exc:
                raise ComputerProviderRuntimeFacetValidationError(str(exc)) from exc
        facets.append(
            ComputerProviderRuntimeFacet(
                provider=provider,
                activated_manifest_digest=activated.manifest_digest,
                runtime_artifact_revision=artifact_revision,
                contract_sidecar=sidecar,
                resource_resolver=resolver,
                supervisor_launch_recipe=supervisor_launch_recipe,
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


def _acquisition_bindings(activated, declarations, providers, handlers, sidecars):
    from .computer_registration import ComputerArtifactAcquisitionDeclaration

    acquisition_providers = {
        item.provider_id: item
        for item in providers
        if item.capability_name == COMPUTER_ARTIFACT_ACQUISITION_CAPABILITY_NAME
    }
    bindings = {}
    seen = set()
    for declaration in declarations:
        if type(declaration) is not ComputerArtifactAcquisitionDeclaration:
            raise ComputerProviderRuntimeFacetValidationError(
                "computer acquisition declaration is invalid."
            )
        parent, selected = declaration.provider_id, declaration.acquisition_provider_id
        provider = acquisition_providers.get(selected)
        matching = tuple(item for item in sidecars if item.provider_id == selected)
        callback = tuple(item for item in handlers if item.provider_id == selected)
        if (
            parent in bindings
            or selected in seen
            or provider is None
            or provider.provider_plugin_id != activated.plugin_id
            or provider.risk_class is not COMPUTER_EXECUTE_REQUIRED_RISK_CLASS
            or len(matching) != 1
            or len(callback) != 1
            or not any(
                item.provider_id == parent
                and item.capability_name == COMPUTER_EXECUTE_CAPABILITY_NAME
                for item in providers
            )
        ):
            raise ComputerProviderRuntimeFacetValidationError(
                "computer acquisition binding is invalid."
            )
        sidecar = matching[0]
        if handler_identity(callback[0]) != provider_identity(provider) or (
            sidecar.provider_id,
            sidecar.provider_plugin_id,
            sidecar.capability_name,
        ) != provider_identity(provider):
            raise ComputerProviderRuntimeFacetValidationError(
                "computer acquisition handler or sidecar identity is invalid."
            )
        if (
            sidecar.steward_plugin_id,
            sidecar.contract_id,
            sidecar.contract_digest,
            sidecar.activated_manifest_digest,
            sidecar.runtime_artifact_revision,
        ) != (
            COMPUTER_ARTIFACT_ACQUISITION_STEWARD_PLUGIN_ID,
            COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_ID,
            COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_DIGEST,
            activated.manifest_digest,
            activated.runtime_artifact_revision,
        ):
            raise ComputerProviderRuntimeFacetValidationError(
                "computer acquisition contract is invalid."
            )
        validate_computer_execution_handler(callback[0].handler)
        bindings[parent] = declaration
        seen.add(selected)
    if seen != set(acquisition_providers):
        raise ComputerProviderRuntimeFacetValidationError(
            "computer acquisition provider is unbound."
        )
    return bindings


def verified_computer_runtime_artifact_paths(
    activated: ActivatedPluginManifest,
    *,
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot | None,
) -> tuple[str, ...]:
    if type(runtime_artifact_snapshot) is not PluginRuntimeArtifactSnapshot:
        raise ComputerProviderRuntimeFacetValidationError(
            "computer execution handler requires an exact verified runtime artifact snapshot."
        )
    try:
        snapshot_plugin_id = object.__getattribute__(runtime_artifact_snapshot, "plugin_id")
        snapshot_revision = object.__getattribute__(
            runtime_artifact_snapshot,
            "runtime_artifact_revision",
        )
        snapshot_artifacts = object.__getattribute__(runtime_artifact_snapshot, "artifacts")
        snapshot_contents = object.__getattribute__(runtime_artifact_snapshot, "contents")
        artifact_paths = validate_runtime_artifact_paths(
            tuple(artifact.path for artifact in snapshot_artifacts)
        )
        content_paths = validate_runtime_artifact_paths(
            tuple(path for path, _content in snapshot_contents)
        )
    except Exception as exc:
        raise ComputerProviderRuntimeFacetValidationError(
            "computer execution handler runtime artifact snapshot is malformed."
        ) from exc
    if (
        snapshot_plugin_id != activated.plugin_id
        or snapshot_revision != activated.runtime_artifact_revision
        or artifact_paths != activated.manifest.runtime_artifacts
        or content_paths != artifact_paths
    ):
        raise ComputerProviderRuntimeFacetValidationError(
            "computer execution handler runtime artifact snapshot does not match activation."
        )
    return artifact_paths

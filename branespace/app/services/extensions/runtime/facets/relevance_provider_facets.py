from __future__ import annotations

import inspect
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import wraps
from typing import Any, NoReturn, final

from branespace.app.runtime.plugins.artifacts import (
    PluginRuntimeArtifactSnapshot,
)
from branespace.app.runtime.plugins.snapshot_imports import (
    RuntimeArtifactImportProvenance,
    runtime_import_scope,
)
from branespace.kernel.domain.extensions.plugins import validate_version
from branespace.kernel.domain.extensions.relevance_declarations import (
    RelevanceQueryMode,
    RelevanceRouteKind,
)
from branespace.kernel.domain.extensions.runtime_artifacts import (
    RuntimeArtifactFile,
    RuntimeArtifactValidationError,
    derive_provider_runtime_artifact_digest,
    validate_runtime_artifact_paths,
)
from branespace.kernel.domain.models.model_inference_authority import (
    MODEL_INFER_PROVIDER_CLASSES,
    PROVIDER_CLASS_LOCAL_RUNTIME,
)
from branespace.kernel.domain.relevance.query_v1 import (
    RELEVANCE_QUERY_CAPABILITY_NAME,
    RELEVANCE_QUERY_CONTRACT_DIGEST,
    RELEVANCE_QUERY_CONTRACT_ID,
    RELEVANCE_QUERY_CONTRACT_STEWARD_PLUGIN_ID,
    RELEVANCE_QUERY_EGRESS_CLASSES,
    RELEVANCE_QUERY_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.substrate.connections import (
    validate_connection_type_id,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    CapabilityRegistrationError,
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

MAX_RELEVANCE_PROVIDER_ROUTE_SUPPORTS = 128
MAX_RELEVANCE_PROVIDER_HOST_VECTOR_SPACES_PER_ROUTE = 64
RELEVANCE_PROVIDER_AUTHORITY_KINDS = frozenset(
    {"core_local", "plugin_local_provider", "external_provider"}
)
_HOST_LOCAL_RELEVANCE_DATA_EGRESS_CLASS = "local_process"
_RELEVANCE_PROVIDER_RUNTIME_FACET_GUARD = object()


class RelevanceProviderRuntimeFacetValidationError(ValueError):
    """Raised when a relevance.query runtime facet cannot be proven exactly."""


@dataclass(frozen=True, slots=True)
class RelevanceProviderRouteSupport:
    """One exact authority, placement, disclosure, and destination support tuple."""

    authority_kind: str
    route_kind: RelevanceRouteKind
    query_mode: RelevanceQueryMode
    provider_class: str
    connection_type_id: str | None
    destination_id: str
    data_egress_class: str
    host_vector_space_digests: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        try:
            route_kind = (
                self.route_kind
                if type(self.route_kind) is RelevanceRouteKind
                else RelevanceRouteKind(self.route_kind)
            )
            query_mode = (
                self.query_mode
                if type(self.query_mode) is RelevanceQueryMode
                else RelevanceQueryMode(self.query_mode)
            )
        except (TypeError, ValueError) as exc:
            raise RelevanceProviderRuntimeFacetValidationError(
                "relevance provider route kind or query mode is invalid."
            ) from exc
        authority_kind = require_non_empty("authority_kind", self.authority_kind)
        if authority_kind not in RELEVANCE_PROVIDER_AUTHORITY_KINDS:
            raise RelevanceProviderRuntimeFacetValidationError(
                "relevance provider authority kind is unsupported."
            )
        provider_class = require_non_empty("provider_class", self.provider_class)
        if provider_class not in MODEL_INFER_PROVIDER_CLASSES:
            raise RelevanceProviderRuntimeFacetValidationError(
                "relevance provider class is unsupported."
            )
        if (
            route_kind is RelevanceRouteKind.HOST_LOCAL_PROJECTION
            or authority_kind == "plugin_local_provider"
        ) and provider_class != PROVIDER_CLASS_LOCAL_RUNTIME:
            raise RelevanceProviderRuntimeFacetValidationError(
                "host-local and plugin-local relevance providers require local_runtime class."
            )
        if route_kind is RelevanceRouteKind.NOT_PARTICIPATING:
            raise RelevanceProviderRuntimeFacetValidationError(
                "not_participating is not a provider route."
            )
        connection_type_id = self.connection_type_id
        if route_kind is RelevanceRouteKind.HOST_LOCAL_PROJECTION:
            if authority_kind == "external_provider":
                raise RelevanceProviderRuntimeFacetValidationError(
                    "external_provider authorities cannot use host_local_projection."
                )
            if connection_type_id is not None:
                raise RelevanceProviderRuntimeFacetValidationError(
                    "host_local_projection provider routes cannot carry a connection type."
                )
        elif authority_kind == "core_local":
            raise RelevanceProviderRuntimeFacetValidationError(
                "core_local authorities cannot use authority_local_provider."
            )
        elif authority_kind == "plugin_local_provider":
            if connection_type_id is not None:
                raise RelevanceProviderRuntimeFacetValidationError(
                    "plugin-local authority-local relevance routes cannot carry a connection type."
                )
        else:
            if connection_type_id is None:
                raise RelevanceProviderRuntimeFacetValidationError(
                    "external authority-local relevance routes require one connection type."
                )
            try:
                connection_type_id = validate_connection_type_id(connection_type_id)
            except (TypeError, ValueError) as exc:
                raise RelevanceProviderRuntimeFacetValidationError(
                    "relevance provider connection type is invalid."
                ) from exc
        destination_id = require_non_empty("destination_id", self.destination_id)
        data_egress_class = require_non_empty("data_egress_class", self.data_egress_class)
        if data_egress_class not in RELEVANCE_QUERY_EGRESS_CLASSES:
            raise RelevanceProviderRuntimeFacetValidationError(
                "relevance provider data egress class is unsupported."
            )
        if (
            route_kind is RelevanceRouteKind.HOST_LOCAL_PROJECTION
            or authority_kind == "plugin_local_provider"
        ) and data_egress_class != _HOST_LOCAL_RELEVANCE_DATA_EGRESS_CLASS:
            raise RelevanceProviderRuntimeFacetValidationError(
                "host-local and plugin-local relevance providers require local_process egress."
            )
        if (
            route_kind is RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER
            and data_egress_class == "none"
        ):
            raise RelevanceProviderRuntimeFacetValidationError(
                "authority_local_provider relevance providers require non-none egress."
            )
        if authority_kind == "external_provider" and data_egress_class == "local_process":
            raise RelevanceProviderRuntimeFacetValidationError(
                "external relevance providers cannot claim local_process egress."
            )
        vector_space_digests = _vector_space_digests(self.host_vector_space_digests)
        if query_mode is RelevanceQueryMode.HOST_VECTOR:
            if not vector_space_digests:
                raise RelevanceProviderRuntimeFacetValidationError(
                    "host_vector relevance providers require at least one exact vector space."
                )
        elif vector_space_digests:
            raise RelevanceProviderRuntimeFacetValidationError(
                "host vector spaces require host_vector relevance support."
            )
        object.__setattr__(self, "route_kind", route_kind)
        object.__setattr__(self, "query_mode", query_mode)
        object.__setattr__(self, "authority_kind", authority_kind)
        object.__setattr__(self, "provider_class", provider_class)
        object.__setattr__(self, "connection_type_id", connection_type_id)
        object.__setattr__(self, "destination_id", destination_id)
        object.__setattr__(self, "data_egress_class", data_egress_class)
        object.__setattr__(self, "host_vector_space_digests", vector_space_digests)


@dataclass(frozen=True, slots=True)
class RelevanceProviderRuntimeDeclaration:
    """One plugin-staged exact route support, before host enrichment."""

    provider_id: str
    support: RelevanceProviderRouteSupport

    def __post_init__(self) -> None:
        provider_id = require_non_empty("provider_id", self.provider_id)
        support = _rematerialize_route_support(self.support)
        if support.destination_id != provider_id:
            raise RelevanceProviderRuntimeFacetValidationError(
                "relevance provider destination must match the exact provider."
            )
        object.__setattr__(self, "provider_id", provider_id)
        object.__setattr__(self, "support", support)


@final
class RelevanceProviderRuntimeFacet:
    """Host-derived, exact runtime evidence for one relevance.query provider."""

    __slots__ = (
        "_activated_manifest_digest",
        "_artifact_paths",
        "_contract_sidecar",
        "_provider",
        "_provider_artifact_digest",
        "_provider_class",
        "_provider_plugin_version",
        "_route_supports",
        "_runtime_artifact_revision",
    )

    def __init__(
        self,
        *,
        provider: ActiveCapabilityProviderDescriptor,
        provider_plugin_version: str,
        activated_manifest_digest: str,
        runtime_artifact_revision: str,
        provider_artifact_digest: str,
        artifact_paths: tuple[str, ...],
        contract_sidecar: ProviderContractSidecarResult,
        route_supports: tuple[RelevanceProviderRouteSupport, ...],
        _guard: object,
    ) -> None:
        if _guard is not _RELEVANCE_PROVIDER_RUNTIME_FACET_GUARD:
            raise TypeError("relevance runtime facets are minted by the host materializer.")
        if type(provider) is not ActiveCapabilityProviderDescriptor:
            raise TypeError("relevance runtime facet provider is malformed.")
        try:
            exact_provider = ActiveCapabilityProviderDescriptor(
                provider_id=object.__getattribute__(provider, "provider_id"),
                provider_plugin_id=object.__getattribute__(provider, "provider_plugin_id"),
                capability_name=object.__getattribute__(provider, "capability_name"),
                risk_class=object.__getattribute__(provider, "risk_class"),
            )
        except (AttributeError, TypeError, ValueError) as exc:
            raise RelevanceProviderRuntimeFacetValidationError(
                "relevance runtime facet provider is invalid."
            ) from exc
        if exact_provider != provider:
            raise RelevanceProviderRuntimeFacetValidationError(
                "relevance runtime facet provider is invalid."
            )
        if (
            provider.capability_name != RELEVANCE_QUERY_CAPABILITY_NAME
            or provider.risk_class is not RELEVANCE_QUERY_REQUIRED_RISK_CLASS
        ):
            raise RelevanceProviderRuntimeFacetValidationError(
                "relevance runtime facet requires one exact high-risk relevance.query provider."
            )
        if type(contract_sidecar) is not ProviderContractSidecarResult:
            raise TypeError("relevance runtime facet contract sidecar is malformed.")
        sidecar = contract_sidecar
        if (
            sidecar.provider_id != provider.provider_id
            or sidecar.provider_plugin_id != provider.provider_plugin_id
            or sidecar.capability_name != RELEVANCE_QUERY_CAPABILITY_NAME
            or sidecar.steward_plugin_id != RELEVANCE_QUERY_CONTRACT_STEWARD_PLUGIN_ID
            or sidecar.contract_id != RELEVANCE_QUERY_CONTRACT_ID
            or sidecar.contract_digest != RELEVANCE_QUERY_CONTRACT_DIGEST
        ):
            raise RelevanceProviderRuntimeFacetValidationError(
                "relevance runtime facet contract sidecar is not the exact accepted contract."
            )
        manifest_digest = validate_sha256_digest(
            "activated_manifest_digest",
            activated_manifest_digest,
        )
        runtime_revision = validate_sha256_digest(
            "runtime_artifact_revision",
            runtime_artifact_revision,
        )
        provider_digest = validate_sha256_digest(
            "provider_artifact_digest",
            provider_artifact_digest,
        )
        if (
            sidecar.activated_manifest_digest != manifest_digest
            or sidecar.runtime_artifact_revision != runtime_revision
        ):
            raise RelevanceProviderRuntimeFacetValidationError(
                "relevance runtime facet does not match its activated runtime contract."
            )
        try:
            plugin_version = validate_version(provider_plugin_version)
        except (TypeError, ValueError) as exc:
            raise RelevanceProviderRuntimeFacetValidationError(
                "relevance runtime facet provider plugin version is invalid."
            ) from exc
        try:
            exact_artifact_paths = validate_runtime_artifact_paths(artifact_paths)
        except RuntimeArtifactValidationError as exc:
            raise RelevanceProviderRuntimeFacetValidationError(str(exc)) from exc
        if not exact_artifact_paths:
            raise RelevanceProviderRuntimeFacetValidationError(
                "relevance runtime facet artifact paths must not be empty."
            )
        exact_route_supports = _route_supports(route_supports, provider_id=provider.provider_id)
        provider_classes = frozenset(support.provider_class for support in exact_route_supports)
        if len(provider_classes) != 1:
            raise RelevanceProviderRuntimeFacetValidationError(
                "one relevance provider cannot claim multiple provider classes."
            )
        object.__setattr__(self, "_provider", provider)
        object.__setattr__(self, "_provider_class", next(iter(provider_classes)))
        object.__setattr__(self, "_provider_plugin_version", plugin_version)
        object.__setattr__(self, "_activated_manifest_digest", manifest_digest)
        object.__setattr__(self, "_runtime_artifact_revision", runtime_revision)
        object.__setattr__(self, "_provider_artifact_digest", provider_digest)
        object.__setattr__(self, "_artifact_paths", exact_artifact_paths)
        object.__setattr__(self, "_contract_sidecar", sidecar)
        object.__setattr__(self, "_route_supports", exact_route_supports)

    @property
    def provider(self) -> ActiveCapabilityProviderDescriptor:
        return self._provider

    @property
    def activated_manifest_digest(self) -> str:
        return self._activated_manifest_digest

    @property
    def provider_plugin_version(self) -> str:
        return self._provider_plugin_version

    @property
    def provider_class(self) -> str:
        return self._provider_class

    @property
    def runtime_artifact_revision(self) -> str:
        return self._runtime_artifact_revision

    @property
    def provider_artifact_digest(self) -> str:
        return self._provider_artifact_digest

    @property
    def artifact_paths(self) -> tuple[str, ...]:
        return self._artifact_paths

    @property
    def contract_sidecar(self) -> ProviderContractSidecarResult:
        return self._contract_sidecar

    @property
    def route_supports(self) -> tuple[RelevanceProviderRouteSupport, ...]:
        return self._route_supports

    @property
    def provider_id(self) -> str:
        return self.provider.provider_id

    @property
    def provider_plugin_id(self) -> str:
        return self.provider.provider_plugin_id

    @property
    def capability_name(self) -> str:
        return self.provider.capability_name

    def __repr__(self) -> str:
        return "<Relevance provider runtime facet>"

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError("relevance provider runtime facets are immutable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("relevance provider runtime facets are process-local.")

    def __copy__(self) -> NoReturn:
        raise TypeError("relevance provider runtime facets are process-local.")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError("relevance provider runtime facets are process-local.")


def relevance_registration_context(context_type: type[Any]) -> type[Any]:
    """Attach the narrow relevance-registration surface to the runtime context."""

    context_type.relevance_provider_runtime_declarations = property(
        _registered_relevance_provider_runtime_declarations
    )
    context_type.declare_relevance_provider_runtime = declare_relevance_provider_runtime
    return context_type


def _registered_relevance_provider_runtime_declarations(
    context: Any,
) -> tuple[RelevanceProviderRuntimeDeclaration, ...]:
    values = getattr(context, "_relevance_provider_runtime_declarations", ())
    return tuple(values)


def declare_relevance_provider_runtime(
    context: Any,
    *,
    provider_id: str,
    authority_kind: str,
    route_kind: str,
    query_mode: str,
    provider_class: str,
    connection_type_id: str | None,
    destination_id: str,
    data_egress_class: str,
    host_vector_space_digests: tuple[str, ...] = (),
) -> None:
    """Stage one exact placement, disclosure, and destination support tuple."""

    try:
        declaration = RelevanceProviderRuntimeDeclaration(
            provider_id=provider_id,
            support=RelevanceProviderRouteSupport(
                authority_kind=authority_kind,
                route_kind=route_kind,
                query_mode=query_mode,
                provider_class=provider_class,
                connection_type_id=connection_type_id,
                destination_id=destination_id,
                data_egress_class=data_egress_class,
                host_vector_space_digests=host_vector_space_digests,
            ),
        )
    except (TypeError, ValueError) as exc:
        raise CapabilityRegistrationError(str(exc)) from exc
    matching_providers = tuple(
        provider
        for provider in context._provider_descriptors
        if provider.provider_id == declaration.provider_id
        and provider.provider_plugin_id == context.plugin_id
        and provider.capability_name == RELEVANCE_QUERY_CAPABILITY_NAME
        and provider.risk_class is RELEVANCE_QUERY_REQUIRED_RISK_CLASS
    )
    if len(matching_providers) != 1:
        raise CapabilityRegistrationError(
            "relevance provider runtime declaration requires one exact high-risk provider."
        )
    matching_handlers = tuple(
        handler
        for handler in context._provider_handlers
        if handler.provider_id == declaration.provider_id
        and handler.provider_plugin_id == context.plugin_id
        and handler.capability_name == RELEVANCE_QUERY_CAPABILITY_NAME
    )
    if len(matching_handlers) != 1 or not matching_handlers[0].accepts_context:
        raise CapabilityRegistrationError(
            "relevance provider runtime declaration requires one context-accepting handler."
        )
    existing = getattr(context, "_relevance_provider_runtime_declarations", None)
    if existing is None:
        existing = []
        object.__setattr__(context, "_relevance_provider_runtime_declarations", existing)
    if any(item == declaration for item in existing):
        raise CapabilityRegistrationError(
            "relevance provider runtime route declaration is already registered."
        )
    provider_declarations = tuple(
        item for item in existing if item.provider_id == declaration.provider_id
    )
    if any(
        item.support.provider_class != declaration.support.provider_class
        for item in provider_declarations
    ):
        raise CapabilityRegistrationError(
            "one relevance provider cannot claim multiple provider classes."
        )
    if any(
        item.provider_id == declaration.provider_id
        and _route_supports_overlap(item.support, declaration.support)
        for item in existing
    ):
        raise CapabilityRegistrationError(
            "relevance provider host-vector route declarations must not overlap."
        )
    if len(provider_declarations) >= MAX_RELEVANCE_PROVIDER_ROUTE_SUPPORTS:
        raise CapabilityRegistrationError(
            "relevance provider route declarations exceed the per-provider bound."
        )
    existing.append(declaration)


def typed_relevance_provider_runtime_declarations_from_context(
    context: Any,
) -> tuple[tuple[RelevanceProviderRuntimeDeclaration, ...], str | None]:
    try:
        values = context.relevance_provider_runtime_declarations
    except AttributeError, TypeError, ValueError:
        return (), "relevance provider runtime declarations are malformed"
    if type(values) is not tuple:
        return (), "relevance provider runtime declarations are malformed"
    try:
        provider_values = context.provider_descriptors
        context_plugin_id = context.plugin_id
    except AttributeError, TypeError, ValueError:
        return (), "relevance provider runtime declarations are malformed"
    if type(provider_values) is not tuple:
        return (), "relevance provider runtime declarations are malformed"
    relevance_provider_ids = frozenset(
        provider.provider_id
        for provider in provider_values
        if type(provider) is ActiveCapabilityProviderDescriptor
        and provider.provider_plugin_id == context_plugin_id
        and provider.capability_name == RELEVANCE_QUERY_CAPABILITY_NAME
    )
    if len(values) > len(relevance_provider_ids) * MAX_RELEVANCE_PROVIDER_ROUTE_SUPPORTS:
        return (), "relevance provider runtime declarations exceed the per-provider bound"
    normalized: list[RelevanceProviderRuntimeDeclaration] = []
    declaration_counts: dict[str, int] = {}
    for value in values:
        if type(value) is not RelevanceProviderRuntimeDeclaration:
            return (), "relevance provider runtime declarations are malformed"
        try:
            exact = RelevanceProviderRuntimeDeclaration(
                provider_id=object.__getattribute__(value, "provider_id"),
                support=object.__getattribute__(value, "support"),
            )
        except AttributeError, TypeError, ValueError:
            return (), "relevance provider runtime declarations are malformed"
        if exact != value:
            return (), "relevance provider runtime declarations are malformed"
        declaration_counts[exact.provider_id] = declaration_counts.get(exact.provider_id, 0) + 1
        if declaration_counts[exact.provider_id] > MAX_RELEVANCE_PROVIDER_ROUTE_SUPPORTS:
            return (), "relevance provider runtime declarations exceed the per-provider bound"
        normalized.append(exact)
    identities = tuple((item.provider_id, item.support) for item in normalized)
    if len(set(identities)) != len(identities):
        return (), "relevance provider runtime route declarations must be unique"
    by_provider = _group_by_provider_id(normalized)
    try:
        for provider_id, declarations in by_provider.items():
            _route_supports(
                tuple(declaration.support for declaration in declarations),
                provider_id=provider_id,
            )
    except TypeError, ValueError:
        return (), "relevance provider runtime route declarations are malformed"
    return tuple(normalized), None


def materialize_relevance_provider_runtime_facets(
    activated: ActivatedPluginManifest,
    *,
    providers: Iterable[ActiveCapabilityProviderDescriptor],
    handlers: Iterable[ProviderHandlerReference],
    sidecars: Iterable[ProviderContractSidecarResult],
    declarations: Iterable[RelevanceProviderRuntimeDeclaration],
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot | None,
    runtime_import_provenance: RuntimeArtifactImportProvenance | None,
) -> tuple[RelevanceProviderRuntimeFacet, ...]:
    relevance_providers = tuple(
        provider
        for provider in providers
        if provider.provider_plugin_id == activated.plugin_id
        and provider.capability_name == RELEVANCE_QUERY_CAPABILITY_NAME
    )
    declaration_items = tuple(declarations)
    relevance_handlers = tuple(
        handler
        for handler in handlers
        if handler.provider_plugin_id == activated.plugin_id
        and handler.capability_name == RELEVANCE_QUERY_CAPABILITY_NAME
    )
    manifest_artifact_declarations = tuple(
        declaration
        for declaration in activated.manifest.provider_runtime_artifacts
        if declaration.capability_name == RELEVANCE_QUERY_CAPABILITY_NAME
    )
    if (
        not relevance_providers
        and not declaration_items
        and not relevance_handlers
        and not manifest_artifact_declarations
    ):
        return ()
    if not activated.manifest.runtime_artifacts:
        raise RelevanceProviderRuntimeFacetValidationError(
            "relevance.query providers require a declared runtime artifact set"
        )
    runtime_revision = activated.runtime_artifact_revision
    if runtime_revision is None:
        raise RelevanceProviderRuntimeFacetValidationError(
            "relevance.query providers require an activated runtime artifact revision"
        )
    if type(runtime_import_provenance) is not RuntimeArtifactImportProvenance:
        raise RelevanceProviderRuntimeFacetValidationError(
            "relevance.query provider runtime artifact provenance is unavailable."
        )
    artifacts_by_path = _verified_snapshot_artifacts_by_path(
        activated,
        runtime_artifact_snapshot=runtime_artifact_snapshot,
    )

    providers_by_id = _unique_by_provider_id(
        relevance_providers,
        kind="relevance.query provider",
    )
    handlers_by_id = _group_by_provider_id(relevance_handlers)
    declarations_by_id = _group_by_provider_id(declaration_items)
    if set(declarations_by_id) != set(providers_by_id):
        raise RelevanceProviderRuntimeFacetValidationError(
            "each relevance.query provider requires one exact runtime declaration."
        )
    if set(handlers_by_id) != set(providers_by_id):
        raise RelevanceProviderRuntimeFacetValidationError(
            "each relevance.query provider requires one exact runtime handler."
        )

    sidecar_items = tuple(sidecars)
    runtime_artifact_declarations = {
        (declaration.provider_id, declaration.capability_name): declaration
        for declaration in manifest_artifact_declarations
    }
    declared_provider_ids = {
        provider_id for provider_id, _capability_name in runtime_artifact_declarations
    }
    if runtime_artifact_declarations and declared_provider_ids != set(providers_by_id):
        raise RelevanceProviderRuntimeFacetValidationError(
            "relevance.query provider_runtime_artifacts must exactly cover this plugin's "
            "relevance.query providers."
        )
    facets: list[RelevanceProviderRuntimeFacet] = []
    for provider_id in sorted(providers_by_id):
        provider = providers_by_id[provider_id]
        if provider.risk_class is not RELEVANCE_QUERY_REQUIRED_RISK_CLASS:
            raise RelevanceProviderRuntimeFacetValidationError(
                f"relevance.query provider must be registered at high risk: {provider_id}."
            )
        matching_handlers = handlers_by_id.get(provider_id, ())
        if len(matching_handlers) != 1 or not matching_handlers[0].accepts_context:
            raise RelevanceProviderRuntimeFacetValidationError(
                f"relevance.query provider requires one context-accepting handler: {provider_id}."
            )
        matching_sidecars = tuple(
            sidecar
            for sidecar in sidecar_items
            if type(sidecar) is ProviderContractSidecarResult
            and sidecar.provider_id == provider_id
            and sidecar.provider_plugin_id == activated.plugin_id
            and sidecar.capability_name == RELEVANCE_QUERY_CAPABILITY_NAME
            and sidecar.steward_plugin_id == RELEVANCE_QUERY_CONTRACT_STEWARD_PLUGIN_ID
            and sidecar.contract_id == RELEVANCE_QUERY_CONTRACT_ID
            and sidecar.contract_digest == RELEVANCE_QUERY_CONTRACT_DIGEST
        )
        if len(matching_sidecars) != 1:
            raise RelevanceProviderRuntimeFacetValidationError(
                "relevance.query provider requires one exact accepted contract sidecar: "
                f"{provider_id}."
            )
        sidecar = matching_sidecars[0]
        if (
            sidecar.activated_manifest_digest != activated.manifest_digest
            or sidecar.runtime_artifact_revision != runtime_revision
        ):
            raise RelevanceProviderRuntimeFacetValidationError(
                "relevance.query provider contract sidecar does not match the activated runtime: "
                f"{provider_id}."
            )

        artifact_declaration = runtime_artifact_declarations.get(
            (provider_id, RELEVANCE_QUERY_CAPABILITY_NAME)
        )
        if artifact_declaration is None:
            artifact_paths = activated.manifest.runtime_artifacts
            provider_artifact_digest = runtime_revision
        else:
            artifact_paths = artifact_declaration.artifact_paths
            try:
                provider_artifact_digest = derive_provider_runtime_artifact_digest(
                    plugin_id=activated.plugin_id,
                    provider_id=provider_id,
                    capability_name=RELEVANCE_QUERY_CAPABILITY_NAME,
                    artifacts=tuple(artifacts_by_path[path] for path in artifact_paths),
                )
            except (KeyError, RuntimeArtifactValidationError) as exc:
                raise RelevanceProviderRuntimeFacetValidationError(
                    "relevance.query provider artifact subset is not present in the verified "
                    f"runtime snapshot: {provider_id}."
                ) from exc
        origin_path = runtime_import_provenance.artifact_path_for_callable(
            matching_handlers[0].handler
        )
        if origin_path is None or origin_path not in artifact_paths:
            raise RelevanceProviderRuntimeFacetValidationError(
                "relevance.query provider handler must originate from its declared runtime "
                f"artifact subset: {provider_id}."
            )
        route_supports = tuple(
            declaration.support for declaration in declarations_by_id[provider_id]
        )
        facets.append(
            RelevanceProviderRuntimeFacet(
                provider=provider,
                provider_plugin_version=activated.version,
                activated_manifest_digest=activated.manifest_digest,
                runtime_artifact_revision=runtime_revision,
                provider_artifact_digest=provider_artifact_digest,
                artifact_paths=artifact_paths,
                contract_sidecar=sidecar,
                route_supports=route_supports,
                _guard=_RELEVANCE_PROVIDER_RUNTIME_FACET_GUARD,
            )
        )
    return tuple(facets)


def _verified_snapshot_artifacts_by_path(
    activated: ActivatedPluginManifest,
    *,
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot | None,
) -> dict[str, RuntimeArtifactFile]:
    if type(runtime_artifact_snapshot) is not PluginRuntimeArtifactSnapshot:
        raise RelevanceProviderRuntimeFacetValidationError(
            "relevance.query providers require an exact verified runtime artifact snapshot."
        )
    try:
        plugin_id = object.__getattribute__(runtime_artifact_snapshot, "plugin_id")
        runtime_revision = object.__getattribute__(
            runtime_artifact_snapshot,
            "runtime_artifact_revision",
        )
        artifacts = object.__getattribute__(runtime_artifact_snapshot, "artifacts")
        contents = object.__getattribute__(runtime_artifact_snapshot, "contents")
        if type(artifacts) is not tuple or not all(
            type(artifact) is RuntimeArtifactFile for artifact in artifacts
        ):
            raise TypeError
        artifact_paths = tuple(artifact.path for artifact in artifacts)
        content_paths = tuple(path for path, _content in contents)
    except (AttributeError, TypeError, ValueError) as exc:
        raise RelevanceProviderRuntimeFacetValidationError(
            "relevance.query provider runtime artifact snapshot is malformed."
        ) from exc
    if (
        plugin_id != activated.plugin_id
        or runtime_revision != activated.runtime_artifact_revision
        or artifact_paths != activated.manifest.runtime_artifacts
        or content_paths != artifact_paths
    ):
        raise RelevanceProviderRuntimeFacetValidationError(
            "relevance.query provider runtime artifact snapshot does not match activation."
        )
    return {artifact.path: artifact for artifact in artifacts}


def _unique_by_provider_id(values: Iterable[Any], *, kind: str) -> dict[str, Any]:
    grouped = _group_by_provider_id(values)
    if any(len(items) != 1 for items in grouped.values()):
        raise RelevanceProviderRuntimeFacetValidationError(f"{kind} identities must be unique.")
    return {provider_id: items[0] for provider_id, items in grouped.items()}


def _group_by_provider_id(values: Iterable[Any]) -> dict[str, list[Any]]:
    grouped: dict[str, list[Any]] = {}
    for value in values:
        try:
            provider_id = object.__getattribute__(value, "provider_id")
        except (AttributeError, TypeError) as exc:
            raise RelevanceProviderRuntimeFacetValidationError(
                "relevance provider runtime contribution is malformed."
            ) from exc
        grouped.setdefault(require_non_empty("provider_id", provider_id), []).append(value)
    return grouped


def _route_supports(
    value: object,
    *,
    provider_id: str,
) -> tuple[RelevanceProviderRouteSupport, ...]:
    if type(value) is not tuple or not 1 <= len(value) <= MAX_RELEVANCE_PROVIDER_ROUTE_SUPPORTS:
        raise RelevanceProviderRuntimeFacetValidationError(
            "relevance provider route supports must be a bounded non-empty tuple."
        )
    supports = tuple(_rematerialize_route_support(item) for item in value)
    if any(item.destination_id != provider_id for item in supports):
        raise RelevanceProviderRuntimeFacetValidationError(
            "relevance provider route destination must match its exact provider."
        )
    if len(set(supports)) != len(supports):
        raise RelevanceProviderRuntimeFacetValidationError(
            "relevance provider route supports must not contain duplicates."
        )
    if len({support.provider_class for support in supports}) != 1:
        raise RelevanceProviderRuntimeFacetValidationError(
            "one relevance provider cannot claim multiple provider classes."
        )
    for index, support in enumerate(supports):
        if any(_route_supports_overlap(support, other) for other in supports[index + 1 :]):
            raise RelevanceProviderRuntimeFacetValidationError(
                "relevance provider host-vector route supports must not overlap."
            )
    return tuple(
        sorted(
            supports,
            key=lambda item: (
                item.route_kind.value,
                item.authority_kind,
                item.query_mode.value,
                item.provider_class,
                "" if item.connection_type_id is None else item.connection_type_id,
                item.destination_id,
                item.data_egress_class,
                item.host_vector_space_digests,
            ),
        )
    )


def _rematerialize_route_support(value: object) -> RelevanceProviderRouteSupport:
    if type(value) is not RelevanceProviderRouteSupport:
        raise RelevanceProviderRuntimeFacetValidationError(
            "relevance provider route support is malformed."
        )
    try:
        exact = RelevanceProviderRouteSupport(
            authority_kind=object.__getattribute__(value, "authority_kind"),
            route_kind=object.__getattribute__(value, "route_kind"),
            query_mode=object.__getattribute__(value, "query_mode"),
            provider_class=object.__getattribute__(value, "provider_class"),
            connection_type_id=object.__getattribute__(value, "connection_type_id"),
            destination_id=object.__getattribute__(value, "destination_id"),
            data_egress_class=object.__getattribute__(value, "data_egress_class"),
            host_vector_space_digests=object.__getattribute__(
                value,
                "host_vector_space_digests",
            ),
        )
    except (AttributeError, TypeError, ValueError) as exc:
        raise RelevanceProviderRuntimeFacetValidationError(
            "relevance provider route support is malformed."
        ) from exc
    if exact != value:
        raise RelevanceProviderRuntimeFacetValidationError(
            "relevance provider route support is malformed."
        )
    return exact


def _route_supports_overlap(
    left: RelevanceProviderRouteSupport,
    right: RelevanceProviderRouteSupport,
) -> bool:
    return (
        left.query_mode is RelevanceQueryMode.HOST_VECTOR
        and right.query_mode is RelevanceQueryMode.HOST_VECTOR
        and (
            left.authority_kind,
            left.route_kind,
            left.query_mode,
            left.provider_class,
            left.connection_type_id,
            left.destination_id,
            left.data_egress_class,
        )
        == (
            right.authority_kind,
            right.route_kind,
            right.query_mode,
            right.provider_class,
            right.connection_type_id,
            right.destination_id,
            right.data_egress_class,
        )
        and not set(left.host_vector_space_digests).isdisjoint(right.host_vector_space_digests)
    )


def _vector_space_digests(value: object) -> tuple[str, ...]:
    if type(value) is not tuple or len(value) > MAX_RELEVANCE_PROVIDER_HOST_VECTOR_SPACES_PER_ROUTE:
        raise RelevanceProviderRuntimeFacetValidationError(
            "relevance host vector spaces must be a bounded tuple."
        )
    try:
        values = tuple(validate_sha256_digest("host_vector_space_digest", item) for item in value)
    except (TypeError, ValueError) as exc:
        raise RelevanceProviderRuntimeFacetValidationError(
            "relevance host vector space digest is invalid."
        ) from exc
    if len(set(values)) != len(values):
        raise RelevanceProviderRuntimeFacetValidationError(
            "relevance host vector spaces must not contain duplicates."
        )
    return tuple(sorted(values))


def _retained_relevance_handler(
    handler: Callable[[Any, Any], Any],
    *,
    module_name: str,
    manifest_path: str,
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot,
) -> Callable[[Any, Any], Any]:
    if inspect.iscoroutinefunction(handler):

        @wraps(handler)
        async def invoke_async(request: Any, context: Any) -> Any:
            with runtime_import_scope(
                module_name,
                manifest_path=manifest_path,
                runtime_artifact_snapshot=runtime_artifact_snapshot,
                retained_callable=handler,
            ):
                return await handler(request, context)

        return invoke_async

    @wraps(handler)
    def invoke(request: Any, context: Any) -> Any:
        with runtime_import_scope(
            module_name,
            manifest_path=manifest_path,
            runtime_artifact_snapshot=runtime_artifact_snapshot,
            retained_callable=handler,
        ):
            return handler(request, context)

    return invoke


def _same_object_tuple(left: object, right: object) -> bool:
    return (
        type(left) is tuple
        and type(right) is tuple
        and len(left) == len(right)
        and all(item is candidate for item, candidate in zip(left, right, strict=True))
    )


def _same_route_set(
    left: Iterable[tuple[RelevanceProviderRuntimeFacet, RelevanceProviderRouteSupport]],
    right: Iterable[tuple[RelevanceProviderRuntimeFacet, RelevanceProviderRouteSupport]],
) -> bool:
    left = tuple(left)
    right = tuple(right)
    left_keys = tuple((id(facet), id(support)) for facet, support in left)
    right_keys = tuple((id(facet), id(support)) for facet, support in right)
    return (
        len(left_keys) == len(right_keys)
        and len(set(left_keys)) == len(left_keys)
        and len(set(right_keys)) == len(right_keys)
        and frozenset(left_keys) == frozenset(right_keys)
    )


def _projection_route_sort_key(support: RelevanceProviderRouteSupport) -> tuple[object, ...]:
    return (
        support.route_kind.value,
        support.authority_kind,
        support.query_mode.value,
        support.provider_class,
        "" if support.connection_type_id is None else support.connection_type_id,
        support.destination_id,
        support.data_egress_class,
        support.host_vector_space_digests,
    )


__all__ = (
    "MAX_RELEVANCE_PROVIDER_HOST_VECTOR_SPACES_PER_ROUTE",
    "MAX_RELEVANCE_PROVIDER_ROUTE_SUPPORTS",
    "RELEVANCE_PROVIDER_AUTHORITY_KINDS",
    "RelevanceProviderRouteSupport",
    "RelevanceProviderRuntimeDeclaration",
    "RelevanceProviderRuntimeFacet",
    "RelevanceProviderRuntimeFacetValidationError",
    "materialize_relevance_provider_runtime_facets",
    "relevance_registration_context",
    "typed_relevance_provider_runtime_declarations_from_context",
)

"""Exact process-local relevance projection maintenance worker facets."""

from __future__ import annotations

import inspect
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import wraps
from typing import Any, NoReturn, final

from branespace.app.runtime.plugins.artifacts import PluginRuntimeArtifactSnapshot
from branespace.app.runtime.plugins.snapshot_imports import (
    RuntimeArtifactImportProvenance,
    runtime_import_scope,
)
from branespace.kernel.domain.extensions.relevance_declarations import RelevanceRouteKind
from branespace.kernel.domain.relevance.query_v1 import (
    RELEVANCE_QUERY_CAPABILITY_NAME,
    RELEVANCE_QUERY_REQUIRED_RISK_CLASS,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    CapabilityRegistrationError,
)
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)

from ..loading.dtos import provider_handler_accepts_context, require_non_empty
from .relevance_provider_facets import (
    RelevanceProviderRouteSupport,
    RelevanceProviderRuntimeDeclaration,
    RelevanceProviderRuntimeFacet,
    relevance_registration_context,
)

RELEVANCE_HOST_PROJECTION_WORKER_FACET_ID = "relevance.projection.host_local.worker.v1"
RELEVANCE_PLUGIN_LOCAL_PROJECTION_WORKER_FACET_ID = "relevance.projection.plugin_local.worker.v1"
RELEVANCE_PROJECTION_WORKER_FACET_IDS = frozenset(
    {
        RELEVANCE_HOST_PROJECTION_WORKER_FACET_ID,
        RELEVANCE_PLUGIN_LOCAL_PROJECTION_WORKER_FACET_ID,
    }
)
_RELEVANCE_PROJECTION_WORKER_FACET_GUARD = object()

RelevanceProjectionWorkerHandler = Callable[[Any, Any], Any]


class RelevanceProjectionWorkerFacetValidationError(ValueError):
    """Raised when a projection worker cannot be tied to one exact route."""


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class RelevanceProjectionWorkerDeclaration:
    """One dedicated maintenance callable staged outside generic capabilities."""

    provider_id: str
    provider_plugin_id: str
    worker_facet_id: str
    handler: RelevanceProjectionWorkerHandler

    def __post_init__(self) -> None:
        object.__setattr__(self, "provider_id", require_non_empty("provider_id", self.provider_id))
        object.__setattr__(
            self,
            "provider_plugin_id",
            require_non_empty("provider_plugin_id", self.provider_plugin_id),
        )
        worker_facet_id = require_non_empty("worker_facet_id", self.worker_facet_id)
        if worker_facet_id not in RELEVANCE_PROJECTION_WORKER_FACET_IDS:
            raise RelevanceProjectionWorkerFacetValidationError(
                "relevance projection worker facet id is unsupported."
            )
        _validate_worker_handler(self.handler)
        object.__setattr__(self, "worker_facet_id", worker_facet_id)

    def __repr__(self) -> str:
        return "<relevance projection worker declaration>"


@final
class RelevanceProjectionWorkerRuntimeFacet:
    """Host-minted worker authority for one exact relevance route support."""

    __slots__ = (
        "_handler",
        "_provider_runtime_facet",
        "_route_support",
        "_worker_facet_id",
    )

    def __init__(
        self,
        *,
        provider_runtime_facet: RelevanceProviderRuntimeFacet,
        route_support: RelevanceProviderRouteSupport,
        worker_facet_id: str,
        handler: RelevanceProjectionWorkerHandler,
        _guard: object,
    ) -> None:
        if _guard is not _RELEVANCE_PROJECTION_WORKER_FACET_GUARD:
            raise TypeError("relevance projection worker facets are host-minted.")
        if type(provider_runtime_facet) is not RelevanceProviderRuntimeFacet:
            raise TypeError("relevance projection worker provider facet is malformed.")
        if type(route_support) is not RelevanceProviderRouteSupport or not any(
            route_support is support for support in provider_runtime_facet.route_supports
        ):
            raise RelevanceProjectionWorkerFacetValidationError(
                "relevance projection worker route escaped provider-facet custody."
            )
        if worker_facet_id != _worker_facet_id_for_support(route_support):
            raise RelevanceProjectionWorkerFacetValidationError(
                "relevance projection worker facet does not match its exact route."
            )
        _validate_worker_handler(handler)
        object.__setattr__(self, "_provider_runtime_facet", provider_runtime_facet)
        object.__setattr__(self, "_route_support", route_support)
        object.__setattr__(self, "_worker_facet_id", worker_facet_id)
        object.__setattr__(self, "_handler", handler)

    @property
    def provider_runtime_facet(self) -> RelevanceProviderRuntimeFacet:
        return self._provider_runtime_facet

    @property
    def provider(self) -> ActiveCapabilityProviderDescriptor:
        return self.provider_runtime_facet.provider

    @property
    def provider_id(self) -> str:
        return self.provider_runtime_facet.provider_id

    @property
    def provider_plugin_id(self) -> str:
        return self.provider_runtime_facet.provider_plugin_id

    @property
    def provider_plugin_version(self) -> str:
        return self.provider_runtime_facet.provider_plugin_version

    @property
    def activated_manifest_digest(self) -> str:
        return self.provider_runtime_facet.activated_manifest_digest

    @property
    def runtime_artifact_revision(self) -> str:
        return self.provider_runtime_facet.runtime_artifact_revision

    @property
    def provider_artifact_digest(self) -> str:
        return self.provider_runtime_facet.provider_artifact_digest

    @property
    def artifact_paths(self) -> tuple[str, ...]:
        return self.provider_runtime_facet.artifact_paths

    @property
    def route_support(self) -> RelevanceProviderRouteSupport:
        return self._route_support

    @property
    def worker_facet_id(self) -> str:
        return self._worker_facet_id

    def invoke(self, request: Any, context: Any) -> Any:
        """Invoke only after the owning coordinator has minted both arguments."""

        return self._handler(request, context)

    def __repr__(self) -> str:
        return "<relevance projection worker runtime facet>"

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError("relevance projection worker facets are immutable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("relevance projection worker facets are process-local.")

    def __copy__(self) -> NoReturn:
        raise TypeError("relevance projection worker facets are process-local.")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError("relevance projection worker facets are process-local.")


def relevance_projection_worker_registration_context(context_type: type[Any]) -> type[Any]:
    """Attach only the two ADR-161 maintenance registration operations."""

    context_type.relevance_projection_worker_declarations = property(
        _registered_relevance_projection_worker_declarations
    )
    context_type.declare_relevance_host_projection_worker = declare_relevance_host_projection_worker
    context_type.declare_relevance_plugin_local_projection_worker = (
        declare_relevance_plugin_local_projection_worker
    )
    return context_type


def relevance_runtime_registration_context(context_type: type[Any]) -> type[Any]:
    """Attach relevance query and maintenance registration as one exact surface."""

    from .relevance_authority_local_readiness_facets import (
        relevance_authority_local_readiness_registration_context,
    )
    from .relevance_projection_planner_facets import (
        relevance_projection_planner_registration_context,
    )

    return relevance_registration_context(
        relevance_projection_worker_registration_context(
            relevance_projection_planner_registration_context(
                relevance_authority_local_readiness_registration_context(context_type)
            )
        )
    )


def _registered_relevance_projection_worker_declarations(
    context: Any,
) -> tuple[RelevanceProjectionWorkerDeclaration, ...]:
    return tuple(getattr(context, "_relevance_projection_worker_declarations", ()))


def declare_relevance_host_projection_worker(
    context: Any,
    *,
    provider_id: str,
    handler: RelevanceProjectionWorkerHandler,
) -> None:
    _declare_projection_worker(
        context,
        provider_id=provider_id,
        worker_facet_id=RELEVANCE_HOST_PROJECTION_WORKER_FACET_ID,
        handler=handler,
    )


def declare_relevance_plugin_local_projection_worker(
    context: Any,
    *,
    provider_id: str,
    handler: RelevanceProjectionWorkerHandler,
) -> None:
    _declare_projection_worker(
        context,
        provider_id=provider_id,
        worker_facet_id=RELEVANCE_PLUGIN_LOCAL_PROJECTION_WORKER_FACET_ID,
        handler=handler,
    )


def _declare_projection_worker(
    context: Any,
    *,
    provider_id: str,
    worker_facet_id: str,
    handler: RelevanceProjectionWorkerHandler,
) -> None:
    try:
        declaration = RelevanceProjectionWorkerDeclaration(
            provider_id=provider_id,
            provider_plugin_id=context.plugin_id,
            worker_facet_id=worker_facet_id,
            handler=handler,
        )
    except (AttributeError, TypeError, ValueError) as exc:
        raise CapabilityRegistrationError(str(exc)) from exc
    providers = tuple(
        provider
        for provider in context._provider_descriptors
        if provider.provider_id == declaration.provider_id
        and provider.provider_plugin_id == declaration.provider_plugin_id
        and provider.capability_name == RELEVANCE_QUERY_CAPABILITY_NAME
        and provider.risk_class is RELEVANCE_QUERY_REQUIRED_RISK_CLASS
    )
    if len(providers) != 1:
        raise CapabilityRegistrationError(
            "relevance projection worker requires one exact high-risk relevance provider."
        )
    route_declarations = tuple(
        item
        for item in context.relevance_provider_runtime_declarations
        if item.provider_id == declaration.provider_id
        and _worker_facet_id_for_support(item.support) == declaration.worker_facet_id
    )
    if not route_declarations:
        raise CapabilityRegistrationError(
            "relevance projection worker requires an existing exact supported route."
        )
    query_handlers = tuple(
        item.handler
        for item in context._provider_handlers
        if item.provider_id == declaration.provider_id
        and item.provider_plugin_id == declaration.provider_plugin_id
        and item.capability_name == RELEVANCE_QUERY_CAPABILITY_NAME
    )
    if len(query_handlers) != 1:
        raise CapabilityRegistrationError(
            "relevance projection worker requires one exact relevance query handler."
        )
    if declaration.handler is query_handlers[0]:
        raise CapabilityRegistrationError(
            "relevance projection maintenance requires a dedicated non-query handler."
        )
    existing = getattr(context, "_relevance_projection_worker_declarations", None)
    if existing is None:
        existing = []
        object.__setattr__(context, "_relevance_projection_worker_declarations", existing)
    if any(
        (item.provider_id, item.worker_facet_id)
        == (declaration.provider_id, declaration.worker_facet_id)
        for item in existing
    ):
        raise CapabilityRegistrationError(
            "relevance projection worker is already declared for this route kind."
        )
    existing.append(declaration)


def typed_relevance_projection_worker_declarations_from_context(
    context: Any,
    *,
    relevance_declarations: Iterable[RelevanceProviderRuntimeDeclaration],
) -> tuple[tuple[RelevanceProjectionWorkerDeclaration, ...], str | None]:
    try:
        values = context.relevance_projection_worker_declarations
        provider_values = context.provider_descriptors
        context_plugin_id = context.plugin_id
    except AttributeError, TypeError, ValueError:
        return (), "relevance projection worker declarations are malformed"
    if type(values) is not tuple or type(provider_values) is not tuple:
        return (), "relevance projection worker declarations are malformed"
    relevance_providers = tuple(
        provider
        for provider in provider_values
        if type(provider) is ActiveCapabilityProviderDescriptor
        and provider.provider_plugin_id == context_plugin_id
        and provider.capability_name == RELEVANCE_QUERY_CAPABILITY_NAME
        and provider.risk_class is RELEVANCE_QUERY_REQUIRED_RISK_CLASS
    )
    if len(values) > len(relevance_providers) * len(RELEVANCE_PROJECTION_WORKER_FACET_IDS):
        return (), "relevance projection worker declarations exceed the provider bound"

    normalized: list[RelevanceProjectionWorkerDeclaration] = []
    for value in values:
        try:
            exact = _rematerialize_worker_declaration(value)
        except AttributeError, TypeError, ValueError:
            return (), "relevance projection worker declarations are malformed"
        if exact.provider_plugin_id != context_plugin_id:
            return (), "relevance projection worker plugin id does not match loaded plugin"
        normalized.append(exact)
    keys = tuple((item.provider_id, item.worker_facet_id) for item in normalized)
    if len(set(keys)) != len(keys):
        return (), "relevance projection worker declarations must be unique"

    required_keys = _required_worker_keys(relevance_declarations)
    if frozenset(keys) != required_keys:
        return (), "relevance projection workers must exactly cover maintained routes"
    provider_keys = frozenset(provider.provider_id for provider in relevance_providers)
    if any(provider_id not in provider_keys for provider_id, _facet_id in keys):
        return (), "relevance projection worker has no exact relevance provider"
    return tuple(normalized), None


def materialize_relevance_projection_worker_runtime_facets(
    activated: ActivatedPluginManifest,
    *,
    provider_facets: Iterable[RelevanceProviderRuntimeFacet],
    declarations: Iterable[RelevanceProjectionWorkerDeclaration],
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot | None,
    runtime_import_provenance: RuntimeArtifactImportProvenance | None,
    entrypoint_module_name: str,
    runtime_manifest_path: str,
) -> tuple[RelevanceProjectionWorkerRuntimeFacet, ...]:
    provider_facets = tuple(provider_facets)
    declarations = tuple(declarations)
    required_routes = tuple(
        (facet, support, worker_facet_id)
        for facet in provider_facets
        for support in facet.route_supports
        if (worker_facet_id := _worker_facet_id_for_support(support)) is not None
    )
    if not required_routes and not declarations:
        return ()
    _validate_worker_materialization_runtime(
        activated,
        provider_facets=provider_facets,
        runtime_artifact_snapshot=runtime_artifact_snapshot,
        runtime_import_provenance=runtime_import_provenance,
    )
    assert runtime_import_provenance is not None
    assert runtime_artifact_snapshot is not None

    declarations_by_key: dict[tuple[str, str], RelevanceProjectionWorkerDeclaration] = {}
    for declaration in declarations:
        exact = _rematerialize_worker_declaration(declaration)
        key = (exact.provider_id, exact.worker_facet_id)
        if key in declarations_by_key:
            raise RelevanceProjectionWorkerFacetValidationError(
                "relevance projection worker declarations must be unique."
            )
        declarations_by_key[key] = exact
    required_keys = frozenset(
        (facet.provider_id, worker_facet_id) for facet, _support, worker_facet_id in required_routes
    )
    if frozenset(declarations_by_key) != required_keys:
        raise RelevanceProjectionWorkerFacetValidationError(
            "relevance projection workers must exactly cover maintained routes."
        )

    retained_handlers: dict[tuple[str, str], RelevanceProjectionWorkerHandler] = {}
    for key, declaration in declarations_by_key.items():
        provider_facet = next(
            (facet for facet in provider_facets if facet.provider_id == declaration.provider_id),
            None,
        )
        if provider_facet is None or declaration.provider_plugin_id != activated.plugin_id:
            raise RelevanceProjectionWorkerFacetValidationError(
                "relevance projection worker has no exact provider runtime facet."
            )
        origin_path = runtime_import_provenance.artifact_path_for_callable(declaration.handler)
        if origin_path is None or origin_path not in provider_facet.artifact_paths:
            raise RelevanceProjectionWorkerFacetValidationError(
                "relevance projection worker must originate from its provider artifact subset."
            )
        retained_handlers[key] = _retained_worker_handler(
            declaration.handler,
            module_name=entrypoint_module_name,
            manifest_path=runtime_manifest_path,
            runtime_artifact_snapshot=runtime_artifact_snapshot,
        )

    return tuple(
        RelevanceProjectionWorkerRuntimeFacet(
            provider_runtime_facet=provider_facet,
            route_support=support,
            worker_facet_id=worker_facet_id,
            handler=retained_handlers[(provider_facet.provider_id, worker_facet_id)],
            _guard=_RELEVANCE_PROJECTION_WORKER_FACET_GUARD,
        )
        for provider_facet, support, worker_facet_id in sorted(
            required_routes,
            key=lambda item: (
                item[0].provider_id,
                item[2],
                _route_support_sort_key(item[1]),
            ),
        )
    )


def relevance_projection_worker_runtime_facet_validation_failures_for(
    contributions: Iterable[Any],
) -> dict[str, str]:
    """Require each private worker facet to remain with its exact load result."""

    failures: dict[str, str] = {}
    for contribution in contributions:
        plugin_id = contribution.plugin_result.plugin_id
        facets = contribution.relevance_projection_worker_runtime_facets
        load_facets = contribution.plugin_result.relevance_projection_worker_runtime_facets
        if not _same_object_tuple(facets, load_facets):
            failures.setdefault(
                plugin_id,
                "relevance projection worker facets escaped exact load-result custody",
            )
            continue
        provider_facets = contribution.relevance_provider_runtime_facets
        if type(provider_facets) is not tuple:
            failures.setdefault(plugin_id, "relevance provider runtime facets are malformed")
            continue
        expected = tuple(
            (provider_facet, support, worker_facet_id)
            for provider_facet in provider_facets
            if type(provider_facet) is RelevanceProviderRuntimeFacet
            for support in provider_facet.route_supports
            if (worker_facet_id := _worker_facet_id_for_support(support)) is not None
        )
        actual: list[tuple[RelevanceProviderRuntimeFacet, RelevanceProviderRouteSupport, str]] = []
        for facet in facets:
            if type(facet) is not RelevanceProjectionWorkerRuntimeFacet:
                failures.setdefault(plugin_id, "relevance projection worker facet is malformed")
                continue
            if facet.provider_plugin_id != plugin_id or not any(
                facet.provider_runtime_facet is candidate for candidate in provider_facets
            ):
                failures.setdefault(
                    plugin_id,
                    "relevance projection worker has no exact provider runtime facet",
                )
                continue
            if not any(
                facet.route_support is support
                for support in facet.provider_runtime_facet.route_supports
            ):
                failures.setdefault(
                    plugin_id,
                    "relevance projection worker route escaped provider-facet custody",
                )
                continue
            actual.append(
                (
                    facet.provider_runtime_facet,
                    facet.route_support,
                    facet.worker_facet_id,
                )
            )
        if not _same_worker_route_set(actual, expected):
            failures.setdefault(
                plugin_id,
                "relevance projection worker facets must exactly cover maintained routes",
            )
    return failures


def published_relevance_projection_worker_runtime_facets(
    contributions: Iterable[Any],
) -> tuple[RelevanceProjectionWorkerRuntimeFacet, ...]:
    return tuple(
        sorted(
            (
                facet
                for contribution in contributions
                for facet in contribution.relevance_projection_worker_runtime_facets
            ),
            key=lambda facet: (
                facet.provider_id,
                facet.worker_facet_id,
                _route_support_sort_key(facet.route_support),
            ),
        )
    )


def _required_worker_keys(
    relevance_declarations: Iterable[RelevanceProviderRuntimeDeclaration],
) -> frozenset[tuple[str, str]]:
    return frozenset(
        (declaration.provider_id, worker_facet_id)
        for declaration in relevance_declarations
        if (worker_facet_id := _worker_facet_id_for_support(declaration.support)) is not None
    )


def _worker_facet_id_for_support(
    support: RelevanceProviderRouteSupport,
) -> str | None:
    if support.route_kind is RelevanceRouteKind.HOST_LOCAL_PROJECTION:
        return RELEVANCE_HOST_PROJECTION_WORKER_FACET_ID
    if (
        support.route_kind is RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER
        and support.authority_kind == "plugin_local_provider"
    ):
        return RELEVANCE_PLUGIN_LOCAL_PROJECTION_WORKER_FACET_ID
    return None


def _rematerialize_worker_declaration(
    value: object,
) -> RelevanceProjectionWorkerDeclaration:
    if type(value) is not RelevanceProjectionWorkerDeclaration:
        raise TypeError("relevance projection worker declaration is malformed.")
    exact = RelevanceProjectionWorkerDeclaration(
        provider_id=object.__getattribute__(value, "provider_id"),
        provider_plugin_id=object.__getattribute__(value, "provider_plugin_id"),
        worker_facet_id=object.__getattribute__(value, "worker_facet_id"),
        handler=object.__getattribute__(value, "handler"),
    )
    if exact.handler is not value.handler:
        raise ValueError("relevance projection worker declaration is invalid.")
    return exact


def _validate_worker_handler(handler: RelevanceProjectionWorkerHandler) -> None:
    try:
        accepts_context = provider_handler_accepts_context(handler)
    except TypeError as exc:
        raise TypeError(f"relevance projection worker {exc}") from exc
    if not accepts_context:
        raise TypeError("relevance projection worker handler must accept request and context.")


def _validate_worker_materialization_runtime(
    activated: ActivatedPluginManifest,
    *,
    provider_facets: tuple[RelevanceProviderRuntimeFacet, ...],
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot | None,
    runtime_import_provenance: RuntimeArtifactImportProvenance | None,
) -> None:
    runtime_revision = activated.runtime_artifact_revision
    if runtime_revision is None or not activated.manifest.runtime_artifacts:
        raise RelevanceProjectionWorkerFacetValidationError(
            "relevance projection workers require activated runtime artifacts."
        )
    if type(runtime_artifact_snapshot) is not PluginRuntimeArtifactSnapshot:
        raise RelevanceProjectionWorkerFacetValidationError(
            "relevance projection workers require an exact runtime artifact snapshot."
        )
    if type(runtime_import_provenance) is not RuntimeArtifactImportProvenance:
        raise RelevanceProjectionWorkerFacetValidationError(
            "relevance projection worker artifact provenance is unavailable."
        )
    try:
        snapshot_identity = (
            object.__getattribute__(runtime_artifact_snapshot, "plugin_id"),
            object.__getattribute__(runtime_artifact_snapshot, "runtime_artifact_revision"),
            tuple(
                artifact.path
                for artifact in object.__getattribute__(runtime_artifact_snapshot, "artifacts")
            ),
            tuple(path for path, _content in runtime_artifact_snapshot.contents),
        )
    except (AttributeError, TypeError, ValueError) as exc:
        raise RelevanceProjectionWorkerFacetValidationError(
            "relevance projection worker runtime artifact snapshot is malformed."
        ) from exc
    expected_paths = activated.manifest.runtime_artifacts
    if snapshot_identity != (
        activated.plugin_id,
        runtime_revision,
        expected_paths,
        expected_paths,
    ):
        raise RelevanceProjectionWorkerFacetValidationError(
            "relevance projection worker runtime artifact snapshot does not match activation."
        )
    if len({facet.provider_id for facet in provider_facets}) != len(provider_facets):
        raise RelevanceProjectionWorkerFacetValidationError(
            "relevance projection workers require unique provider runtime facets."
        )
    for facet in provider_facets:
        if type(facet) is not RelevanceProviderRuntimeFacet or (
            facet.provider_plugin_id != activated.plugin_id
            or facet.provider_plugin_version != activated.version
            or facet.activated_manifest_digest != activated.manifest_digest
            or facet.runtime_artifact_revision != runtime_revision
        ):
            raise RelevanceProjectionWorkerFacetValidationError(
                "relevance projection worker provider runtime facet does not match activation."
            )


def _retained_worker_handler(
    handler: RelevanceProjectionWorkerHandler,
    *,
    module_name: str,
    manifest_path: str,
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot,
) -> RelevanceProjectionWorkerHandler:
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


def _same_worker_route_set(
    left: Iterable[tuple[RelevanceProviderRuntimeFacet, RelevanceProviderRouteSupport, str]],
    right: Iterable[tuple[RelevanceProviderRuntimeFacet, RelevanceProviderRouteSupport, str]],
) -> bool:
    left = tuple(left)
    right = tuple(right)
    left_keys = tuple((id(facet), id(support), facet_id) for facet, support, facet_id in left)
    right_keys = tuple((id(facet), id(support), facet_id) for facet, support, facet_id in right)
    return (
        len(left_keys) == len(right_keys)
        and len(set(left_keys)) == len(left_keys)
        and len(set(right_keys)) == len(right_keys)
        and frozenset(left_keys) == frozenset(right_keys)
    )


def _route_support_sort_key(support: RelevanceProviderRouteSupport) -> tuple[object, ...]:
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
    "RELEVANCE_HOST_PROJECTION_WORKER_FACET_ID",
    "RELEVANCE_PLUGIN_LOCAL_PROJECTION_WORKER_FACET_ID",
    "RelevanceProjectionWorkerDeclaration",
    "RelevanceProjectionWorkerFacetValidationError",
    "RelevanceProjectionWorkerRuntimeFacet",
    "materialize_relevance_projection_worker_runtime_facets",
    "published_relevance_projection_worker_runtime_facets",
    "relevance_projection_worker_registration_context",
    "relevance_runtime_registration_context",
    "relevance_projection_worker_runtime_facet_validation_failures_for",
    "typed_relevance_projection_worker_declarations_from_context",
)

"""Exact process-local facets for pure host-projection provider planning."""

from __future__ import annotations

import hashlib
import inspect
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from functools import wraps
from typing import Any, NoReturn, final

from branespace.app.runtime.plugins.artifacts import PluginRuntimeArtifactSnapshot
from branespace.app.runtime.plugins.snapshot_imports import (
    RuntimeArtifactImportProvenance,
    runtime_import_scope,
)
from branespace.app.services.relevance.maintenance.planner_protocol import (
    RelevanceHostProjectionPlannerRequest,
    RelevanceHostProjectionPlannerResponse,
    RelevanceHostProjectionPlannerValidationError,
    RelevanceHostProjectionRankingIncompatible,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions.relevance_declarations import RelevanceRouteKind
from branespace.kernel.domain.relevance.query_v1 import (
    RELEVANCE_QUERY_CAPABILITY_NAME,
    RELEVANCE_QUERY_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    CapabilityRegistrationError,
)
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)

from ..loading.dtos import provider_handler_accepts_context, require_non_empty
from .relevance_projection_worker_facets import RelevanceProjectionWorkerDeclaration
from .relevance_provider_facets import (
    RelevanceProviderRouteSupport,
    RelevanceProviderRuntimeDeclaration,
    RelevanceProviderRuntimeFacet,
)

RELEVANCE_HOST_PROJECTION_PLANNER_FACET_ID = "relevance.projection.host_local.planner.v1"
RELEVANCE_HOST_PROJECTION_ROUTE_SUPPORT_DIGEST_PROTOCOL = (
    "branespace.relevance_host_projection.route_support.v1"
)
_RELEVANCE_HOST_PROJECTION_PLANNER_FACET_GUARD = object()

RelevanceHostProjectionPlannerHandler = Callable[[Any, Any], Any]


class RelevanceHostProjectionPlannerFacetValidationError(ValueError):
    """Raised when a planner cannot be tied to one exact provider route."""


class RelevanceHostProjectionPlannerInvocationError(RuntimeError):
    """Raised when an exact pure planner invocation is unavailable."""


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class RelevanceHostProjectionPlannerDeclaration:
    """One dedicated pure planner staged outside generic capabilities."""

    provider_id: str
    provider_plugin_id: str
    handler: RelevanceHostProjectionPlannerHandler

    def __post_init__(self) -> None:
        object.__setattr__(self, "provider_id", require_non_empty("provider_id", self.provider_id))
        object.__setattr__(
            self,
            "provider_plugin_id",
            require_non_empty("provider_plugin_id", self.provider_plugin_id),
        )
        _validate_planner_handler(self.handler)

    def __repr__(self) -> str:
        return "<relevance host-projection planner declaration>"


@final
class RelevanceHostProjectionPlannerContext:
    """Revocable, content-free evidence for one exact planner call."""

    __slots__ = ("__active", "__facet", "__request")

    def __init__(
        self,
        *,
        facet: RelevanceHostProjectionPlannerRuntimeFacet,
        request: RelevanceHostProjectionPlannerRequest,
        _guard: object,
    ) -> None:
        if _guard is not _RELEVANCE_HOST_PROJECTION_PLANNER_FACET_GUARD:
            raise TypeError("relevance planner contexts are host-minted.")
        object.__setattr__(self, "_RelevanceHostProjectionPlannerContext__facet", facet)
        object.__setattr__(self, "_RelevanceHostProjectionPlannerContext__request", request)
        object.__setattr__(self, "_RelevanceHostProjectionPlannerContext__active", True)

    @property
    def facet_id(self) -> str:
        self._require_active()
        return RELEVANCE_HOST_PROJECTION_PLANNER_FACET_ID

    @property
    def phase(self) -> str:
        request = self._require_active()
        return request.phase.value

    @property
    def request_digest(self) -> str:
        return self._require_active().digest

    @property
    def planning_key_digest(self) -> str:
        return self._require_active().planning_key_digest

    @property
    def retained_vector_space_digest(self) -> str | None:
        return self._require_active().retained_vector_space_digest

    @property
    def provider_id(self) -> str:
        self._require_active()
        return self.__facet.provider_id

    @property
    def provider_plugin_id(self) -> str:
        self._require_active()
        return self.__facet.provider_plugin_id

    @property
    def provider_plugin_version(self) -> str:
        self._require_active()
        return self.__facet.provider_plugin_version

    @property
    def activated_manifest_digest(self) -> str:
        self._require_active()
        return self.__facet.activated_manifest_digest

    @property
    def runtime_artifact_revision(self) -> str:
        self._require_active()
        return self.__facet.runtime_artifact_revision

    @property
    def provider_artifact_digest(self) -> str:
        self._require_active()
        return self.__facet.provider_artifact_digest

    @property
    def route_support_digest(self) -> str:
        self._require_active()
        return self.__facet.route_support_digest

    @property
    def route_support(self) -> Mapping[str, Any]:
        self._require_active()
        return relevance_provider_route_support_payload(self.__facet.route_support)

    def _require_active(self) -> RelevanceHostProjectionPlannerRequest:
        if not self.__active:
            raise RelevanceHostProjectionPlannerInvocationError(
                "relevance planner context is no longer active."
            )
        return self.__request

    def _revoke(self, *, _guard: object) -> None:
        if _guard is not _RELEVANCE_HOST_PROJECTION_PLANNER_FACET_GUARD:
            raise TypeError("relevance planner contexts are host-revoked.")
        object.__setattr__(self, "_RelevanceHostProjectionPlannerContext__active", False)

    def __repr__(self) -> str:
        return "<relevance host-projection planner context>"

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError("relevance planner contexts are immutable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("relevance planner contexts are process-local.")


@final
class RelevanceHostProjectionPlannerRuntimeFacet:
    """Host-minted pure planner under one exact host-local route support."""

    __slots__ = ("_handler", "_provider_runtime_facet", "_route_support")

    def __init__(
        self,
        *,
        provider_runtime_facet: RelevanceProviderRuntimeFacet,
        route_support: RelevanceProviderRouteSupport,
        handler: RelevanceHostProjectionPlannerHandler,
        _guard: object,
    ) -> None:
        if _guard is not _RELEVANCE_HOST_PROJECTION_PLANNER_FACET_GUARD:
            raise TypeError("relevance host-projection planner facets are host-minted.")
        if type(provider_runtime_facet) is not RelevanceProviderRuntimeFacet:
            raise TypeError("relevance planner provider facet is malformed.")
        if type(route_support) is not RelevanceProviderRouteSupport or not any(
            route_support is support for support in provider_runtime_facet.route_supports
        ):
            raise RelevanceHostProjectionPlannerFacetValidationError(
                "relevance planner route escaped provider-facet custody."
            )
        if route_support.route_kind is not RelevanceRouteKind.HOST_LOCAL_PROJECTION:
            raise RelevanceHostProjectionPlannerFacetValidationError(
                "relevance planner requires a host-local projection route."
            )
        _validate_planner_handler(handler)
        object.__setattr__(self, "_provider_runtime_facet", provider_runtime_facet)
        object.__setattr__(self, "_route_support", route_support)
        object.__setattr__(self, "_handler", handler)

    @property
    def facet_id(self) -> str:
        return RELEVANCE_HOST_PROJECTION_PLANNER_FACET_ID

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
    def route_support_digest(self) -> str:
        return relevance_provider_route_support_digest(self.route_support)

    def invoke(
        self,
        request: RelevanceHostProjectionPlannerRequest,
    ) -> RelevanceHostProjectionPlannerResponse:
        """Invoke, revoke, rematerialize, and validate one pure planner phase."""

        if type(request) is not RelevanceHostProjectionPlannerRequest:
            raise RelevanceHostProjectionPlannerFacetValidationError(
                "relevance planner request is malformed."
            )
        self._require_request_custody(request)
        context = RelevanceHostProjectionPlannerContext(
            facet=self,
            request=request,
            _guard=_RELEVANCE_HOST_PROJECTION_PLANNER_FACET_GUARD,
        )
        try:
            raw_response = self._handler(request.payload, context)
        except Exception as exc:
            raise RelevanceHostProjectionPlannerInvocationError(
                "relevance host-projection planning is unavailable."
            ) from exc
        finally:
            context._revoke(_guard=_RELEVANCE_HOST_PROJECTION_PLANNER_FACET_GUARD)
        try:
            awaitable = inspect.isawaitable(raw_response)
            if awaitable:
                if inspect.iscoroutine(raw_response):
                    raw_response.close()
            else:
                response = RelevanceHostProjectionPlannerResponse.from_payload(raw_response)
        except Exception as exc:
            # Mapping/scalar callbacks still belong to the provider. Their
            # exceptions cannot manufacture the host's positive recipe verdict.
            raise RelevanceHostProjectionPlannerFacetValidationError(
                "relevance planner response is invalid."
            ) from exc
        if awaitable:
            raise RelevanceHostProjectionPlannerFacetValidationError(
                "relevance planner handler must complete synchronously."
            )
        try:
            return response.validate_for(request)
        except RelevanceHostProjectionRankingIncompatible:
            # Only this host validation result proves a changed recipe. The
            # handler's exceptions above always remain invocation failures.
            raise
        except (TypeError, ValueError, RelevanceHostProjectionPlannerValidationError) as exc:
            raise RelevanceHostProjectionPlannerFacetValidationError(
                "relevance planner response is invalid."
            ) from exc

    def _require_request_custody(
        self,
        request: RelevanceHostProjectionPlannerRequest,
    ) -> None:
        if (
            request.provider_id != self.provider_id
            or request.provider_plugin_id != self.provider_plugin_id
            or request.provider_plugin_version != self.provider_plugin_version
            or request.activated_manifest_digest != self.activated_manifest_digest
            or request.runtime_artifact_revision != self.runtime_artifact_revision
            or request.provider_artifact_digest != self.provider_artifact_digest
            or request.route_support_digest != self.route_support_digest
        ):
            raise RelevanceHostProjectionPlannerFacetValidationError(
                "relevance planner request escaped exact provider-route custody."
            )

    def __repr__(self) -> str:
        return "<relevance host-projection planner runtime facet>"

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError("relevance host-projection planner facets are immutable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("relevance host-projection planner facets are process-local.")


def relevance_projection_planner_registration_context(context_type: type[Any]) -> type[Any]:
    """Attach only the exact host-local pure-planner declaration operation."""

    context_type.relevance_host_projection_planner_declarations = property(
        _registered_planner_declarations
    )
    context_type.declare_relevance_host_projection_planner = (
        declare_relevance_host_projection_planner
    )
    return context_type


def _registered_planner_declarations(
    context: Any,
) -> tuple[RelevanceHostProjectionPlannerDeclaration, ...]:
    return tuple(getattr(context, "_relevance_host_projection_planner_declarations", ()))


def declare_relevance_host_projection_planner(
    context: Any,
    *,
    provider_id: str,
    handler: RelevanceHostProjectionPlannerHandler,
) -> None:
    try:
        declaration = RelevanceHostProjectionPlannerDeclaration(
            provider_id=provider_id,
            provider_plugin_id=context.plugin_id,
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
            "relevance planner requires one exact high-risk relevance provider."
        )
    if not any(
        item.provider_id == declaration.provider_id
        and item.support.route_kind is RelevanceRouteKind.HOST_LOCAL_PROJECTION
        for item in context.relevance_provider_runtime_declarations
    ):
        raise CapabilityRegistrationError(
            "relevance planner requires an existing host-local projection route."
        )
    query_handlers = tuple(
        item.handler
        for item in context._provider_handlers
        if item.provider_id == declaration.provider_id
        and item.provider_plugin_id == declaration.provider_plugin_id
        and item.capability_name == RELEVANCE_QUERY_CAPABILITY_NAME
    )
    if len(query_handlers) != 1 or declaration.handler is query_handlers[0]:
        raise CapabilityRegistrationError(
            "relevance planning requires a dedicated non-query handler."
        )
    existing = getattr(context, "_relevance_host_projection_planner_declarations", None)
    if existing is None:
        existing = []
        object.__setattr__(
            context,
            "_relevance_host_projection_planner_declarations",
            existing,
        )
    if any(item.provider_id == declaration.provider_id for item in existing):
        raise CapabilityRegistrationError(
            "relevance host-projection planner is already declared for this provider."
        )
    existing.append(declaration)


def typed_relevance_host_projection_planner_declarations_from_context(
    context: Any,
    *,
    relevance_declarations: Iterable[RelevanceProviderRuntimeDeclaration],
    worker_declarations: Iterable[RelevanceProjectionWorkerDeclaration],
) -> tuple[tuple[RelevanceHostProjectionPlannerDeclaration, ...], str | None]:
    try:
        values = context.relevance_host_projection_planner_declarations
        provider_values = context.provider_descriptors
        context_plugin_id = context.plugin_id
    except AttributeError, TypeError, ValueError:
        return (), "relevance host-projection planner declarations are malformed"
    if type(values) is not tuple or type(provider_values) is not tuple:
        return (), "relevance host-projection planner declarations are malformed"
    required_provider_ids = frozenset(
        declaration.provider_id
        for declaration in relevance_declarations
        if declaration.support.route_kind is RelevanceRouteKind.HOST_LOCAL_PROJECTION
    )
    if len(values) > len(required_provider_ids):
        return (), "relevance host-projection planner declarations exceed the provider bound"
    normalized: list[RelevanceHostProjectionPlannerDeclaration] = []
    try:
        normalized = [_rematerialize_planner_declaration(value) for value in values]
    except AttributeError, TypeError, ValueError:
        return (), "relevance host-projection planner declarations are malformed"
    provider_ids = tuple(item.provider_id for item in normalized)
    if (
        len(set(provider_ids)) != len(provider_ids)
        or frozenset(provider_ids) != required_provider_ids
    ):
        return (), "relevance host-projection planners must exactly cover host-local providers"
    relevance_provider_ids = frozenset(
        provider.provider_id
        for provider in provider_values
        if type(provider) is ActiveCapabilityProviderDescriptor
        and provider.provider_plugin_id == context_plugin_id
        and provider.capability_name == RELEVANCE_QUERY_CAPABILITY_NAME
        and provider.risk_class is RELEVANCE_QUERY_REQUIRED_RISK_CLASS
    )
    worker_handlers = tuple(worker.handler for worker in worker_declarations)
    for declaration in normalized:
        if (
            declaration.provider_plugin_id != context_plugin_id
            or declaration.provider_id not in relevance_provider_ids
            or any(declaration.handler is handler for handler in worker_handlers)
        ):
            return (), "relevance host-projection planner has no dedicated exact provider"
    return tuple(normalized), None


def materialize_relevance_host_projection_planner_runtime_facets(
    activated: ActivatedPluginManifest,
    *,
    provider_facets: Iterable[RelevanceProviderRuntimeFacet],
    declarations: Iterable[RelevanceHostProjectionPlannerDeclaration],
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot | None,
    runtime_import_provenance: RuntimeArtifactImportProvenance | None,
    entrypoint_module_name: str,
    runtime_manifest_path: str,
) -> tuple[RelevanceHostProjectionPlannerRuntimeFacet, ...]:
    provider_facets = tuple(provider_facets)
    declarations = tuple(declarations)
    required_routes = tuple(
        (facet, support)
        for facet in provider_facets
        for support in facet.route_supports
        if support.route_kind is RelevanceRouteKind.HOST_LOCAL_PROJECTION
    )
    if not required_routes and not declarations:
        return ()
    _validate_planner_materialization_runtime(
        activated,
        provider_facets=provider_facets,
        runtime_artifact_snapshot=runtime_artifact_snapshot,
        runtime_import_provenance=runtime_import_provenance,
    )
    assert runtime_import_provenance is not None
    assert runtime_artifact_snapshot is not None
    declarations_by_provider: dict[str, RelevanceHostProjectionPlannerDeclaration] = {}
    for declaration in declarations:
        exact = _rematerialize_planner_declaration(declaration)
        if exact.provider_id in declarations_by_provider:
            raise RelevanceHostProjectionPlannerFacetValidationError(
                "relevance host-projection planner declarations must be unique."
            )
        declarations_by_provider[exact.provider_id] = exact
    required_provider_ids = frozenset(facet.provider_id for facet, _support in required_routes)
    if frozenset(declarations_by_provider) != required_provider_ids:
        raise RelevanceHostProjectionPlannerFacetValidationError(
            "relevance host-projection planners must exactly cover host-local providers."
        )
    retained_handlers: dict[str, RelevanceHostProjectionPlannerHandler] = {}
    for provider_id, declaration in declarations_by_provider.items():
        provider_facet = next(
            (facet for facet in provider_facets if facet.provider_id == provider_id),
            None,
        )
        if provider_facet is None or declaration.provider_plugin_id != activated.plugin_id:
            raise RelevanceHostProjectionPlannerFacetValidationError(
                "relevance planner has no exact provider runtime facet."
            )
        origin_path = runtime_import_provenance.artifact_path_for_callable(declaration.handler)
        if origin_path is None or origin_path not in provider_facet.artifact_paths:
            raise RelevanceHostProjectionPlannerFacetValidationError(
                "relevance planner must originate from its provider artifact subset."
            )
        retained_handlers[provider_id] = _retained_planner_handler(
            declaration.handler,
            module_name=entrypoint_module_name,
            manifest_path=runtime_manifest_path,
            runtime_artifact_snapshot=runtime_artifact_snapshot,
        )
    return tuple(
        RelevanceHostProjectionPlannerRuntimeFacet(
            provider_runtime_facet=provider_facet,
            route_support=support,
            handler=retained_handlers[provider_facet.provider_id],
            _guard=_RELEVANCE_HOST_PROJECTION_PLANNER_FACET_GUARD,
        )
        for provider_facet, support in sorted(
            required_routes,
            key=lambda item: (item[0].provider_id, _route_support_sort_key(item[1])),
        )
    )


def relevance_host_projection_planner_runtime_facet_validation_failures_for(
    contributions: Iterable[Any],
) -> dict[str, str]:
    """Require each planner facet to remain with its exact load result and route."""

    failures: dict[str, str] = {}
    for contribution in contributions:
        plugin_id = contribution.plugin_result.plugin_id
        facets = contribution.relevance_host_projection_planner_runtime_facets
        load_facets = contribution.plugin_result.relevance_host_projection_planner_runtime_facets
        if not _same_object_tuple(facets, load_facets):
            failures.setdefault(
                plugin_id,
                "relevance planner facets escaped exact load-result custody",
            )
            continue
        provider_facets = contribution.relevance_provider_runtime_facets
        if type(provider_facets) is not tuple:
            failures.setdefault(plugin_id, "relevance provider runtime facets are malformed")
            continue
        expected = tuple(
            (provider_facet, support)
            for provider_facet in provider_facets
            if type(provider_facet) is RelevanceProviderRuntimeFacet
            for support in provider_facet.route_supports
            if support.route_kind is RelevanceRouteKind.HOST_LOCAL_PROJECTION
        )
        actual: list[tuple[RelevanceProviderRuntimeFacet, RelevanceProviderRouteSupport]] = []
        for facet in facets:
            if type(facet) is not RelevanceHostProjectionPlannerRuntimeFacet:
                failures.setdefault(plugin_id, "relevance planner facet is malformed")
                continue
            if facet.provider_plugin_id != plugin_id or not any(
                facet.provider_runtime_facet is candidate for candidate in provider_facets
            ):
                failures.setdefault(
                    plugin_id,
                    "relevance planner has no exact provider runtime facet",
                )
                continue
            if not any(
                facet.route_support is support
                for support in facet.provider_runtime_facet.route_supports
            ):
                failures.setdefault(
                    plugin_id,
                    "relevance planner route escaped provider-facet custody",
                )
                continue
            actual.append((facet.provider_runtime_facet, facet.route_support))
        if not _same_route_set(actual, expected):
            failures.setdefault(
                plugin_id,
                "relevance planner facets must exactly cover host-local routes",
            )
    return failures


def relevance_provider_route_support_payload(
    support: RelevanceProviderRouteSupport,
) -> Mapping[str, Any]:
    if type(support) is not RelevanceProviderRouteSupport:
        raise RelevanceHostProjectionPlannerFacetValidationError(
            "relevance planner route support is malformed."
        )
    return freeze_json_like(
        {
            "authority_kind": support.authority_kind,
            "route_kind": support.route_kind.value,
            "query_mode": support.query_mode.value,
            "provider_class": support.provider_class,
            "connection_type_id": support.connection_type_id,
            "destination_id": support.destination_id,
            "data_egress_class": support.data_egress_class,
            "host_vector_space_digests": list(support.host_vector_space_digests),
        }
    )


def relevance_provider_route_support_digest(
    support: RelevanceProviderRouteSupport,
) -> str:
    payload = {
        "protocol": RELEVANCE_HOST_PROJECTION_ROUTE_SUPPORT_DIGEST_PROTOCOL,
        "support": relevance_provider_route_support_payload(support),
    }
    return "sha256:" + hashlib.sha256(canonical_json_bytes(payload)).hexdigest()


def _rematerialize_planner_declaration(
    value: object,
) -> RelevanceHostProjectionPlannerDeclaration:
    if type(value) is not RelevanceHostProjectionPlannerDeclaration:
        raise TypeError("relevance planner declaration is malformed.")
    exact = RelevanceHostProjectionPlannerDeclaration(
        provider_id=object.__getattribute__(value, "provider_id"),
        provider_plugin_id=object.__getattribute__(value, "provider_plugin_id"),
        handler=object.__getattribute__(value, "handler"),
    )
    if exact.handler is not value.handler:
        raise ValueError("relevance planner declaration is invalid.")
    return exact


def _validate_planner_handler(handler: RelevanceHostProjectionPlannerHandler) -> None:
    try:
        accepts_context = provider_handler_accepts_context(handler)
    except TypeError as exc:
        raise TypeError(f"relevance host-projection planner {exc}") from exc
    if (
        not accepts_context
        or inspect.iscoroutinefunction(handler)
        or inspect.iscoroutinefunction(vars(type(handler)).get("__call__"))
    ):
        raise TypeError(
            "relevance host-projection planner handler must synchronously accept request "
            "and context."
        )


def _validate_planner_materialization_runtime(
    activated: ActivatedPluginManifest,
    *,
    provider_facets: tuple[RelevanceProviderRuntimeFacet, ...],
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot | None,
    runtime_import_provenance: RuntimeArtifactImportProvenance | None,
) -> None:
    runtime_revision = activated.runtime_artifact_revision
    if runtime_revision is None or not activated.manifest.runtime_artifacts:
        raise RelevanceHostProjectionPlannerFacetValidationError(
            "relevance planners require activated runtime artifacts."
        )
    if type(runtime_artifact_snapshot) is not PluginRuntimeArtifactSnapshot:
        raise RelevanceHostProjectionPlannerFacetValidationError(
            "relevance planners require an exact runtime artifact snapshot."
        )
    if type(runtime_import_provenance) is not RuntimeArtifactImportProvenance:
        raise RelevanceHostProjectionPlannerFacetValidationError(
            "relevance planner artifact provenance is unavailable."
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
        raise RelevanceHostProjectionPlannerFacetValidationError(
            "relevance planner runtime artifact snapshot is malformed."
        ) from exc
    expected_paths = activated.manifest.runtime_artifacts
    if snapshot_identity != (
        activated.plugin_id,
        runtime_revision,
        expected_paths,
        expected_paths,
    ):
        raise RelevanceHostProjectionPlannerFacetValidationError(
            "relevance planner runtime artifact snapshot does not match activation."
        )
    if len({facet.provider_id for facet in provider_facets}) != len(provider_facets):
        raise RelevanceHostProjectionPlannerFacetValidationError(
            "relevance planners require unique provider runtime facets."
        )
    for facet in provider_facets:
        if type(facet) is not RelevanceProviderRuntimeFacet or (
            facet.provider_plugin_id != activated.plugin_id
            or facet.provider_plugin_version != activated.version
            or facet.activated_manifest_digest != activated.manifest_digest
            or facet.runtime_artifact_revision != runtime_revision
        ):
            raise RelevanceHostProjectionPlannerFacetValidationError(
                "relevance planner provider runtime facet does not match activation."
            )


def _retained_planner_handler(
    handler: RelevanceHostProjectionPlannerHandler,
    *,
    module_name: str,
    manifest_path: str,
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot,
) -> RelevanceHostProjectionPlannerHandler:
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


def _route_support_sort_key(
    support: RelevanceProviderRouteSupport,
) -> tuple[object, ...]:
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
    "RELEVANCE_HOST_PROJECTION_PLANNER_FACET_ID",
    "RELEVANCE_HOST_PROJECTION_ROUTE_SUPPORT_DIGEST_PROTOCOL",
    "RelevanceHostProjectionPlannerContext",
    "RelevanceHostProjectionPlannerDeclaration",
    "RelevanceHostProjectionPlannerFacetValidationError",
    "RelevanceHostProjectionPlannerInvocationError",
    "RelevanceHostProjectionPlannerRuntimeFacet",
    "declare_relevance_host_projection_planner",
    "materialize_relevance_host_projection_planner_runtime_facets",
    "relevance_host_projection_planner_runtime_facet_validation_failures_for",
    "relevance_projection_planner_registration_context",
    "relevance_provider_route_support_digest",
    "relevance_provider_route_support_payload",
    "typed_relevance_host_projection_planner_declarations_from_context",
)

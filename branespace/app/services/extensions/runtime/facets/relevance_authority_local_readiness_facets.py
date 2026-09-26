"""Exact app-private readiness facets for authority-local relevance routes."""

from __future__ import annotations

import inspect
import re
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
)

RELEVANCE_AUTHORITY_LOCAL_READINESS_FACET_ID = "relevance.query.authority_local.readiness.v1"
_READINESS_FACET_GUARD = object()
_IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")

RelevanceAuthorityLocalReadinessHandler = Callable[[Any, Any], Any]


class RelevanceAuthorityLocalReadinessFacetValidationError(ValueError):
    """Raised when readiness cannot be tied to one exact authority-local route."""


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class RelevanceAuthorityLocalReadinessDeclaration:
    """One stable corpus coordinate and dedicated readiness callable."""

    provider_id: str
    provider_plugin_id: str
    corpus_id: str
    handler: RelevanceAuthorityLocalReadinessHandler

    def __post_init__(self) -> None:
        object.__setattr__(self, "provider_id", require_non_empty("provider_id", self.provider_id))
        object.__setattr__(
            self,
            "provider_plugin_id",
            require_non_empty("provider_plugin_id", self.provider_plugin_id),
        )
        object.__setattr__(self, "corpus_id", _validate_identifier("corpus_id", self.corpus_id))
        _validate_readiness_handler(self.handler)

    def __repr__(self) -> str:
        return "<relevance authority-local readiness declaration>"


@final
class RelevanceAuthorityLocalReadinessRuntimeFacet:
    """Host-minted readiness callable under one exact provider route support."""

    __slots__ = ("_corpus_id", "_handler", "_provider_runtime_facet", "_route_support")

    def __init__(
        self,
        *,
        provider_runtime_facet: RelevanceProviderRuntimeFacet,
        route_support: RelevanceProviderRouteSupport,
        corpus_id: str,
        handler: RelevanceAuthorityLocalReadinessHandler,
        _guard: object,
    ) -> None:
        if _guard is not _READINESS_FACET_GUARD:
            raise TypeError("relevance readiness facets are host-minted.")
        if type(provider_runtime_facet) is not RelevanceProviderRuntimeFacet:
            raise TypeError("relevance readiness provider facet is malformed.")
        if type(route_support) is not RelevanceProviderRouteSupport or not any(
            route_support is support for support in provider_runtime_facet.route_supports
        ):
            raise RelevanceAuthorityLocalReadinessFacetValidationError(
                "relevance readiness route escaped provider-facet custody."
            )
        if route_support.route_kind is not RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER:
            raise RelevanceAuthorityLocalReadinessFacetValidationError(
                "relevance readiness requires an authority-local route."
            )
        _validate_readiness_handler(handler)
        object.__setattr__(self, "_provider_runtime_facet", provider_runtime_facet)
        object.__setattr__(self, "_route_support", route_support)
        object.__setattr__(self, "_corpus_id", _validate_identifier("corpus_id", corpus_id))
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
    def facet_id(self) -> str:
        return RELEVANCE_AUTHORITY_LOCAL_READINESS_FACET_ID

    @property
    def corpus_id(self) -> str:
        return self._corpus_id

    def invoke(self, request: Any, context: Any) -> Any:
        return self._handler(request, context)

    def __repr__(self) -> str:
        return "<relevance authority-local readiness runtime facet>"

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError("relevance readiness facets are immutable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("relevance readiness facets are process-local.")

    def __copy__(self) -> NoReturn:
        raise TypeError("relevance readiness facets are process-local.")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError("relevance readiness facets are process-local.")


def relevance_authority_local_readiness_registration_context(
    context_type: type[Any],
) -> type[Any]:
    """Attach only the exact authority-local readiness declaration operation."""

    context_type.relevance_authority_local_readiness_declarations = property(
        _registered_readiness_declarations
    )
    context_type.declare_relevance_authority_local_readiness = (
        declare_relevance_authority_local_readiness
    )
    return context_type


def _registered_readiness_declarations(
    context: Any,
) -> tuple[RelevanceAuthorityLocalReadinessDeclaration, ...]:
    return tuple(getattr(context, "_relevance_authority_local_readiness_declarations", ()))


def declare_relevance_authority_local_readiness(
    context: Any,
    *,
    provider_id: str,
    corpus_id: str,
    handler: RelevanceAuthorityLocalReadinessHandler,
) -> None:
    try:
        declaration = RelevanceAuthorityLocalReadinessDeclaration(
            provider_id=provider_id,
            provider_plugin_id=context.plugin_id,
            corpus_id=corpus_id,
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
            "relevance readiness requires one exact high-risk relevance provider."
        )
    route_declarations = tuple(
        item
        for item in context.relevance_provider_runtime_declarations
        if item.provider_id == declaration.provider_id
        and item.support.route_kind is RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER
    )
    if not route_declarations:
        raise CapabilityRegistrationError(
            "relevance readiness requires an existing authority-local route."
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
            "relevance readiness requires a dedicated non-query handler."
        )
    existing = getattr(context, "_relevance_authority_local_readiness_declarations", None)
    if existing is None:
        existing = []
        object.__setattr__(context, "_relevance_authority_local_readiness_declarations", existing)
    if any(item.provider_id == declaration.provider_id for item in existing):
        raise CapabilityRegistrationError(
            "relevance readiness is already declared for this provider."
        )
    existing.append(declaration)


def typed_relevance_authority_local_readiness_declarations_from_context(
    context: Any,
    *,
    relevance_declarations: Iterable[RelevanceProviderRuntimeDeclaration],
) -> tuple[tuple[RelevanceAuthorityLocalReadinessDeclaration, ...], str | None]:
    try:
        values = context.relevance_authority_local_readiness_declarations
        context_plugin_id = context.plugin_id
    except AttributeError, TypeError, ValueError:
        return (), "relevance readiness declarations are malformed"
    if type(values) is not tuple:
        return (), "relevance readiness declarations are malformed"
    normalized: list[RelevanceAuthorityLocalReadinessDeclaration] = []
    for value in values:
        try:
            exact = _rematerialize_readiness_declaration(value)
        except AttributeError, TypeError, ValueError:
            return (), "relevance readiness declarations are malformed"
        if exact.provider_plugin_id != context_plugin_id:
            return (), "relevance readiness plugin id does not match loaded plugin"
        normalized.append(exact)
    provider_ids = tuple(item.provider_id for item in normalized)
    if len(set(provider_ids)) != len(provider_ids):
        return (), "relevance readiness declarations must be unique"
    required_provider_ids = frozenset(
        declaration.provider_id
        for declaration in relevance_declarations
        if declaration.support.route_kind is RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER
    )
    if frozenset(provider_ids) != required_provider_ids:
        return (), "relevance readiness must exactly cover authority-local providers"
    return tuple(normalized), None


def materialize_relevance_authority_local_readiness_runtime_facets(
    activated: ActivatedPluginManifest,
    *,
    provider_facets: Iterable[RelevanceProviderRuntimeFacet],
    declarations: Iterable[RelevanceAuthorityLocalReadinessDeclaration],
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot | None,
    runtime_import_provenance: RuntimeArtifactImportProvenance | None,
    entrypoint_module_name: str,
    runtime_manifest_path: str,
) -> tuple[RelevanceAuthorityLocalReadinessRuntimeFacet, ...]:
    provider_facets = tuple(provider_facets)
    declarations = tuple(declarations)
    required_routes = tuple(
        (facet, support)
        for facet in provider_facets
        for support in facet.route_supports
        if support.route_kind is RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER
    )
    if not required_routes and not declarations:
        return ()
    _validate_materialization_runtime(
        activated,
        provider_facets=provider_facets,
        runtime_artifact_snapshot=runtime_artifact_snapshot,
        runtime_import_provenance=runtime_import_provenance,
    )
    assert runtime_artifact_snapshot is not None
    assert runtime_import_provenance is not None
    by_provider: dict[str, RelevanceAuthorityLocalReadinessDeclaration] = {}
    for declaration in declarations:
        exact = _rematerialize_readiness_declaration(declaration)
        if exact.provider_id in by_provider:
            raise RelevanceAuthorityLocalReadinessFacetValidationError(
                "relevance readiness declarations must be unique."
            )
        by_provider[exact.provider_id] = exact
    required_provider_ids = frozenset(facet.provider_id for facet, _support in required_routes)
    if frozenset(by_provider) != required_provider_ids:
        raise RelevanceAuthorityLocalReadinessFacetValidationError(
            "relevance readiness must exactly cover authority-local providers."
        )

    retained: dict[str, RelevanceAuthorityLocalReadinessHandler] = {}
    for provider_id, declaration in by_provider.items():
        provider_facet = next(
            (facet for facet in provider_facets if facet.provider_id == provider_id),
            None,
        )
        if provider_facet is None or declaration.provider_plugin_id != activated.plugin_id:
            raise RelevanceAuthorityLocalReadinessFacetValidationError(
                "relevance readiness has no exact provider runtime facet."
            )
        origin_path = runtime_import_provenance.artifact_path_for_callable(declaration.handler)
        if origin_path is None or origin_path not in provider_facet.artifact_paths:
            raise RelevanceAuthorityLocalReadinessFacetValidationError(
                "relevance readiness must originate from its provider artifact subset."
            )
        retained[provider_id] = _retained_readiness_handler(
            declaration.handler,
            module_name=entrypoint_module_name,
            manifest_path=runtime_manifest_path,
            runtime_artifact_snapshot=runtime_artifact_snapshot,
        )

    return tuple(
        RelevanceAuthorityLocalReadinessRuntimeFacet(
            provider_runtime_facet=facet,
            route_support=support,
            corpus_id=by_provider[facet.provider_id].corpus_id,
            handler=retained[facet.provider_id],
            _guard=_READINESS_FACET_GUARD,
        )
        for facet, support in sorted(
            required_routes,
            key=lambda item: (item[0].provider_id, _route_support_sort_key(item[1])),
        )
    )


def relevance_authority_local_readiness_runtime_facet_validation_failures_for(
    contributions: Iterable[Any],
) -> dict[str, str]:
    failures: dict[str, str] = {}
    for contribution in contributions:
        plugin_id = contribution.plugin_result.plugin_id
        facets = contribution.relevance_authority_local_readiness_runtime_facets
        load_facets = contribution.plugin_result.relevance_authority_local_readiness_runtime_facets
        if not _same_object_tuple(facets, load_facets):
            failures.setdefault(plugin_id, "relevance readiness escaped exact load-result custody")
            continue
        provider_facets = contribution.relevance_provider_runtime_facets
        expected = tuple(
            (provider_facet, support)
            for provider_facet in provider_facets
            if type(provider_facet) is RelevanceProviderRuntimeFacet
            for support in provider_facet.route_supports
            if support.route_kind is RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER
        )
        actual: list[tuple[RelevanceProviderRuntimeFacet, RelevanceProviderRouteSupport]] = []
        for facet in facets:
            if type(facet) is not RelevanceAuthorityLocalReadinessRuntimeFacet:
                failures.setdefault(plugin_id, "relevance readiness facet is malformed")
                continue
            if facet.provider_plugin_id != plugin_id or not any(
                facet.provider_runtime_facet is candidate for candidate in provider_facets
            ):
                failures.setdefault(plugin_id, "relevance readiness has no exact provider facet")
                continue
            if not any(
                facet.route_support is support
                for support in facet.provider_runtime_facet.route_supports
            ):
                failures.setdefault(plugin_id, "relevance readiness route escaped custody")
                continue
            actual.append((facet.provider_runtime_facet, facet.route_support))
        if not _same_route_set(actual, expected):
            failures.setdefault(
                plugin_id,
                "relevance readiness must exactly cover authority-local routes",
            )
    return failures


def published_relevance_authority_local_readiness_runtime_facets(
    contributions: Iterable[Any],
) -> tuple[RelevanceAuthorityLocalReadinessRuntimeFacet, ...]:
    return tuple(
        sorted(
            (
                facet
                for contribution in contributions
                for facet in contribution.relevance_authority_local_readiness_runtime_facets
            ),
            key=lambda facet: (
                facet.provider_id,
                _route_support_sort_key(facet.route_support),
            ),
        )
    )


def _rematerialize_readiness_declaration(
    value: object,
) -> RelevanceAuthorityLocalReadinessDeclaration:
    if type(value) is not RelevanceAuthorityLocalReadinessDeclaration:
        raise TypeError("relevance readiness declaration is malformed.")
    exact = RelevanceAuthorityLocalReadinessDeclaration(
        provider_id=object.__getattribute__(value, "provider_id"),
        provider_plugin_id=object.__getattribute__(value, "provider_plugin_id"),
        corpus_id=object.__getattribute__(value, "corpus_id"),
        handler=object.__getattribute__(value, "handler"),
    )
    if exact.handler is not value.handler:
        raise ValueError("relevance readiness declaration is invalid.")
    return exact


def _validate_readiness_handler(handler: RelevanceAuthorityLocalReadinessHandler) -> None:
    try:
        accepts_context = provider_handler_accepts_context(handler)
    except TypeError as exc:
        raise TypeError(f"relevance readiness {exc}") from exc
    if not accepts_context:
        raise TypeError("relevance readiness handler must accept request and context.")


def _validate_identifier(field_name: str, value: object) -> str:
    if type(value) is not str or _IDENTIFIER_PATTERN.fullmatch(value) is None:
        raise ValueError(f"{field_name} must be a canonical identifier.")
    return value


def _validate_materialization_runtime(
    activated: ActivatedPluginManifest,
    *,
    provider_facets: tuple[RelevanceProviderRuntimeFacet, ...],
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot | None,
    runtime_import_provenance: RuntimeArtifactImportProvenance | None,
) -> None:
    runtime_revision = activated.runtime_artifact_revision
    if runtime_revision is None or not activated.manifest.runtime_artifacts:
        raise RelevanceAuthorityLocalReadinessFacetValidationError(
            "relevance readiness requires activated runtime artifacts."
        )
    if type(runtime_artifact_snapshot) is not PluginRuntimeArtifactSnapshot:
        raise RelevanceAuthorityLocalReadinessFacetValidationError(
            "relevance readiness requires an exact runtime artifact snapshot."
        )
    if type(runtime_import_provenance) is not RuntimeArtifactImportProvenance:
        raise RelevanceAuthorityLocalReadinessFacetValidationError(
            "relevance readiness artifact provenance is unavailable."
        )
    expected_paths = activated.manifest.runtime_artifacts
    try:
        snapshot_identity = (
            runtime_artifact_snapshot.plugin_id,
            runtime_artifact_snapshot.runtime_artifact_revision,
            tuple(item.path for item in runtime_artifact_snapshot.artifacts),
            tuple(path for path, _content in runtime_artifact_snapshot.contents),
        )
    except (AttributeError, TypeError, ValueError) as exc:
        raise RelevanceAuthorityLocalReadinessFacetValidationError(
            "relevance readiness runtime snapshot is malformed."
        ) from exc
    if snapshot_identity != (
        activated.plugin_id,
        runtime_revision,
        expected_paths,
        expected_paths,
    ):
        raise RelevanceAuthorityLocalReadinessFacetValidationError(
            "relevance readiness runtime snapshot does not match activation."
        )
    if len({facet.provider_id for facet in provider_facets}) != len(provider_facets):
        raise RelevanceAuthorityLocalReadinessFacetValidationError(
            "relevance readiness requires unique provider runtime facets."
        )
    for facet in provider_facets:
        if type(facet) is not RelevanceProviderRuntimeFacet or (
            facet.provider_plugin_id != activated.plugin_id
            or facet.provider_plugin_version != activated.version
            or facet.activated_manifest_digest != activated.manifest_digest
            or facet.runtime_artifact_revision != runtime_revision
        ):
            raise RelevanceAuthorityLocalReadinessFacetValidationError(
                "relevance readiness provider facet does not match activation."
            )


def _retained_readiness_handler(
    handler: RelevanceAuthorityLocalReadinessHandler,
    *,
    module_name: str,
    manifest_path: str,
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot,
) -> RelevanceAuthorityLocalReadinessHandler:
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


def _route_support_sort_key(support: RelevanceProviderRouteSupport) -> tuple[object, ...]:
    return (
        support.authority_kind,
        support.route_kind.value,
        support.query_mode.value,
        support.provider_class,
        "" if support.connection_type_id is None else support.connection_type_id,
        support.destination_id,
        support.data_egress_class,
        support.host_vector_space_digests,
    )


__all__ = (
    "RELEVANCE_AUTHORITY_LOCAL_READINESS_FACET_ID",
    "RelevanceAuthorityLocalReadinessDeclaration",
    "RelevanceAuthorityLocalReadinessFacetValidationError",
    "RelevanceAuthorityLocalReadinessRuntimeFacet",
    "materialize_relevance_authority_local_readiness_runtime_facets",
    "published_relevance_authority_local_readiness_runtime_facets",
    "relevance_authority_local_readiness_registration_context",
    "relevance_authority_local_readiness_runtime_facet_validation_failures_for",
    "typed_relevance_authority_local_readiness_declarations_from_context",
)

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, NoReturn

from branespace.app.services.extensions.domain_records.authority import (
    ResolvedDomainRecordAuthority,
)
from branespace.app.services.extensions.runtime.facets.relevance_provider_facets import (
    RelevanceProviderRouteSupport,
    RelevanceProviderRuntimeFacet,
)
from branespace.app.services.extensions.runtime.loading.dtos import (
    ActivatedPluginManifestDigest,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    ProviderHandlerReference,
)
from branespace.app.services.extensions.runtime.loading.queries import (
    PluginRuntimeLoadingResult,
    _ExactProviderRuntimeRouteSeal,
    _ExactProviderRuntimeRouteUnavailable,
    _require_exact_provider_runtime_route_values,
    _revalidate_exact_provider_runtime_route,
    _seal_exact_provider_runtime_route,
)
from branespace.app.services.extensions.runtime.mounted.mount import MountedPluginRuntime
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityDeclaration,
    DomainRecordAuthorityKind,
    DomainRecordAuthorityModeDeclaration,
)
from branespace.kernel.domain.extensions.relevance_declarations import (
    IMPLICIT_CORE_LOCAL_AUTHORITY_MODE_ID,
    RelevanceQueryMode,
    RelevanceRouteDeclaration,
    RelevanceRouteKind,
    SemanticFacetDeclaration,
    relevance_route_declaration_set_digest,
    relevance_route_manifest_value,
    semantic_facet_declaration_set_digest,
)
from branespace.kernel.domain.models.model_inference_authority import (
    MODEL_INFER_PROVIDER_CLASSES,
    PROVIDER_CLASS_LOCAL_RUNTIME,
)
from branespace.kernel.domain.relevance.query_v1 import (
    RELEVANCE_QUERY_CAPABILITY_NAME,
    RELEVANCE_QUERY_CONTRACT_DIGEST,
    RELEVANCE_QUERY_CONTRACT_ID,
)

from ._route_primitives import (
    RelevanceRouteNoLongerCurrent as RelevanceRouteNoLongerCurrent,
)
from ._route_primitives import (
    RelevanceRouteUnavailable as RelevanceRouteUnavailable,
)
from ._route_primitives import (
    authority_mode_value as _authority_mode_value,
)
from ._route_primitives import (
    canonical_digest as _canonical_digest,
)
from ._route_primitives import (
    digest as _digest,
)
from ._route_primitives import (
    identifier as _identifier,
)
from ._route_primitives import (
    optional_digest as _optional_digest,
)
from ._route_primitives import (
    optional_revision as _optional_revision,
)
from ._route_primitives import (
    provider_value as _provider_value,
)
from ._route_primitives import (
    require_affine_route as _require_affine_route,
)
from ._route_primitives import (
    require_selected_authority_mode as _require_selected_authority_mode,
)
from ._route_primitives import (
    selected_route as _selected_route,
)
from ._route_primitives import (
    version as _version,
)

RELEVANCE_DATASET_COORDINATE_DIGEST_PROTOCOL = "branespace.relevance_dataset_coordinate_digest.v1"
RELEVANCE_OPERATION_ROUTE_DIGEST_PROTOCOL = "branespace.relevance_operation_route_digest.v1"

_RUNTIME_CUSTODY_GUARD = object()


class RelevanceRouteResolutionState(StrEnum):
    NOT_DECLARED = "not_declared"
    NOT_PARTICIPATING = "not_participating"
    RESOLVED = "resolved"


@dataclass(frozen=True, slots=True)
class ActivatedRelevanceSource:
    source_plugin_id: str
    source_plugin_version: str
    source_manifest_digest: str
    source_runtime_artifact_revision: str | None
    activation_lifecycle_revision: int
    semantic_facets: tuple[SemanticFacetDeclaration, ...]
    relevance_routes: tuple[RelevanceRouteDeclaration, ...]
    authority: DomainRecordAuthorityDeclaration | None
    semantic_facet_set_digest: str | None = field(init=False)
    relevance_route_set_digest: str | None = field(init=False)

    def __post_init__(self) -> None:
        _identifier("source_plugin_id", self.source_plugin_id)
        _version("source_plugin_version", self.source_plugin_version)
        _digest("source_manifest_digest", self.source_manifest_digest)
        _optional_digest(
            "source_runtime_artifact_revision",
            self.source_runtime_artifact_revision,
        )
        if (
            type(self.activation_lifecycle_revision) is not int
            or self.activation_lifecycle_revision < 1
        ):
            raise ValueError("activation_lifecycle_revision must be a positive integer.")
        if not isinstance(self.semantic_facets, tuple) or not all(
            type(item) is SemanticFacetDeclaration for item in self.semantic_facets
        ):
            raise ValueError("semantic_facets must be a tuple of declarations.")
        if not isinstance(self.relevance_routes, tuple) or not all(
            type(item) is RelevanceRouteDeclaration for item in self.relevance_routes
        ):
            raise ValueError("relevance_routes must be a tuple of declarations.")
        if self.authority is not None and type(self.authority) is not (
            DomainRecordAuthorityDeclaration
        ):
            raise ValueError("authority must be a domain-record authority declaration.")
        if bool(self.semantic_facets) != bool(self.relevance_routes):
            raise ValueError("semantic facets and relevance routes must be declared together.")
        if not self.semantic_facets:
            object.__setattr__(self, "semantic_facet_set_digest", None)
            object.__setattr__(self, "relevance_route_set_digest", None)
            return

        expected_mode_ids = (
            frozenset(mode.id for mode in self.authority.modes)
            if self.authority is not None
            else frozenset({IMPLICIT_CORE_LOCAL_AUTHORITY_MODE_ID})
        )
        route_mode_ids = tuple(route.authority_mode_id for route in self.relevance_routes)
        if len(set(route_mode_ids)) != len(route_mode_ids) or (
            frozenset(route_mode_ids) != expected_mode_ids
        ):
            raise ValueError("relevance routes must map every authority mode exactly once.")
        object.__setattr__(
            self,
            "semantic_facet_set_digest",
            semantic_facet_declaration_set_digest(
                self.source_plugin_id,
                self.semantic_facets,
            ),
        )
        object.__setattr__(
            self,
            "relevance_route_set_digest",
            relevance_route_declaration_set_digest(
                self.source_plugin_id,
                self.relevance_routes,
                semantic_facets=self.semantic_facets,
                domain_record_authority=self.authority,
            ),
        )


@dataclass(frozen=True, slots=True)
class RelevanceProviderSelection:
    """Host selection intent; availability is proven only by mounted runtime custody."""

    provider_id: str
    query_mode: RelevanceQueryMode
    destination_id: str
    data_egress_class: str
    vector_space_digest: str | None = None

    def __post_init__(self) -> None:
        _identifier("provider_id", self.provider_id)
        _identifier("destination_id", self.destination_id)
        _identifier("data_egress_class", self.data_egress_class)
        try:
            query_mode = (
                self.query_mode
                if type(self.query_mode) is RelevanceQueryMode
                else RelevanceQueryMode(self.query_mode)
            )
        except (TypeError, ValueError) as exc:
            raise ValueError("query_mode must be a relevance query mode.") from exc
        _optional_digest("vector_space_digest", self.vector_space_digest)
        if (query_mode is RelevanceQueryMode.HOST_VECTOR) != (self.vector_space_digest is not None):
            raise ValueError("host_vector selection requires one exact vector space.")
        object.__setattr__(self, "query_mode", query_mode)


@dataclass(frozen=True, slots=True)
class ResolvedRelevanceProviderRoute:
    """Inspectable immutable facts copied from one exact host-minted runtime facet."""

    provider_id: str
    provider_plugin_id: str
    provider_class: str
    provider_plugin_version: str
    provider_manifest_digest: str
    provider_runtime_artifact_revision: str
    provider_runtime_artifact_digest: str
    authority_kind: DomainRecordAuthorityKind
    route_kind: RelevanceRouteKind
    query_mode: RelevanceQueryMode
    connection_type_id: str | None
    destination_id: str
    data_egress_class: str
    vector_space_digest: str | None

    def __post_init__(self) -> None:
        _identifier("provider_id", self.provider_id)
        _identifier("provider_plugin_id", self.provider_plugin_id)
        _identifier("provider_class", self.provider_class)
        if self.provider_class not in MODEL_INFER_PROVIDER_CLASSES:
            raise ValueError("provider_class must identify a supported provider class.")
        _version("provider_plugin_version", self.provider_plugin_version)
        _digest("provider_manifest_digest", self.provider_manifest_digest)
        _digest(
            "provider_runtime_artifact_revision",
            self.provider_runtime_artifact_revision,
        )
        _digest(
            "provider_runtime_artifact_digest",
            self.provider_runtime_artifact_digest,
        )
        if type(self.authority_kind) is not DomainRecordAuthorityKind:
            raise ValueError("authority_kind must be a domain-record authority kind.")
        if type(self.route_kind) is not RelevanceRouteKind or (
            self.route_kind is RelevanceRouteKind.NOT_PARTICIPATING
        ):
            raise ValueError("route_kind must identify a participating relevance route.")
        if (
            self.route_kind is RelevanceRouteKind.HOST_LOCAL_PROJECTION
            or self.authority_kind is DomainRecordAuthorityKind.PLUGIN_LOCAL_PROVIDER
        ) and self.provider_class != PROVIDER_CLASS_LOCAL_RUNTIME:
            raise ValueError("host-local and plugin-local routes require a local_runtime provider.")
        if type(self.query_mode) is not RelevanceQueryMode:
            raise ValueError("query_mode must be a relevance query mode.")
        if self.connection_type_id is not None:
            _identifier("connection_type_id", self.connection_type_id)
        _identifier("destination_id", self.destination_id)
        _identifier("data_egress_class", self.data_egress_class)
        _optional_digest("vector_space_digest", self.vector_space_digest)
        if (self.query_mode is RelevanceQueryMode.HOST_VECTOR) != (
            self.vector_space_digest is not None
        ):
            raise ValueError("host_vector provider routes require one exact vector space.")


class _RelevanceProviderRuntimeCustody:
    """Opaque exact facet, support, mount generation, and provider-route preseal."""

    __slots__ = (
        "facet",
        "facet_index",
        "facets",
        "load_facets",
        "load_facet_index",
        "load_result",
        "mounted_runtime",
        "provider",
        "provider_route_seal",
        "publication",
        "runtime_snapshot",
        "sidecar",
        "snapshot",
        "support",
        "support_index",
        "supports",
    )
    __hash__ = None

    def __init__(
        self,
        *,
        mounted_runtime: MountedPluginRuntime,
        runtime_snapshot: PluginRuntimeLoadingResult,
        facets: tuple[RelevanceProviderRuntimeFacet, ...],
        facet_index: int,
        facet: RelevanceProviderRuntimeFacet,
        load_result: object,
        load_facets: tuple[object, ...],
        load_facet_index: int,
        provider: object,
        sidecar: object,
        supports: tuple[RelevanceProviderRouteSupport, ...],
        support_index: int,
        support: RelevanceProviderRouteSupport,
        provider_route_seal: _ExactProviderRuntimeRouteSeal,
        snapshot: tuple[object, ...],
        _guard: object,
    ) -> None:
        if _guard is not _RUNTIME_CUSTODY_GUARD:
            raise TypeError("relevance provider runtime custody is host-minted.")
        self.mounted_runtime = mounted_runtime
        self.runtime_snapshot = runtime_snapshot
        self.publication = runtime_snapshot._publication_metadata
        self.facets = facets
        self.facet_index = facet_index
        self.facet = facet
        self.load_result = load_result
        self.load_facets = load_facets
        self.load_facet_index = load_facet_index
        self.provider = provider
        self.sidecar = sidecar
        self.supports = supports
        self.support_index = support_index
        self.support = support
        self.provider_route_seal = provider_route_seal
        self.snapshot = snapshot

    def __repr__(self) -> str:
        return "<relevance provider runtime custody>"

    def __setattr__(self, name: str, value: object) -> None:
        if hasattr(self, name):
            raise AttributeError("relevance provider runtime custody is immutable.")
        object.__setattr__(self, name, value)

    def __copy__(self) -> NoReturn:
        raise TypeError("relevance provider runtime custody is process-local.")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError("relevance provider runtime custody is process-local.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("relevance provider runtime custody is process-local.")


@dataclass(frozen=True, slots=True)
class RelevanceDatasetCoordinate:
    """Stable declaration coordinate, deliberately excluding operation currentness.

    This coordinate stops at the authority-mode declaration. Request preparation
    must later join an authorized connection-instance and corpus coordinate; this
    slice does not invent either identity from a settings revision.
    """

    source_plugin_id: str
    semantic_facet_declaration_set_digest: str
    authority_mode: DomainRecordAuthorityModeDeclaration
    relevance_route: RelevanceRouteDeclaration
    digest: str = field(init=False)

    def __post_init__(self) -> None:
        _identifier("source_plugin_id", self.source_plugin_id)
        _digest(
            "semantic_facet_declaration_set_digest",
            self.semantic_facet_declaration_set_digest,
        )
        if type(self.authority_mode) is not DomainRecordAuthorityModeDeclaration:
            raise ValueError("authority_mode must be an authority-mode declaration.")
        if type(self.relevance_route) is not RelevanceRouteDeclaration:
            raise ValueError("relevance_route must be a relevance-route declaration.")
        if self.authority_mode.id != self.relevance_route.authority_mode_id:
            raise ValueError("dataset authority mode and relevance route do not match.")
        payload = {
            "protocol": RELEVANCE_DATASET_COORDINATE_DIGEST_PROTOCOL,
            "source_plugin_id": self.source_plugin_id,
            "semantic_facet_declaration_set_digest": (self.semantic_facet_declaration_set_digest),
            "authority_mode": _authority_mode_value(self.authority_mode),
            "relevance_route": relevance_route_manifest_value(self.relevance_route),
        }
        object.__setattr__(self, "digest", _canonical_digest(payload))


@dataclass(frozen=True, slots=True)
class SealedRelevanceRoute:
    """Currentness seal for route selection, not a provider invocation grant.

    A request builder must still bind authority, connection, corpus, privacy,
    tenant, and grant facts before deriving the public relevance-query route.
    """

    dataset: RelevanceDatasetCoordinate
    source_plugin_version: str
    source_manifest_digest: str
    source_runtime_artifact_revision: str | None
    activation_lifecycle_revision: int
    relevance_route_set_digest: str
    settings_revision: str | None
    provider: ResolvedRelevanceProviderRoute
    _runtime_custody: _RelevanceProviderRuntimeCustody = field(
        repr=False,
        compare=False,
    )
    contract_id: str = RELEVANCE_QUERY_CONTRACT_ID
    contract_digest: str = RELEVANCE_QUERY_CONTRACT_DIGEST
    operation_route_digest: str = field(init=False)

    def __post_init__(self) -> None:
        if type(self.dataset) is not RelevanceDatasetCoordinate:
            raise ValueError("dataset must be a relevance dataset coordinate.")
        _version("source_plugin_version", self.source_plugin_version)
        _digest("source_manifest_digest", self.source_manifest_digest)
        _optional_digest(
            "source_runtime_artifact_revision",
            self.source_runtime_artifact_revision,
        )
        if (
            type(self.activation_lifecycle_revision) is not int
            or self.activation_lifecycle_revision < 1
        ):
            raise ValueError("activation_lifecycle_revision must be a positive integer.")
        _digest("relevance_route_set_digest", self.relevance_route_set_digest)
        _optional_revision("settings_revision", self.settings_revision)
        if type(self.provider) is not ResolvedRelevanceProviderRoute:
            raise ValueError("provider must be an exact resolved relevance provider route.")
        if type(self._runtime_custody) is not _RelevanceProviderRuntimeCustody:
            raise ValueError("provider runtime custody is unavailable.")
        _identifier("contract_id", self.contract_id)
        _digest("contract_digest", self.contract_digest)

        route = self.dataset.relevance_route
        if (
            route.kind is RelevanceRouteKind.NOT_PARTICIPATING
            or self.provider.route_kind is not route.kind
            or self.provider.authority_kind is not self.dataset.authority_mode.kind
        ):
            raise ValueError("provider route does not match the selected dataset.")
        if route.kind is RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER and (
            self.provider.provider_id != route.provider_id
            or self.provider.query_mode is not route.query_mode
            or self.provider.connection_type_id != route.connection_type_id
        ):
            raise ValueError("authority-local provider does not match its declaration.")

        payload = {
            "protocol": RELEVANCE_OPERATION_ROUTE_DIGEST_PROTOCOL,
            "dataset_coordinate_digest": self.dataset.digest,
            "source_release": {
                "plugin_id": self.dataset.source_plugin_id,
                "version": self.source_plugin_version,
                "manifest_digest": self.source_manifest_digest,
                "runtime_artifact_revision": self.source_runtime_artifact_revision,
                "activation_lifecycle_revision": self.activation_lifecycle_revision,
                "relevance_route_set_digest": self.relevance_route_set_digest,
            },
            "settings_revision": self.settings_revision,
            "provider": _provider_value(self.provider),
            "contract": {
                "id": self.contract_id,
                "digest": self.contract_digest,
            },
        }
        object.__setattr__(self, "operation_route_digest", _canonical_digest(payload))


@dataclass(frozen=True, slots=True)
class RelevanceRouteResolution:
    state: RelevanceRouteResolutionState
    dataset: RelevanceDatasetCoordinate | None
    sealed_route: SealedRelevanceRoute | None

    def __post_init__(self) -> None:
        if type(self.state) is not RelevanceRouteResolutionState:
            raise ValueError("state must be a relevance route resolution state.")
        if self.state is RelevanceRouteResolutionState.NOT_DECLARED:
            if self.dataset is not None or self.sealed_route is not None:
                raise ValueError("an undeclared route cannot carry a dataset or seal.")
            return
        if type(self.dataset) is not RelevanceDatasetCoordinate:
            raise ValueError("a declared route must carry its dataset coordinate.")
        if self.state is RelevanceRouteResolutionState.NOT_PARTICIPATING:
            if self.sealed_route is not None:
                raise ValueError("a nonparticipating route cannot carry an operation seal.")
            return
        if (
            type(self.sealed_route) is not SealedRelevanceRoute
            or self.sealed_route.dataset != self.dataset
        ):
            raise ValueError("a resolved route must carry its matching operation seal.")


def resolve_relevance_route(
    *,
    source: ActivatedRelevanceSource,
    selected_authority: ResolvedDomainRecordAuthority | None,
    mounted_runtime: MountedPluginRuntime | None = None,
    provider_selection: RelevanceProviderSelection | None = None,
) -> RelevanceRouteResolution:
    """Resolve exactly one declared route without invoking a provider or falling back."""

    if type(source) is not ActivatedRelevanceSource:
        raise RelevanceRouteUnavailable("The activated relevance source is unavailable.")
    if not source.semantic_facets:
        return RelevanceRouteResolution(
            state=RelevanceRouteResolutionState.NOT_DECLARED,
            dataset=None,
            sealed_route=None,
        )
    if type(selected_authority) is not ResolvedDomainRecordAuthority:
        raise RelevanceRouteUnavailable("The selected relevance authority is unavailable.")
    authority_mode = _require_selected_authority_mode(
        source=source,
        selected=selected_authority,
    )
    relevance_route = _selected_route(source.relevance_routes, authority_mode.id)
    _require_affine_route(authority_mode=authority_mode, route=relevance_route)
    if source.semantic_facet_set_digest is None:
        raise RelevanceRouteUnavailable(
            "The activated semantic-facet declaration digest is unavailable."
        )
    dataset = RelevanceDatasetCoordinate(
        source_plugin_id=source.source_plugin_id,
        semantic_facet_declaration_set_digest=source.semantic_facet_set_digest,
        authority_mode=authority_mode,
        relevance_route=relevance_route,
    )
    if relevance_route.kind is RelevanceRouteKind.NOT_PARTICIPATING:
        if provider_selection is not None:
            raise RelevanceRouteUnavailable(
                "A nonparticipating relevance route cannot select a provider."
            )
        return RelevanceRouteResolution(
            state=RelevanceRouteResolutionState.NOT_PARTICIPATING,
            dataset=dataset,
            sealed_route=None,
        )

    if (
        authority_mode.kind is DomainRecordAuthorityKind.EXTERNAL_PROVIDER
        and selected_authority.settings_revision is None
    ):
        raise RelevanceRouteUnavailable(
            "The external relevance authority settings are unavailable."
        )
    if type(provider_selection) is not RelevanceProviderSelection:
        raise RelevanceRouteUnavailable("The exact relevance provider selection is unavailable.")
    if relevance_route.kind is RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER and (
        provider_selection.provider_id != relevance_route.provider_id
        or provider_selection.query_mode is not relevance_route.query_mode
    ):
        raise RelevanceRouteUnavailable(
            "The selected relevance provider does not match the declared route."
        )

    provider, runtime_custody = _resolve_mounted_provider_route(
        source=source,
        authority_mode=authority_mode,
        route=relevance_route,
        mounted_runtime=mounted_runtime,
        selection=provider_selection,
    )

    if source.relevance_route_set_digest is None:
        raise RelevanceRouteUnavailable(
            "The activated relevance-route declaration digest is unavailable."
        )
    sealed = SealedRelevanceRoute(
        dataset=dataset,
        source_plugin_version=source.source_plugin_version,
        source_manifest_digest=source.source_manifest_digest,
        source_runtime_artifact_revision=source.source_runtime_artifact_revision,
        activation_lifecycle_revision=source.activation_lifecycle_revision,
        relevance_route_set_digest=source.relevance_route_set_digest,
        settings_revision=selected_authority.settings_revision,
        provider=provider,
        _runtime_custody=runtime_custody,
    )
    return RelevanceRouteResolution(
        state=RelevanceRouteResolutionState.RESOLVED,
        dataset=dataset,
        sealed_route=sealed,
    )


def revalidate_relevance_route(
    sealed_route: SealedRelevanceRoute,
    *,
    source: ActivatedRelevanceSource,
    selected_authority: ResolvedDomainRecordAuthority | None,
    mounted_runtime: MountedPluginRuntime | None = None,
) -> None:
    """Fence a sealed route when any declaration or operation fact has drifted."""

    if type(sealed_route) is not SealedRelevanceRoute:
        raise RelevanceRouteNoLongerCurrent("The sealed relevance route is no longer current.")
    try:
        _revalidate_provider_runtime_custody(
            sealed_route._runtime_custody,
            mounted_runtime=mounted_runtime,
        )
        current = resolve_relevance_route(
            source=source,
            selected_authority=selected_authority,
            mounted_runtime=mounted_runtime,
            provider_selection=RelevanceProviderSelection(
                provider_id=sealed_route.provider.provider_id,
                query_mode=sealed_route.provider.query_mode,
                destination_id=sealed_route.provider.destination_id,
                data_egress_class=sealed_route.provider.data_egress_class,
                vector_space_digest=sealed_route.provider.vector_space_digest,
            ),
        )
    except (RelevanceRouteUnavailable, TypeError, ValueError) as exc:
        raise RelevanceRouteNoLongerCurrent(
            "The sealed relevance route is no longer current."
        ) from exc
    if (
        current.state is not RelevanceRouteResolutionState.RESOLVED
        or current.sealed_route is None
        or current.sealed_route.operation_route_digest != sealed_route.operation_route_digest
        or current.sealed_route != sealed_route
    ):
        raise RelevanceRouteNoLongerCurrent("The sealed relevance route is no longer current.")


def _resolve_mounted_provider_route(
    *,
    source: ActivatedRelevanceSource,
    authority_mode: DomainRecordAuthorityModeDeclaration,
    route: RelevanceRouteDeclaration,
    mounted_runtime: MountedPluginRuntime | None,
    selection: RelevanceProviderSelection,
) -> tuple[ResolvedRelevanceProviderRoute, _RelevanceProviderRuntimeCustody]:
    if type(mounted_runtime) is not MountedPluginRuntime:
        raise RelevanceRouteUnavailable("The mounted relevance provider runtime is unavailable.")
    try:
        runtime_snapshot = mounted_runtime.loading_result
        if type(runtime_snapshot) is not PluginRuntimeLoadingResult:
            raise TypeError
        facets = object.__getattribute__(
            runtime_snapshot,
            "relevance_provider_runtime_facets",
        )
        if type(facets) is not tuple or not all(
            type(item) is RelevanceProviderRuntimeFacet for item in facets
        ):
            raise TypeError
    except (AttributeError, TypeError, ValueError) as exc:
        raise RelevanceRouteUnavailable(
            "The mounted relevance provider runtime is unavailable."
        ) from exc

    expected_connection_type_id = (
        authority_mode.connection_type_id
        if authority_mode.kind is DomainRecordAuthorityKind.EXTERNAL_PROVIDER
        else None
    )
    matches: list[
        tuple[
            int,
            RelevanceProviderRuntimeFacet,
            tuple[RelevanceProviderRouteSupport, ...],
            int,
            RelevanceProviderRouteSupport,
        ]
    ] = []
    for facet_index, facet in enumerate(facets):
        if facet.provider_id != selection.provider_id:
            continue
        if route.kind is RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER and (
            facet.provider_plugin_id != source.source_plugin_id
            or facet.provider_plugin_version != source.source_plugin_version
            or facet.activated_manifest_digest != source.source_manifest_digest
            or facet.runtime_artifact_revision != source.source_runtime_artifact_revision
        ):
            continue
        supports = facet.route_supports
        if type(supports) is not tuple or not all(
            type(item) is RelevanceProviderRouteSupport for item in supports
        ):
            raise RelevanceRouteUnavailable(
                "The exact relevance provider runtime route is unavailable."
            )
        for support_index, support in enumerate(supports):
            if (
                support.authority_kind == authority_mode.kind.value
                and support.route_kind is route.kind
                and support.query_mode is selection.query_mode
                and support.connection_type_id == expected_connection_type_id
                and support.destination_id == selection.destination_id
                and support.destination_id == facet.provider_id
                and support.data_egress_class == selection.data_egress_class
                and (
                    selection.vector_space_digest is None
                    or selection.vector_space_digest in support.host_vector_space_digests
                )
            ):
                matches.append((facet_index, facet, supports, support_index, support))
    if len(matches) != 1:
        raise RelevanceRouteUnavailable(
            "The exact relevance provider runtime route is unavailable."
        )
    facet_index, facet, supports, support_index, support = matches[0]

    try:
        activation, load_result, load_facets, load_facet_index = _require_facet_runtime_custody(
            runtime_snapshot,
            facet=facet,
        )
        provider_route_seal = _seal_exact_provider_runtime_route(
            runtime_snapshot=runtime_snapshot,
            provider_id=facet.provider.provider_id,
            provider_plugin_id=facet.provider.provider_plugin_id,
            capability_name=facet.provider.capability_name,
            risk_class=facet.provider.risk_class,
            contract_steward_plugin_id=facet.contract_sidecar.steward_plugin_id,
            contract_id=facet.contract_sidecar.contract_id,
            contract_digest=facet.contract_sidecar.contract_digest,
            require_context=True,
        )
        _require_exact_provider_runtime_route_values(
            seal=provider_route_seal,
            provider=facet.provider,
            activation=activation,
            sidecar=facet.contract_sidecar,
        )
    except (
        _ExactProviderRuntimeRouteUnavailable,
        AttributeError,
        IndexError,
        TypeError,
        ValueError,
    ) as exc:
        raise RelevanceRouteUnavailable(
            "The exact relevance provider runtime route is unavailable."
        ) from exc

    resolved = ResolvedRelevanceProviderRoute(
        provider_id=facet.provider_id,
        provider_plugin_id=facet.provider_plugin_id,
        provider_class=facet.provider_class,
        provider_plugin_version=facet.provider_plugin_version,
        provider_manifest_digest=facet.activated_manifest_digest,
        provider_runtime_artifact_revision=facet.runtime_artifact_revision,
        provider_runtime_artifact_digest=facet.provider_artifact_digest,
        authority_kind=authority_mode.kind,
        route_kind=route.kind,
        query_mode=selection.query_mode,
        connection_type_id=support.connection_type_id,
        destination_id=support.destination_id,
        data_egress_class=support.data_egress_class,
        vector_space_digest=selection.vector_space_digest,
    )
    custody = _RelevanceProviderRuntimeCustody(
        mounted_runtime=mounted_runtime,
        runtime_snapshot=runtime_snapshot,
        facets=facets,
        facet_index=facet_index,
        facet=facet,
        load_result=load_result,
        load_facets=load_facets,
        load_facet_index=load_facet_index,
        provider=facet.provider,
        sidecar=facet.contract_sidecar,
        supports=supports,
        support_index=support_index,
        support=support,
        provider_route_seal=provider_route_seal,
        snapshot=_provider_runtime_snapshot(facet, support),
        _guard=_RUNTIME_CUSTODY_GUARD,
    )
    return resolved, custody


def _require_facet_runtime_custody(
    runtime_snapshot: PluginRuntimeLoadingResult,
    *,
    facet: RelevanceProviderRuntimeFacet,
) -> tuple[
    ActivatedPluginManifestDigest,
    PluginRuntimeLoadResult,
    tuple[object, ...],
    int,
]:
    providers = runtime_snapshot.active_capabilities.descriptors_for(
        RELEVANCE_QUERY_CAPABILITY_NAME
    )
    if sum(candidate is facet.provider for candidate in providers) != 1:
        raise ValueError
    activations = object.__getattribute__(runtime_snapshot, "activated_manifest_digests")
    matching_activations = tuple(
        activation
        for activation in activations
        if type(activation) is ActivatedPluginManifestDigest
        and activation.plugin_id == facet.provider_plugin_id
        and activation.manifest_digest == facet.activated_manifest_digest
        and activation.runtime_artifact_revision == facet.runtime_artifact_revision
    )
    if len(matching_activations) != 1:
        raise ValueError
    load_results = object.__getattribute__(runtime_snapshot, "plugin_results")
    matching_load_results = tuple(
        result
        for result in load_results
        if type(result) is PluginRuntimeLoadResult
        and result.plugin_id == facet.provider_plugin_id
        and result.state is PluginRuntimeLoadState.LOADED
    )
    if len(matching_load_results) != 1:
        raise ValueError
    load_result = matching_load_results[0]
    load_facets = object.__getattribute__(load_result, "_relevance_provider_runtime_facets")
    if type(load_facets) is not tuple:
        raise ValueError
    load_facet_indexes = tuple(
        index for index, candidate in enumerate(load_facets) if candidate is facet
    )
    if len(load_facet_indexes) != 1:
        raise ValueError
    sidecars = object.__getattribute__(runtime_snapshot, "provider_contract_sidecars")
    if sum(candidate is facet.contract_sidecar for candidate in sidecars) != 1:
        raise ValueError
    return (
        matching_activations[0],
        load_result,
        load_facets,
        load_facet_indexes[0],
    )


def _provider_runtime_snapshot(
    facet: RelevanceProviderRuntimeFacet,
    support: RelevanceProviderRouteSupport,
) -> tuple[object, ...]:
    provider = facet.provider
    sidecar = facet.contract_sidecar
    return (
        provider.provider_id,
        provider.provider_plugin_id,
        provider.capability_name,
        provider.risk_class,
        facet.provider_class,
        facet.provider_plugin_version,
        facet.activated_manifest_digest,
        facet.runtime_artifact_revision,
        facet.provider_artifact_digest,
        facet.artifact_paths,
        sidecar.provider_id,
        sidecar.provider_plugin_id,
        sidecar.capability_name,
        sidecar.activated_manifest_digest,
        sidecar.runtime_artifact_revision,
        sidecar.steward_plugin_id,
        sidecar.contract_id,
        sidecar.contract_digest,
        support.authority_kind,
        support.route_kind,
        support.query_mode,
        support.provider_class,
        support.connection_type_id,
        support.destination_id,
        support.data_egress_class,
        support.host_vector_space_digests,
    )


def _revalidate_provider_runtime_custody(
    custody: _RelevanceProviderRuntimeCustody,
    *,
    mounted_runtime: MountedPluginRuntime | None,
) -> None:
    try:
        if (
            type(custody) is not _RelevanceProviderRuntimeCustody
            or type(mounted_runtime) is not MountedPluginRuntime
            or mounted_runtime is not custody.mounted_runtime
            or mounted_runtime.loading_result is not custody.runtime_snapshot
            or custody.runtime_snapshot._publication_metadata is not custody.publication
            or object.__getattribute__(
                custody.runtime_snapshot,
                "relevance_provider_runtime_facets",
            )
            is not custody.facets
            or custody.facets[custody.facet_index] is not custody.facet
            or custody.facet.provider is not custody.provider
            or custody.facet.contract_sidecar is not custody.sidecar
            or custody.facet.route_supports is not custody.supports
            or custody.supports[custody.support_index] is not custody.support
            or object.__getattribute__(
                custody.load_result,
                "_relevance_provider_runtime_facets",
            )
            is not custody.load_facets
            or custody.load_facets[custody.load_facet_index] is not custody.facet
            or _provider_runtime_snapshot(custody.facet, custody.support) != custody.snapshot
        ):
            raise ValueError
        _revalidate_exact_provider_runtime_route(
            runtime_snapshot=custody.runtime_snapshot,
            seal=custody.provider_route_seal,
        )
    except (
        _ExactProviderRuntimeRouteUnavailable,
        AttributeError,
        IndexError,
        TypeError,
        ValueError,
    ) as exc:
        raise RelevanceRouteNoLongerCurrent(
            "The sealed relevance provider runtime route is no longer current."
        ) from exc


def _relevance_provider_handler_for_invocation(
    sealed_route: SealedRelevanceRoute,
    *,
    mounted_runtime: MountedPluginRuntime,
) -> ProviderHandlerReference:
    """Return the one exact context handler retained by a current route seal."""

    try:
        if type(sealed_route) is not SealedRelevanceRoute:
            raise ValueError
        custody = object.__getattribute__(sealed_route, "_runtime_custody")
        _revalidate_provider_runtime_custody(
            custody,
            mounted_runtime=mounted_runtime,
        )
        facet = custody.facet
        support = custody.support
        provider = sealed_route.provider
        if (
            type(provider) is not ResolvedRelevanceProviderRoute
            or provider.provider_id != facet.provider_id
            or provider.provider_plugin_id != facet.provider_plugin_id
            or provider.provider_class != facet.provider_class
            or provider.provider_plugin_version != facet.provider_plugin_version
            or provider.provider_manifest_digest != facet.activated_manifest_digest
            or provider.provider_runtime_artifact_revision != facet.runtime_artifact_revision
            or provider.provider_runtime_artifact_digest != facet.provider_artifact_digest
            or provider.authority_kind.value != support.authority_kind
            or provider.route_kind is not support.route_kind
            or provider.query_mode is not support.query_mode
            or provider.connection_type_id != support.connection_type_id
            or provider.destination_id != support.destination_id
            or provider.data_egress_class != support.data_egress_class
            or (
                provider.vector_space_digest is not None
                and provider.vector_space_digest not in support.host_vector_space_digests
            )
        ):
            raise ValueError
        handler = custody.provider_route_seal._handler
        if (
            type(handler) is not ProviderHandlerReference
            or handler.handler is not custody.provider_route_seal._handler_callable
            or handler.accepts_context is not True
        ):
            raise ValueError
        return handler
    except (AttributeError, IndexError, TypeError, ValueError) as exc:
        raise RelevanceRouteNoLongerCurrent(
            "The sealed relevance provider runtime route is no longer current."
        ) from exc


__all__ = (
    "ActivatedRelevanceSource",
    "RELEVANCE_DATASET_COORDINATE_DIGEST_PROTOCOL",
    "RELEVANCE_OPERATION_ROUTE_DIGEST_PROTOCOL",
    "RelevanceDatasetCoordinate",
    "RelevanceProviderSelection",
    "ResolvedRelevanceProviderRoute",
    "RelevanceRouteNoLongerCurrent",
    "RelevanceRouteResolution",
    "RelevanceRouteResolutionState",
    "RelevanceRouteUnavailable",
    "SealedRelevanceRoute",
    "resolve_relevance_route",
    "revalidate_relevance_route",
)

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.services.extensions.domain_records.authority import (
    DomainRecordAuthorityUnavailable,
    ResolvedDomainRecordAuthority,
)
from branespace.app.services.extensions.domain_records.catalog import (
    ActivatedDomainRecordType,
    domain_record_types_from_activated,
    list_activated_domain_record_types,
)
from branespace.app.services.extensions.management.lifecycle.queries import (
    configuration_facts_for_home,
    configuration_facts_for_session,
)
from branespace.app.services.extensions.runtime.facets.relevance_provider_facets import (
    RelevanceProviderRouteSupport,
    RelevanceProviderRuntimeFacet,
)
from branespace.app.services.governance.connections import (
    ConnectionQueryError,
)
from branespace.app.services.governance.connections.lifecycle.queries import (
    resolve_global_default_connection_in_session,
)
from branespace.app.services.relevance.persistence.operations import (
    matching_query_grants,
    query_grant_revision,
    query_storage_read,
    require_retained_query_selection,
)
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityKind,
)
from branespace.kernel.domain.extensions.relevance_declarations import (
    MAX_ACTIVATED_RELEVANCE_CATALOG_BYTES,
    MAX_ACTIVATED_RELEVANCE_SOURCES,
    RelevanceDeclarationValidationError,
    RelevanceQueryMode,
    RelevanceRouteKind,
    activated_relevance_source_catalog_bytes,
    activated_relevance_source_catalog_entry_value,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
)
from branespace.kernel.domain.relevance.query_v1 import (
    RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
    RELEVANCE_QUERY_CAPABILITY_NAME,
    RELEVANCE_QUERY_REQUIRED_RISK_CLASS,
    RelevanceQueryAuthorityScope,
)
from branespace.kernel.domain.substrate.connections import (
    ConnectionRecord,
    ConnectionStatus,
    connection_binding_digest,
)
from branespace.kernel.ports.governance.permissions import ScopedPermissionGrantReadError
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
    currently_activated_plugin_manifests,
)

from ..query.authorization import (
    SPATIAL_RELEVANCE_CALLER_PLUGIN_ID,
    SPATIAL_RELEVANCE_PURPOSE_ID,
    RelevanceAuthorizationRouteInspection,
    RelevanceAuthorizationRouteState,
)
from ..query.coordinator import build_relevance_query_authority_scope_for_caller
from ..runtime.authority_local_readiness import _readiness_facet_for_route
from .canonical import resolve_canonical_source_authority
from .coordinates import (
    RelevanceHostLocalSourceCoordinate,
    RelevanceSourceCoordinateUnavailable,
    RelevanceSourceScopeFacts,
    build_relevance_source_scope_facts,
    resolve_core_local_domain_record_relevance_source_coordinate,
)
from .routes import (
    ActivatedRelevanceSource,
    RelevanceProviderSelection,
    RelevanceRouteResolution,
    RelevanceRouteResolutionState,
    RelevanceRouteUnavailable,
    SealedRelevanceRoute,
    resolve_relevance_route,
)


class RelevanceSourceCatalogUnavailable(RuntimeError):
    """Raised when an exact current activated relevance source cannot be proven."""


class RelevancePreparationUnavailable(RuntimeError):
    """Raised when no trustworthy production preparation result can be formed."""


@dataclass(frozen=True, slots=True, repr=False)
class _ScopeFacts:
    source: RelevanceSourceScopeFacts
    corpus_id: str
    host_source_coordinate: RelevanceHostLocalSourceCoordinate | None = field(
        default=None,
        repr=False,
    )


@dataclass(frozen=True, slots=True, repr=False)
class _DiscoveredRoute:
    source: ActivatedRelevanceSource
    activated_record: ActivatedDomainRecordType | None = field(default=None, repr=False)
    selected_authority: ResolvedDomainRecordAuthority | None = field(
        default=None,
        repr=False,
    )
    resolution: RelevanceRouteResolution | None = field(default=None, repr=False)
    failure_code: str | None = None
    scope_facts: _ScopeFacts | None = field(default=None, repr=False)
    authority_scope: RelevanceQueryAuthorityScope | None = field(default=None, repr=False)
    active_grant: ScopedPermissionGrant | None = field(default=None, repr=False)
    grant_revision: int | None = field(default=None, repr=False)
    grant_read_failed: bool = False


class _ProductionRelevanceRouteDiscoveryMixin:
    """Exact activated route/scope/grant discovery for production preparation."""

    def _discover_routes(
        self, *, resolve_grants: bool, source_plugin_ids: tuple[str, ...] | None = None
    ) -> tuple[_DiscoveredRoute, ...]:
        try:
            require_retained_query_selection(self)
            if getattr(self, "_storage_provider", None) is not None:
                with query_storage_read(self) as storage:
                    routes = self._discover_routes_in_snapshot(
                        resolve_grants=resolve_grants,
                        storage=storage,
                        source_plugin_ids=source_plugin_ids,
                    )
                return routes
            return self._discover_routes_in_snapshot(
                resolve_grants=resolve_grants, source_plugin_ids=source_plugin_ids
            )
        except Exception as exc:
            raise RelevancePreparationUnavailable(
                "activated relevance source catalog is unavailable"
            ) from exc

    def _discover_routes_in_snapshot(self, *, resolve_grants, storage=None, source_plugin_ids=None):
        if storage is None:
            sources = list_activated_relevance_sources(
                app_home=self._app_home, plugin_source_roots=self._plugin_source_roots
            )
            record_types = list_activated_domain_record_types(
                app_home=self._app_home, plugin_source_roots=self._plugin_source_roots
            )
        else:
            # Both catalogs project the same fresh, callback-free activation
            # observation. Keep their global identity/cardinality checks while
            # avoiding a second filesystem scan and lifecycle acquisition.
            runtime = self._mounted_runtime.loading_result_for_host(
                app_home=self._app_home,
                source_roots=self._plugin_source_roots,
            )
            publication = None if runtime is None else runtime._publication_metadata
            # A source edit is a prospective release, not a replacement for the
            # executable generation mounted by this process. Reuse that owner's
            # inert declarations; activation and all scope/grant facts stay fresh.
            if publication is None:
                discovery = discover_source_plugins(self._plugin_source_roots)
                candidates = None
            else:
                if (
                    publication.home != self._app_home
                    or publication.storage_provider is not self._storage_provider
                    or publication.history != self._storage_history
                ):
                    raise RelevanceSourceCatalogUnavailable("Relevance publication owner changed.")
                discovery = None
                candidates = publication.materialize_activation_candidates()
            candidates, records, statuses = read_relevance_catalog_configuration(
                discovery,
                storage.session,
                candidates=candidates,
            )
            activated = currently_activated_plugin_manifests(
                lifecycle_records=records,
                activation_candidates=candidates,
                activation_statuses=statuses,
            )
            sources = relevance_sources_from_activated(activated, statuses)
            record_types = domain_record_types_from_activated(activated)
        records_by_plugin: dict[str, list[ActivatedDomainRecordType]] = {}
        for record in record_types:
            records_by_plugin.setdefault(record.declaring_plugin_id, []).append(record)
        return tuple(
            sorted(
                (
                    self._discover_source_route(
                        source,
                        records=tuple(records_by_plugin.get(source.source_plugin_id, ())),
                        resolve_grants=resolve_grants,
                        storage=storage,
                    )
                    for source in sources
                    if source_plugin_ids is None or source.source_plugin_id in source_plugin_ids
                ),
                key=lambda route: route.source.source_plugin_id,
            )
        )

    def _discover_source_route(
        self,
        source: ActivatedRelevanceSource,
        *,
        records: tuple[ActivatedDomainRecordType, ...],
        resolve_grants: bool,
        storage=None,
    ) -> _DiscoveredRoute:
        if not source.semantic_facets:
            return _DiscoveredRoute(
                source=source,
                resolution=resolve_relevance_route(source=source, selected_authority=None),
            )
        activated = records[0] if records else None
        try:
            selected = resolve_canonical_source_authority(
                app_home=self._app_home,
                source=source,
                records=records,
                storage_session=None if storage is None else storage.session,
            )
        except DomainRecordAuthorityUnavailable, ValueError:
            return _failed_discovery(
                source,
                "relevance.source_authority_unavailable",
                activated=activated,
            )
        declaration = next(
            (
                item
                for item in source.relevance_routes
                if item.authority_mode_id == selected.mode.id
            ),
            None,
        )
        if declaration is None:
            return _failed_discovery(
                source,
                "relevance.route_unavailable",
                activated=activated,
                selected=selected,
            )
        try:
            resolution = resolve_relevance_route(
                source=source,
                selected_authority=selected,
                mounted_runtime=self._mounted_runtime,
                provider_selection=self._provider_selection(
                    source=source,
                    selected=selected,
                    route_kind=declaration.kind,
                    declared_provider_id=declaration.provider_id,
                    declared_query_mode=declaration.query_mode,
                ),
            )
        except RelevanceRouteUnavailable, TypeError, ValueError:
            return _failed_discovery(
                source,
                "relevance.route_unavailable",
                activated=activated,
                selected=selected,
            )
        if resolution.state is not RelevanceRouteResolutionState.RESOLVED:
            return _DiscoveredRoute(
                source=source,
                activated_record=activated,
                selected_authority=selected,
                resolution=resolution,
            )
        sealed = resolution.sealed_route
        assert sealed is not None
        try:
            facts = self._scope_facts(
                source=source,
                selected=selected,
                sealed_route=sealed,
                storage=storage,
            )
            scope = build_relevance_query_authority_scope_for_caller(
                caller_plugin_id=SPATIAL_RELEVANCE_CALLER_PLUGIN_ID,
                purpose_id=SPATIAL_RELEVANCE_PURPOSE_ID,
                sealed_route=sealed,
                query=_scope_query_descriptor(sealed.provider.query_mode),
                authority_binding_digest=facts.source.authority_binding_digest,
                privacy_scope_digest=facts.source.privacy_scope_digest,
                tenant_scope_digest=facts.source.tenant_scope_digest,
                connection_binding_digest=facts.source.connection_binding_digest,
                corpus_id=facts.corpus_id,
            )
        except Exception:
            return _failed_discovery(
                source,
                "relevance.authority_scope_unavailable",
                activated=activated,
                selected=selected,
                resolution=resolution,
            )
        grant = None
        grant_revision = None
        grant_read_failed = False
        if resolve_grants:
            try:
                grant = self._matching_active_grant(scope, storage=storage)
                if grant is not None and storage is not None:
                    grant_revision = query_grant_revision(self, grant, storage=storage)
                    if type(grant_revision) is not int or grant_revision < 1:
                        raise ScopedPermissionGrantReadError("Query grant revision is unavailable.")
            except ScopedPermissionGrantReadError:
                grant_read_failed = True
        return _DiscoveredRoute(
            source=source,
            activated_record=activated,
            selected_authority=selected,
            resolution=resolution,
            scope_facts=facts,
            authority_scope=scope,
            active_grant=grant,
            grant_revision=grant_revision,
            grant_read_failed=grant_read_failed,
        )

    def _provider_selection(
        self,
        *,
        source: ActivatedRelevanceSource,
        selected: ResolvedDomainRecordAuthority,
        route_kind: RelevanceRouteKind,
        declared_provider_id: str | None,
        declared_query_mode: RelevanceQueryMode | None,
    ) -> RelevanceProviderSelection | None:
        if route_kind is RelevanceRouteKind.NOT_PARTICIPATING:
            return None
        candidates: list[tuple[RelevanceProviderRuntimeFacet, RelevanceProviderRouteSupport]] = []
        for facet in self._mounted_runtime.loading_result.relevance_provider_runtime_facets:
            for support in facet.route_supports:
                if (
                    support.authority_kind == selected.mode.kind.value
                    and support.route_kind is route_kind
                    and support.connection_type_id == selected.mode.connection_type_id
                    and (declared_provider_id is None or facet.provider_id == declared_provider_id)
                    and (declared_query_mode is None or support.query_mode is declared_query_mode)
                    and (
                        route_kind is not RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER
                        or facet.provider_plugin_id == source.source_plugin_id
                    )
                ):
                    candidates.append((facet, support))
        if len(candidates) != 1:
            raise ValueError
        facet, support = candidates[0]
        vector_space = None
        if support.query_mode is RelevanceQueryMode.HOST_VECTOR:
            if len(support.host_vector_space_digests) != 1:
                raise ValueError
            vector_space = support.host_vector_space_digests[0]
        return RelevanceProviderSelection(
            provider_id=facet.provider_id,
            query_mode=support.query_mode,
            destination_id=support.destination_id,
            data_egress_class=support.data_egress_class,
            vector_space_digest=vector_space,
        )

    def _scope_facts(
        self,
        *,
        source: ActivatedRelevanceSource,
        selected: ResolvedDomainRecordAuthority,
        sealed_route: SealedRelevanceRoute,
        storage=None,
    ) -> _ScopeFacts:
        if sealed_route.provider.route_kind is RelevanceRouteKind.HOST_LOCAL_PROJECTION:
            coordinate = resolve_core_local_domain_record_relevance_source_coordinate(
                source=source,
                selected_authority=selected,
                sealed_route=sealed_route,
                source_storage=None if storage is None else storage.source,
            )
            return _ScopeFacts(
                source=coordinate.scope_facts,
                corpus_id=coordinate.source_corpus_id,
                host_source_coordinate=coordinate,
            )
        if selected.mode.kind is not DomainRecordAuthorityKind.EXTERNAL_PROVIDER:
            raise RelevanceSourceCoordinateUnavailable(
                "plugin-local authority-local query preparation is unavailable"
            )
        readiness = _readiness_facet_for_route(
            sealed_route,
            mounted_runtime=self._mounted_runtime,
        )
        connection_digest = _selected_connection_binding_digest(
            app_home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            connection_type_id=selected.mode.connection_type_id,
            declaring_plugin_id=source.source_plugin_id,
            storage_session=None if storage is None else storage.session,
        )
        source_authority_id = f"{source.source_plugin_id}/{selected.mode.id}"
        scope = build_relevance_source_scope_facts(
            source=source,
            selected_authority=selected,
            source_authority_id=source_authority_id,
            source_corpus_id=readiness.corpus_id,
            connection_binding_digest=connection_digest,
        )
        return _ScopeFacts(source=scope, corpus_id=readiness.corpus_id)

    def _matching_active_grant(
        self,
        scope: RelevanceQueryAuthorityScope,
        *,
        storage=None,
    ) -> ScopedPermissionGrant | None:
        records = matching_query_grants(
            self,
            storage=storage,
            caller_plugin_id=SPATIAL_RELEVANCE_CALLER_PLUGIN_ID,
            capability_name=RELEVANCE_QUERY_CAPABILITY_NAME,
            risk_class=RELEVANCE_QUERY_REQUIRED_RISK_CLASS,
            authority_scope_schema_id=RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
            authority_scope_digest=scope.digest,
        )
        exact = tuple(record for record in records if record.authority_scope == scope.payload)
        if len(exact) > 1:
            raise ScopedPermissionGrantReadError("scoped relevance grant is ambiguous")
        return None if not exact else exact[0].to_grant()


def list_activated_relevance_sources(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    storage_session=None,
    _activation_candidates=None,
) -> tuple[ActivatedRelevanceSource, ...]:
    source_roots = tuple(Path(root) for root in plugin_source_roots)
    candidates = _activation_candidates
    if candidates is None:
        candidates = discover_activation_manifest_candidates(discover_source_plugins(source_roots))
    if storage_session is None:
        (lifecycle_records, lifecycle_error), (activation_statuses, activation_error) = (
            configuration_facts_for_home(app_home)
        )
    else:
        try:
            lifecycle_records, activation_statuses = configuration_facts_for_session(
                storage_session
            )
            lifecycle_error = activation_error = None
        except Exception:
            raise RelevanceSourceCatalogUnavailable(
                "Activated relevance declarations are temporarily unavailable."
            ) from None
    if lifecycle_error is not None or activation_error is not None:
        raise RelevanceSourceCatalogUnavailable(
            "Activated relevance declarations are temporarily unavailable."
        )
    activated = currently_activated_plugin_manifests(
        lifecycle_records=lifecycle_records,
        activation_candidates=candidates,
        activation_statuses=activation_statuses,
    )
    return relevance_sources_from_activated(activated, activation_statuses)


def read_relevance_catalog_configuration(
    discovery, session, read_configuration=None, *, candidates=None
):
    """Keep all declaring-plugin dependencies required by global catalog checks."""
    candidates = (
        discover_activation_manifest_candidates(discovery) if candidates is None else candidates
    )
    plugin_ids = tuple(
        sorted(
            {
                candidate.plugin_id
                for candidate in candidates
                if candidate.manifest is not None
                and (candidate.manifest.semantic_facets or candidate.manifest.domain_record_types)
            }
        )
    )
    records, statuses = (
        configuration_facts_for_session(session, plugin_ids=plugin_ids)
        if read_configuration is None
        else read_configuration(plugin_ids)
    )
    return candidates, records, statuses


def relevance_sources_from_activated(activated, activation_statuses):
    """Project one checked activation observation without reopening its storage."""

    sources: list[ActivatedRelevanceSource] = []
    for plugin in activated:
        if not plugin.manifest.semantic_facets and not plugin.manifest.domain_record_types:
            continue
        status = activation_statuses.get(plugin.plugin_id)
        if status is None or status.event_sequence < 1:
            raise RelevanceSourceCatalogUnavailable(
                "Activated relevance lifecycle evidence is unavailable."
            )
        sources.append(
            _activated_relevance_source(
                plugin,
                activation_lifecycle_revision=status.event_sequence,
            )
        )
        if len(sources) > MAX_ACTIVATED_RELEVANCE_SOURCES:
            raise RelevanceSourceCatalogUnavailable(
                "Activated relevance source catalog exceeds its source bound."
            )

    ordered = tuple(sorted(sources, key=lambda item: item.source_plugin_id))
    if len({source.source_plugin_id for source in ordered}) != len(ordered):
        raise RelevanceSourceCatalogUnavailable(
            "Activated relevance source ownership is ambiguous."
        )
    try:
        encoded = activated_relevance_source_catalog_bytes(
            [activated_relevance_source_value(source) for source in ordered]
        )
    except RelevanceDeclarationValidationError as exc:
        raise RelevanceSourceCatalogUnavailable(
            "Activated relevance source catalog is invalid."
        ) from exc
    if len(encoded) > MAX_ACTIVATED_RELEVANCE_CATALOG_BYTES:
        raise RelevanceSourceCatalogUnavailable(
            "Activated relevance source catalog exceeds its byte bound."
        )
    return ordered


def resolve_current_activated_relevance_source(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    source_plugin_id: str,
    source_plugin_version: str,
    source_manifest_digest: str,
    source_runtime_artifact_revision: str | None,
    storage_session=None,
    _activation_candidates=None,
) -> ActivatedRelevanceSource:
    matches = tuple(
        source
        for source in list_activated_relevance_sources(
            app_home=app_home,
            storage_session=storage_session,
            plugin_source_roots=plugin_source_roots,
            _activation_candidates=_activation_candidates,
        )
        if source.source_plugin_id == source_plugin_id
        and source.source_plugin_version == source_plugin_version
        and source.source_manifest_digest == source_manifest_digest
        and source.source_runtime_artifact_revision == source_runtime_artifact_revision
    )
    if len(matches) != 1:
        raise RelevanceSourceCatalogUnavailable(
            "The exact current activated relevance source is unavailable."
        )
    return matches[0]


def activated_relevance_source_value(source: ActivatedRelevanceSource) -> dict[str, object]:
    if type(source) is not ActivatedRelevanceSource:
        raise RelevanceSourceCatalogUnavailable("Activated relevance source projection is invalid.")
    try:
        return activated_relevance_source_catalog_entry_value(
            source_plugin_id=source.source_plugin_id,
            source_plugin_version=source.source_plugin_version,
            source_manifest_digest=source.source_manifest_digest,
            source_runtime_artifact_revision=source.source_runtime_artifact_revision,
            activation_lifecycle_revision=source.activation_lifecycle_revision,
            semantic_facets=source.semantic_facets,
            relevance_routes=source.relevance_routes,
            authority=source.authority,
        )
    except RelevanceDeclarationValidationError as exc:
        raise RelevanceSourceCatalogUnavailable(
            "Activated relevance source projection is invalid."
        ) from exc


def _activated_relevance_source(
    plugin: ActivatedPluginManifest,
    *,
    activation_lifecycle_revision: int,
) -> ActivatedRelevanceSource:
    try:
        return ActivatedRelevanceSource(
            source_plugin_id=plugin.plugin_id,
            source_plugin_version=plugin.version,
            source_manifest_digest=plugin.manifest_digest,
            source_runtime_artifact_revision=plugin.runtime_artifact_revision,
            activation_lifecycle_revision=activation_lifecycle_revision,
            semantic_facets=plugin.manifest.semantic_facets,
            relevance_routes=plugin.manifest.relevance_routes,
            authority=plugin.manifest.domain_record_authority,
        )
    except (TypeError, ValueError) as exc:
        raise RelevanceSourceCatalogUnavailable(
            "Activated relevance source declaration is invalid."
        ) from exc


def _authorization_projection(
    discovered: _DiscoveredRoute,
) -> RelevanceAuthorizationRouteInspection:
    if discovered.failure_code is not None:
        dataset = None if discovered.resolution is None else discovered.resolution.dataset
        return RelevanceAuthorizationRouteInspection(
            source_plugin_id=discovered.source.source_plugin_id,
            authority_id=(
                None
                if dataset is None
                else f"{dataset.source_plugin_id}/{dataset.authority_mode.id}"
            ),
            authority_mode_id=None if dataset is None else dataset.authority_mode.id,
            route_kind=None if dataset is None else dataset.relevance_route.kind,
            state=RelevanceAuthorizationRouteState.UNAVAILABLE,
            reason_code=discovered.failure_code,
        )
    resolution = discovered.resolution
    assert resolution is not None
    if resolution.state is RelevanceRouteResolutionState.NOT_DECLARED:
        return RelevanceAuthorizationRouteInspection(
            source_plugin_id=discovered.source.source_plugin_id,
            authority_id=None,
            authority_mode_id=None,
            route_kind=None,
            state=RelevanceAuthorizationRouteState.NOT_DECLARED,
        )
    dataset = resolution.dataset
    assert dataset is not None
    authority_id = f"{dataset.source_plugin_id}/{dataset.authority_mode.id}"
    if resolution.state is RelevanceRouteResolutionState.NOT_PARTICIPATING:
        return RelevanceAuthorizationRouteInspection(
            source_plugin_id=discovered.source.source_plugin_id,
            authority_id=authority_id,
            authority_mode_id=dataset.authority_mode.id,
            route_kind=dataset.relevance_route.kind,
            state=RelevanceAuthorizationRouteState.NOT_PARTICIPATING,
        )
    scope = discovered.authority_scope
    if scope is None:
        return RelevanceAuthorizationRouteInspection(
            source_plugin_id=discovered.source.source_plugin_id,
            authority_id=authority_id,
            authority_mode_id=dataset.authority_mode.id,
            route_kind=dataset.relevance_route.kind,
            state=RelevanceAuthorizationRouteState.UNAVAILABLE,
            reason_code="relevance.authority_scope_unavailable",
        )
    common: dict[str, Any] = {
        "source_plugin_id": discovered.source.source_plugin_id,
        "authority_id": authority_id,
        "authority_mode_id": dataset.authority_mode.id,
        "route_kind": dataset.relevance_route.kind,
        "authority_scope": scope,
        "authority_scope_digest": scope.digest,
        "disclosure_class": scope.disclosure_class,
        "destination_id": scope.payload["destination"]["destination_id"],
        "data_egress_class": scope.payload["destination"]["egress_class"],
    }
    if discovered.grant_read_failed:
        return RelevanceAuthorizationRouteInspection(
            **common,
            state=RelevanceAuthorizationRouteState.UNAVAILABLE,
            reason_code="relevance.grant_store_unavailable",
        )
    if discovered.active_grant is None:
        return RelevanceAuthorizationRouteInspection(
            **common,
            state=RelevanceAuthorizationRouteState.PERMISSION_NEEDED,
        )
    return RelevanceAuthorizationRouteInspection(
        **common,
        state=RelevanceAuthorizationRouteState.AUTHORIZED,
        matching_active_grant=discovered.active_grant,
    )


def _failed_discovery(
    source: ActivatedRelevanceSource,
    failure_code: str,
    *,
    activated: ActivatedDomainRecordType | None = None,
    selected: ResolvedDomainRecordAuthority | None = None,
    resolution: RelevanceRouteResolution | None = None,
) -> _DiscoveredRoute:
    _identifier("failure_code", failure_code)
    return _DiscoveredRoute(
        source=source,
        activated_record=activated,
        selected_authority=selected,
        resolution=resolution,
        failure_code=failure_code,
    )


def _scope_query_descriptor(query_mode: RelevanceQueryMode) -> Mapping[str, Any]:
    if query_mode is RelevanceQueryMode.HOST_VECTOR:
        return {"mode": "host_vector", "modality": "text"}
    return {
        "mode": "authority_query",
        "modality": "text",
        "material_class": "conversation.message_references",
    }


def _selected_connection_binding_digest(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    connection_type_id: str | None,
    declaring_plugin_id: str,
    storage_session=None,
) -> str:
    if connection_type_id is None:
        raise ValueError
    try:
        selected = resolve_global_default_connection_in_session(
            home=app_home,
            plugin_source_roots=plugin_source_roots,
            connection_type_id=connection_type_id,
            storage_session=storage_session,
        )
    except ConnectionQueryError as exc:
        raise ValueError from exc
    item = selected.connection
    if not selected.available or item is None or item.declaring_plugin_id != declaring_plugin_id:
        raise ValueError
    record = ConnectionRecord(
        connection_id=item.connection_id,
        display_name=item.display_name,
        connection_type_id=item.connection_type_id,
        declaring_plugin_id=item.declaring_plugin_id,
        connection_type_digest=item.connection_type_digest,
        status=ConnectionStatus(item.status),
        settings=item.settings,
        secret_refs=item.secret_refs,
        created_at=item.created_at,
        updated_at=item.updated_at,
        disabled_at=item.disabled_at,
        deleted_at=item.deleted_at,
    )
    if storage_session is not None:
        current, _ = storage_session.connections.get_active_with_event_revision(
            record.connection_id
        )
        if current != record:
            raise ValueError("Relevance connection provenance is unavailable.")
    return connection_binding_digest(record)


_IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")


def _identifier(field_name: str, value: object) -> str:
    if type(value) is not str or _IDENTIFIER_PATTERN.fullmatch(value) is None:
        raise ValueError(f"{field_name} is invalid")
    return value


__all__ = (
    "MAX_ACTIVATED_RELEVANCE_CATALOG_BYTES",
    "MAX_ACTIVATED_RELEVANCE_SOURCES",
    "RelevancePreparationUnavailable",
    "RelevanceSourceCatalogUnavailable",
    "activated_relevance_source_value",
    "list_activated_relevance_sources",
    "resolve_current_activated_relevance_source",
)

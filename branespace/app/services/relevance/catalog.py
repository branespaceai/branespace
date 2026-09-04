from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from branespace.app.runtime.plugin_sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.services.connections import (
    ConnectionQueryError,
    resolve_global_default_connection,
)
from branespace.app.services.domain_records.authority import (
    DomainRecordAuthorityUnavailable,
    ResolvedDomainRecordAuthority,
    resolve_domain_record_authority,
)
from branespace.app.services.domain_records.catalog import (
    ActivatedDomainRecordType,
    DomainRecordCatalogUnavailable,
    list_activated_domain_record_types,
)
from branespace.app.services.plugin_management.lifecycle.queries import (
    activation_statuses_for_home,
    lifecycle_records_for_home,
)
from branespace.app.services.plugin_runtime.relevance_provider_facets import (
    RelevanceProviderRouteSupport,
    RelevanceProviderRuntimeFacet,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.permissions.scoped_store import (
    ScopedPermissionGrantReadError,
    read_scoped_permission_grants,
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
    ScopedPermissionGrantStatus,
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
from branespace.kernel.services.plugins.activated_contracts import (
    ActivatedPluginManifest,
    currently_activated_plugin_manifests,
)

from .authority_local_readiness import _readiness_facet_for_route
from .authorization_ceremony import (
    SPATIAL_RELEVANCE_CALLER_PLUGIN_ID,
    SPATIAL_RELEVANCE_PURPOSE_ID,
    RelevanceAuthorizationRouteInspection,
    RelevanceAuthorizationRouteState,
)
from .coordinator import build_relevance_query_authority_scope_for_caller
from .routes import (
    ActivatedRelevanceSource,
    RelevanceProviderSelection,
    RelevanceRouteResolution,
    RelevanceRouteResolutionState,
    RelevanceRouteUnavailable,
    SealedRelevanceRoute,
    resolve_relevance_route,
)
from .source_coordinates import (
    RelevanceHostLocalSourceCoordinate,
    RelevanceSourceCoordinateUnavailable,
    RelevanceSourceScopeFacts,
    build_relevance_source_scope_facts,
    resolve_core_local_domain_record_relevance_source_coordinate,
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
    grant_read_failed: bool = False


class _ProductionRelevanceRouteDiscoveryMixin:
    """Exact activated route/scope/grant discovery for production preparation."""

    def _discover_routes(self, *, resolve_grants: bool) -> tuple[_DiscoveredRoute, ...]:
        try:
            sources = list_activated_relevance_sources(
                app_home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
            )
            record_types = list_activated_domain_record_types(
                app_home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
            )
        except (RelevanceSourceCatalogUnavailable, DomainRecordCatalogUnavailable) as exc:
            raise RelevancePreparationUnavailable(
                "activated relevance source catalog is unavailable"
            ) from exc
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
                    )
                    for source in sources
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
    ) -> _DiscoveredRoute:
        if not source.semantic_facets:
            return _DiscoveredRoute(
                source=source,
                resolution=resolve_relevance_route(source=source, selected_authority=None),
            )
        if not records:
            return _failed_discovery(source, "relevance.source_authority_unavailable")
        activated = records[0]
        try:
            if any(
                record.authority != activated.authority
                or record.plugin_version != source.source_plugin_version
                or record.manifest_digest != source.source_manifest_digest
                or record.runtime_artifact_revision != source.source_runtime_artifact_revision
                for record in records
            ):
                raise ValueError
            selected = resolve_domain_record_authority(
                app_home=self._app_home,
                activated=activated,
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
        grant_read_failed = False
        if resolve_grants:
            try:
                grant = self._matching_active_grant(scope)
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
    ) -> _ScopeFacts:
        if sealed_route.provider.route_kind is RelevanceRouteKind.HOST_LOCAL_PROJECTION:
            coordinate = resolve_core_local_domain_record_relevance_source_coordinate(
                database_sessions=self._database_sessions,
                source=source,
                selected_authority=selected,
                sealed_route=sealed_route,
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
    ) -> ScopedPermissionGrant | None:
        records = read_scoped_permission_grants(
            database_path(self._app_home),
            caller_plugin_id=SPATIAL_RELEVANCE_CALLER_PLUGIN_ID,
            capability_name=RELEVANCE_QUERY_CAPABILITY_NAME,
            risk_class=RELEVANCE_QUERY_REQUIRED_RISK_CLASS,
            authority_scope_schema_id=RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
            authority_scope_digest=scope.digest,
            status=ScopedPermissionGrantStatus.ACTIVE,
            limit=2,
        )
        exact = tuple(record for record in records if record.authority_scope == scope.payload)
        if len(exact) > 1:
            raise ScopedPermissionGrantReadError("scoped relevance grant is ambiguous")
        return None if not exact else exact[0].to_grant()


def list_activated_relevance_sources(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
) -> tuple[ActivatedRelevanceSource, ...]:
    source_roots = tuple(Path(root) for root in plugin_source_roots)
    discovery = discover_source_plugins(source_roots)
    lifecycle_records, lifecycle_error = lifecycle_records_for_home(app_home)
    activation_statuses, activation_error = activation_statuses_for_home(app_home)
    if lifecycle_error is not None or activation_error is not None:
        raise RelevanceSourceCatalogUnavailable(
            "Activated relevance declarations are temporarily unavailable."
        )
    activated = currently_activated_plugin_manifests(
        lifecycle_records=lifecycle_records,
        activation_candidates=discover_activation_manifest_candidates(discovery),
        activation_statuses=activation_statuses,
    )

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
) -> ActivatedRelevanceSource:
    matches = tuple(
        source
        for source in list_activated_relevance_sources(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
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
        "material_class": "conversation.completed_content",
    }


def _selected_connection_binding_digest(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    connection_type_id: str | None,
    declaring_plugin_id: str,
) -> str:
    if connection_type_id is None:
        raise ValueError
    try:
        selected = resolve_global_default_connection(
            home=app_home,
            plugin_source_roots=plugin_source_roots,
            connection_type_id=connection_type_id,
        )
    except ConnectionQueryError as exc:
        raise ValueError from exc
    item = selected.connection
    if not selected.available or item is None or item.declaring_plugin_id != declaring_plugin_id:
        raise ValueError
    return connection_binding_digest(
        ConnectionRecord(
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
    )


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

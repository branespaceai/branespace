"""Application-owned concrete source coordinates for relevance operations."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from branespace.app.services.extensions.domain_records.authority import (
    ResolvedDomainRecordAuthority,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.domain_records.changes import (
    CORE_LOCAL_DOMAIN_RECORD_SOURCE_AUTHORITY_ID,
    DOMAIN_RECORD_EVENT_SOURCE,
)
from branespace.kernel.domain.domain_records.projections import (
    DomainRecordProjectionConflict,
)
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityKind,
)
from branespace.kernel.domain.extensions.relevance_declarations import (
    semantic_facet_declaration_digest,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_MAINTENANCE_AUTHORITY_SCOPE_SCHEMA_ID,
    RelevanceHostProjectionFacetDeclaration,
    RelevanceHostProjectionFacetSet,
    derive_relevance_host_projection_maintenance_route_digest,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

from .canonical import canonical_source_identity, is_message_source
from .routes import ActivatedRelevanceSource, SealedRelevanceRoute

RELEVANCE_HOST_LOCAL_SOURCE_COORDINATE_SCHEMA_ID = (
    "relevance.projection.host_local.source_coordinate.v1"
)
CORE_LOCAL_DOMAIN_RECORD_SOURCE_CORPUS_ID = DOMAIN_RECORD_EVENT_SOURCE

RELEVANCE_AUTHORITY_BINDING_DIGEST_PROTOCOL = (
    "branespace.relevance_query.authority_binding_digest.v1"
)
RELEVANCE_PRIVACY_SCOPE_DIGEST_PROTOCOL = "branespace.relevance_query.privacy_scope_digest.v1"
RELEVANCE_TENANT_SCOPE_DIGEST_PROTOCOL = "branespace.relevance_query.tenant_scope_digest.v1"
RELEVANCE_HOST_PROJECTION_MAINTENANCE_AUTHORITY_SCOPE_DIGEST_PROTOCOL = (
    "branespace.relevance_host_projection_maintenance_authority_scope_digest.v1"
)

_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")
_AUTHORITY_PATTERN = re.compile(
    r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*/"
    r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$"
)


class RelevanceSourceCoordinateUnavailable(RuntimeError):
    """Raised when one exact current source coordinate cannot be proven."""


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceSourceScopeFacts:
    """Stable scope facts shared by query and host maintenance preparation."""

    source_authority_id: str
    source_corpus_id: str
    authority_binding_digest: str
    privacy_scope_digest: str
    tenant_scope_digest: str
    connection_binding_digest: str | None

    def __post_init__(self) -> None:
        _authority("source_authority_id", self.source_authority_id)
        _identifier("source_corpus_id", self.source_corpus_id)
        for field_name in (
            "authority_binding_digest",
            "privacy_scope_digest",
            "tenant_scope_digest",
        ):
            _digest(field_name, getattr(self, field_name))
        if self.connection_binding_digest is not None:
            _digest("connection_binding_digest", self.connection_binding_digest)


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceHostLocalSourceCoordinate:
    """Exact global Core-local domain-record feed selected for one source route.

    ``corpus_revision`` is intentionally excluded from ``stable_identity_digest`` and
    from the maintenance route identity. It is a mutable target watermark, not a
    different corpus.
    """

    schema_id: str
    schema_version: int
    source_authority_id: str
    source_corpus_id: str
    privacy_scope_digest: str
    tenant_scope_digest: str
    corpus_revision: int
    maintenance_authority_scope_digest: str
    authority_binding_digest: str
    facet_set: RelevanceHostProjectionFacetSet = field(repr=False)

    def __post_init__(self) -> None:
        if (
            self.schema_id != RELEVANCE_HOST_LOCAL_SOURCE_COORDINATE_SCHEMA_ID
            or type(self.schema_version) is not int
            or self.schema_version != 1
            or type(self.corpus_revision) is not int
            or self.corpus_revision < 0
            or type(self.facet_set) is not RelevanceHostProjectionFacetSet
        ):
            raise ValueError("host-local relevance source coordinate is invalid")
        _authority("source_authority_id", self.source_authority_id)
        _identifier("source_corpus_id", self.source_corpus_id)
        for field_name in (
            "privacy_scope_digest",
            "tenant_scope_digest",
            "maintenance_authority_scope_digest",
            "authority_binding_digest",
        ):
            _digest(field_name, getattr(self, field_name))

    @property
    def scope_facts(self) -> RelevanceSourceScopeFacts:
        return RelevanceSourceScopeFacts(
            source_authority_id=self.source_authority_id,
            source_corpus_id=self.source_corpus_id,
            authority_binding_digest=self.authority_binding_digest,
            privacy_scope_digest=self.privacy_scope_digest,
            tenant_scope_digest=self.tenant_scope_digest,
            connection_binding_digest=None,
        )

    @property
    def stable_identity_digest(self) -> str:
        return _canonical_digest(
            {
                "schema_id": self.schema_id,
                "schema_version": self.schema_version,
                "source_authority_id": self.source_authority_id,
                "source_corpus_id": self.source_corpus_id,
                "privacy_scope_digest": self.privacy_scope_digest,
                "tenant_scope_digest": self.tenant_scope_digest,
                "maintenance_authority_scope_digest": (self.maintenance_authority_scope_digest),
                "authority_binding_digest": self.authority_binding_digest,
                "facet_set_digest": self.facet_set.digest,
            }
        )

    def maintenance_route_digest(self, sealed_route: SealedRelevanceRoute) -> str:
        if type(sealed_route) is not SealedRelevanceRoute:
            raise ValueError("sealed relevance route is invalid")
        provider = sealed_route.provider
        return derive_relevance_host_projection_maintenance_route_digest(
            operation_route_digest=sealed_route.operation_route_digest,
            source_authority_id=self.source_authority_id,
            source_corpus_id=self.source_corpus_id,
            privacy_scope_digest=self.privacy_scope_digest,
            tenant_scope_digest=self.tenant_scope_digest,
            source_plugin_id=sealed_route.dataset.source_plugin_id,
            facet_set=self.facet_set,
            provider_id=provider.provider_id,
            provider_plugin_id=provider.provider_plugin_id,
            provider_runtime_artifact_digest=(provider.provider_runtime_artifact_digest),
            maintenance_authority_scope_digest=(self.maintenance_authority_scope_digest),
        )

    def with_maintenance_authority_scope_digest(
        self,
        maintenance_authority_scope_digest: str,
    ) -> RelevanceHostLocalSourceCoordinate:
        """Attach the exact post-planning authority scope without changing the route."""

        return replace(
            self,
            maintenance_authority_scope_digest=_digest(
                "maintenance_authority_scope_digest",
                maintenance_authority_scope_digest,
            ),
        )


def build_relevance_source_scope_facts(
    *,
    source: ActivatedRelevanceSource,
    selected_authority: ResolvedDomainRecordAuthority,
    source_authority_id: str,
    source_corpus_id: str,
    connection_binding_digest: str | None,
) -> RelevanceSourceScopeFacts:
    """Derive the one stable source scope without mutable corpus watermarks."""

    if (
        type(source) is not ActivatedRelevanceSource
        or type(selected_authority) is not ResolvedDomainRecordAuthority
    ):
        raise ValueError("relevance source scope inputs are invalid")
    _authority("source_authority_id", source_authority_id)
    _identifier("source_corpus_id", source_corpus_id)
    external = selected_authority.mode.kind is DomainRecordAuthorityKind.EXTERNAL_PROVIDER
    if external != (connection_binding_digest is not None):
        raise ValueError("relevance source connection scope is inconsistent")
    if connection_binding_digest is not None:
        _digest("connection_binding_digest", connection_binding_digest)
    authority_binding = _canonical_digest(
        {
            "protocol": RELEVANCE_AUTHORITY_BINDING_DIGEST_PROTOCOL,
            "source_plugin_id": source.source_plugin_id,
            "source_plugin_version": source.source_plugin_version,
            "source_manifest_digest": source.source_manifest_digest,
            "source_runtime_artifact_revision": (source.source_runtime_artifact_revision),
            "authority_mode_id": selected_authority.mode.id,
            "authority_kind": selected_authority.mode.kind.value,
            "authority_provider_id": selected_authority.mode.provider_id,
            "authority_connection_type_id": (selected_authority.mode.connection_type_id),
            "settings_revision": selected_authority.settings_revision,
            "connection_binding_digest": connection_binding_digest,
            "source_authority_id": source_authority_id,
            "source_corpus_id": source_corpus_id,
        }
    )
    privacy = _canonical_digest(
        {
            "protocol": RELEVANCE_PRIVACY_SCOPE_DIGEST_PROTOCOL,
            "source_authority_id": source_authority_id,
            "source_corpus_id": source_corpus_id,
            "source_plugin_id": source.source_plugin_id,
            "semantic_facet_set_digest": source.semantic_facet_set_digest,
            "authority_binding_digest": authority_binding,
        }
    )
    tenant = _canonical_digest(
        {
            "protocol": RELEVANCE_TENANT_SCOPE_DIGEST_PROTOCOL,
            "source_authority_id": source_authority_id,
            "source_corpus_id": source_corpus_id,
            "authority_binding_digest": authority_binding,
            "connection_binding_digest": connection_binding_digest,
        }
    )
    return RelevanceSourceScopeFacts(
        source_authority_id=source_authority_id,
        source_corpus_id=source_corpus_id,
        authority_binding_digest=authority_binding,
        privacy_scope_digest=privacy,
        tenant_scope_digest=tenant,
        connection_binding_digest=connection_binding_digest,
    )


def resolve_core_local_domain_record_relevance_source_coordinate(
    *,
    source,
    selected_authority,
    sealed_route,
    source_storage,
) -> RelevanceHostLocalSourceCoordinate:
    """Resolve the canonical source using the caller's original live snapshot."""
    from dataclasses import replace

    coordinate = build_core_local_relevance_source_coordinate(
        source=source,
        selected_authority=selected_authority,
        sealed_route=sealed_route,
        corpus_revision=0,
    )
    try:
        if source_storage is None:
            raise ValueError
        revision, _ = (
            source_storage.messages.current_revision()
            if is_message_source(source)
            else source_storage.domain_records.corpus_revision()
        )
        return replace(coordinate, corpus_revision=revision)
    except DomainRecordProjectionConflict, CoreStorageUnavailable, TypeError, ValueError:
        raise RelevanceSourceCoordinateUnavailable(
            "Core-local relevance source coordinate is unavailable."
        ) from None


def build_core_local_relevance_source_coordinate(
    *,
    source: ActivatedRelevanceSource,
    selected_authority: ResolvedDomainRecordAuthority,
    sealed_route: SealedRelevanceRoute,
    corpus_revision: int,
) -> RelevanceHostLocalSourceCoordinate:
    """Project exact source identity and a separately acquired fresh watermark."""

    try:
        if (
            type(source) is not ActivatedRelevanceSource
            or type(selected_authority) is not ResolvedDomainRecordAuthority
            or type(sealed_route) is not SealedRelevanceRoute
            or selected_authority.mode.kind is not DomainRecordAuthorityKind.CORE_LOCAL
            or sealed_route.dataset.source_plugin_id != source.source_plugin_id
            or sealed_route.dataset.authority_mode != selected_authority.mode
        ):
            raise ValueError
        facet_set = RelevanceHostProjectionFacetSet.from_declarations(
            source_plugin_id=source.source_plugin_id,
            declarations=tuple(
                RelevanceHostProjectionFacetDeclaration(
                    facet_id=facet.facet_id,
                    facet_declaration_digest=semantic_facet_declaration_digest(
                        source.source_plugin_id,
                        facet,
                    ),
                )
                for facet in source.semantic_facets
            ),
        )
        authority_id, corpus_id = canonical_source_identity(source)
        scope = build_relevance_source_scope_facts(
            source=source,
            selected_authority=selected_authority,
            source_authority_id=authority_id,
            source_corpus_id=corpus_id,
            connection_binding_digest=None,
        )
        maintenance_scope_digest = _canonical_digest(
            {
                "protocol": (RELEVANCE_HOST_PROJECTION_MAINTENANCE_AUTHORITY_SCOPE_DIGEST_PROTOCOL),
                "schema_id": (RELEVANCE_HOST_PROJECTION_MAINTENANCE_AUTHORITY_SCOPE_SCHEMA_ID),
                "schema_version": 1,
                "source_authority_id": scope.source_authority_id,
                "source_corpus_id": scope.source_corpus_id,
                "authority_binding_digest": scope.authority_binding_digest,
                "privacy_scope_digest": scope.privacy_scope_digest,
                "tenant_scope_digest": scope.tenant_scope_digest,
                "source_plugin_id": source.source_plugin_id,
                "source_plugin_version": source.source_plugin_version,
                "source_manifest_digest": source.source_manifest_digest,
                "source_runtime_artifact_revision": (source.source_runtime_artifact_revision),
                "facet_set_digest": facet_set.digest,
                "provider_id": sealed_route.provider.provider_id,
                "provider_plugin_id": sealed_route.provider.provider_plugin_id,
                "provider_runtime_artifact_digest": (
                    sealed_route.provider.provider_runtime_artifact_digest
                ),
            }
        )
        return RelevanceHostLocalSourceCoordinate(
            schema_id=RELEVANCE_HOST_LOCAL_SOURCE_COORDINATE_SCHEMA_ID,
            schema_version=1,
            source_authority_id=scope.source_authority_id,
            source_corpus_id=scope.source_corpus_id,
            privacy_scope_digest=scope.privacy_scope_digest,
            tenant_scope_digest=scope.tenant_scope_digest,
            corpus_revision=corpus_revision,
            maintenance_authority_scope_digest=maintenance_scope_digest,
            authority_binding_digest=scope.authority_binding_digest,
            facet_set=facet_set,
        )
    except (
        DomainRecordProjectionConflict,
        CoreStorageUnavailable,
        TypeError,
        ValueError,
    ):
        raise RelevanceSourceCoordinateUnavailable(
            "Core-local relevance source coordinate is unavailable."
        ) from None


def _canonical_digest(payload: Mapping[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(canonical_json_bytes(payload)).hexdigest()


def _identifier(field_name: str, value: object) -> str:
    if type(value) is not str or _IDENTIFIER_PATTERN.fullmatch(value) is None:
        raise ValueError(f"{field_name} is invalid")
    return value


def _authority(field_name: str, value: object) -> str:
    if type(value) is not str or _AUTHORITY_PATTERN.fullmatch(value) is None:
        raise ValueError(f"{field_name} is invalid")
    return value


def _digest(field_name: str, value: object) -> str:
    if type(value) is not str or _DIGEST_PATTERN.fullmatch(value) is None:
        raise ValueError(f"{field_name} is invalid")
    return value


__all__ = (
    "CORE_LOCAL_DOMAIN_RECORD_SOURCE_AUTHORITY_ID",
    "CORE_LOCAL_DOMAIN_RECORD_SOURCE_CORPUS_ID",
    "RELEVANCE_AUTHORITY_BINDING_DIGEST_PROTOCOL",
    "RELEVANCE_HOST_LOCAL_SOURCE_COORDINATE_SCHEMA_ID",
    "RELEVANCE_HOST_PROJECTION_MAINTENANCE_AUTHORITY_SCOPE_DIGEST_PROTOCOL",
    "RELEVANCE_PRIVACY_SCOPE_DIGEST_PROTOCOL",
    "RELEVANCE_TENANT_SCOPE_DIGEST_PROTOCOL",
    "RelevanceHostLocalSourceCoordinate",
    "RelevanceSourceCoordinateUnavailable",
    "RelevanceSourceScopeFacts",
    "build_relevance_source_scope_facts",
    "resolve_core_local_domain_record_relevance_source_coordinate",
)

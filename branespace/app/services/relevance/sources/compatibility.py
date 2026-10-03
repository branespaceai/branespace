"""Read-only proof that promoted source semantics survive authority-coordinate changes."""

from dataclasses import dataclass, field, replace
from pathlib import Path

from branespace.app.services.extensions.domain_records.authority import (
    ResolvedDomainRecordAuthority,
)
from branespace.data_layer.sqlite.database.manager import (
    SQLiteDatabaseSessionFactory,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.relevance.projections.source_settings import (
    read_source_settings_at_job,
)
from branespace.data_layer.sqlite.relevance.projections.store import (
    SQLiteRelevanceHostProjectionCoordinationStore,
)
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityKind,
    selected_domain_record_authority_mode_id,
)
from branespace.kernel.domain.extensions.relevance_declarations import (
    RelevanceRouteKind,
    semantic_facet_declaration_digest,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    RelevanceHostProjectionFacetDeclaration,
    RelevanceHostProjectionFacetSet,
    RelevanceHostProjectionJobAuthorization,
    RelevanceHostProjectionJobMetadata,
)
from branespace.kernel.domain.relevance.host_projection_maintenance_authority import (
    RelevanceHostProjectionMaintenanceAuthorityScope,
    relevance_host_projection_maintenance_grant,
)
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)

from .canonical import canonical_source_identity
from .coordinates import (
    RelevanceHostLocalSourceCoordinate,
    RelevanceSourceScopeFacts,
    build_relevance_source_scope_facts,
)
from .routes import ActivatedRelevanceSource, SealedRelevanceRoute

_PROOF_SEAL = object()


class RelevanceSourceSemanticsChanged(ValueError):
    """Canonical old evidence proves that current source semantics differ."""


@dataclass(frozen=True, slots=True, repr=False)
class RelevancePromotedSourceCompatibility:
    """Source evidence only; never authority to read, invoke, seed or promote."""

    previous_scope: RelevanceHostProjectionMaintenanceAuthorityScope
    current_scope_facts: RelevanceSourceScopeFacts
    _route: SealedRelevanceRoute = field(repr=False)
    _coordinate: RelevanceHostLocalSourceCoordinate = field(repr=False)
    _record: RelevanceHostProjectionCoordinationRecord = field(repr=False)
    _seal: object = field(repr=False)

    def matches(self, *, sealed_route, source_coordinate, promoted_record) -> bool:
        return (
            self._seal is _PROOF_SEAL
            and type(sealed_route) is SealedRelevanceRoute
            and type(source_coordinate) is RelevanceHostLocalSourceCoordinate
            and type(promoted_record) is RelevanceHostProjectionCoordinationRecord
            and sealed_route == self._route
            and replace(
                source_coordinate,
                maintenance_authority_scope_digest=self._coordinate.maintenance_authority_scope_digest,
            )
            == self._coordinate
            and promoted_record == self._record
        )


def prove_promoted_source_compatibility(
    *,
    app_home: Path,
    source: ActivatedRelevanceSource,
    selected_authority: ResolvedDomainRecordAuthority,
    sealed_route: SealedRelevanceRoute,
    source_coordinate: RelevanceHostLocalSourceCoordinate,
    promoted_record: RelevanceHostProjectionCoordinationRecord,
) -> RelevancePromotedSourceCompatibility | None:
    """Join exact historical source semantics to independently current authority.

    A revoked grant can retain evidence, but cannot grant current maintenance.
    The caller must separately prove current provider integrity, embedding space,
    ranking recipe and new scoped authority. Missing evidence returns None;
    proven semantic drift raises RelevanceSourceSemanticsChanged.
    """
    try:
        current = _current_source_facts(source, selected_authority, sealed_route, source_coordinate)
        if (
            type(promoted_record) is not RelevanceHostProjectionCoordinationRecord
            or source_coordinate.corpus_revision
            < promoted_record.checkpoint.indexed_through_revision
        ):
            return None
        previous = read_promoted_maintenance_scope(
            app_home=app_home, promoted_record=promoted_record
        )
        if previous is None:
            return None
        provider = sealed_route.provider
        if (
            previous.source_plugin_id != source.source_plugin_id
            or previous.provider_id != provider.provider_id
            or previous.provider_plugin_id != provider.provider_plugin_id
        ):
            return None
        if (
            previous.facet_set != source_coordinate.facet_set
            or previous.route_destination_id != provider.destination_id
            or previous.route_data_egress_class != provider.data_egress_class
        ):
            raise RelevanceSourceSemanticsChanged("relevance source semantics changed")
        historical_source = replace(
            source,
            source_plugin_version=previous.source_plugin_version,
            source_manifest_digest=previous.source_manifest_digest,
            source_runtime_artifact_revision=previous.source_runtime_artifact_revision,
        )
        reconstructed = _source_facts(historical_source, selected_authority)
        if not _source_scope_matches(reconstructed, previous):
            historical_revision = _historical_settings_revision(
                app_home, source, selected_authority, previous, promoted_record
            )
            reconstructed = _source_facts(
                historical_source,
                replace(selected_authority, settings_revision=historical_revision),
            )
            if not _source_scope_matches(reconstructed, previous):
                raise RelevanceSourceSemanticsChanged("relevance source semantics changed")
        return RelevancePromotedSourceCompatibility(
            previous, current, sealed_route, source_coordinate, promoted_record, _PROOF_SEAL
        )
    except RelevanceSourceSemanticsChanged:
        raise
    except Exception:
        return None


def _source_scope_matches(facts, scope):
    return all(
        getattr(facts, name) == getattr(scope, name)
        for name in (
            "source_authority_id",
            "source_corpus_id",
            "authority_binding_digest",
            "privacy_scope_digest",
            "tenant_scope_digest",
        )
    )


def _historical_settings_revision(app_home, source, selected, previous, record):
    sessions = SQLiteDatabaseSessionFactory(database_path(app_home))
    with sessions.readonly() as connection, sqlite_read_snapshot(connection):
        job = SQLiteRuntimeStore(connection).get_job(record.job_id)
        if (
            job is None
            or RelevanceHostProjectionJobAuthorization.from_metadata(
                job_id=job.id, metadata=RelevanceHostProjectionJobMetadata.from_payload(job.payload)
            )
            != record.authorization
        ):
            raise ValueError("promoted Job metadata is unavailable")
        historical, current = read_source_settings_at_job(
            connection, job=job, source_plugin_id=source.source_plugin_id
        )
    if (
        (None if current is None else current.revision) != selected.settings_revision
        or (
            current is not None
            and (
                current.plugin_version != source.source_plugin_version
                or current.manifest_digest != source.source_manifest_digest
            )
        )
        or selected_domain_record_authority_mode_id(
            source.authority, None if current is None else current.settings
        )
        != selected.mode.id
        or (
            historical is not None
            and (
                historical.plugin_version != previous.source_plugin_version
                or historical.manifest_digest != previous.source_manifest_digest
            )
        )
    ):
        raise ValueError("source settings endpoints are unavailable")
    return None if historical is None else historical.revision


def read_promoted_maintenance_scope(
    *, app_home: Path, promoted_record: RelevanceHostProjectionCoordinationRecord
) -> RelevanceHostProjectionMaintenanceAuthorityScope | None:
    """Read exact promoted metadata, including revoked grants as evidence only."""
    try:
        if type(promoted_record) is not RelevanceHostProjectionCoordinationRecord:
            return None
        promoted_record.as_promoted_base_generation()
        sessions = SQLiteDatabaseSessionFactory(database_path(app_home))
        with sessions.readonly() as connection, sqlite_read_snapshot(connection):
            store = SQLiteRelevanceHostProjectionCoordinationStore(connection)
            payload = promoted_record.authorization.payload
            if (
                store.get_promoted_for_route(promoted_record.maintenance_route_digest)
                != promoted_record
                or store.get_outcome_unknown_for_source(
                    source_authority_id=payload["source_authority_id"],
                    source_corpus_id=payload["source_corpus_id"],
                    source_plugin_id=payload["source_plugin_id"],
                )
                is not None
            ):
                return None
            job = SQLiteRuntimeStore(connection).get_job(promoted_record.job_id)
            if (
                job is None
                or job.job_type != RELEVANCE_HOST_PROJECTION_JOB_TYPE
                or RelevanceHostProjectionJobAuthorization.from_metadata(
                    job_id=job.id,
                    metadata=RelevanceHostProjectionJobMetadata.from_payload(job.payload),
                )
                != promoted_record.authorization
            ):
                return None
            scope_digest = promoted_record.authorization.payload[
                "maintenance_authority_scope_digest"
            ]
            grant = relevance_host_projection_maintenance_grant(authority_scope_digest=scope_digest)
            record, _revision = SQLiteScopedPermissionGrantStore(
                connection
            ).get_current_with_event_revision(
                caller_plugin_id=grant.caller_plugin_id,
                capability_name=grant.capability_name,
                risk_class=grant.risk_class,
                authority_scope_schema_id=grant.authority_scope_schema_id,
                authority_scope_digest=grant.authority_scope_digest,
            )
            if record is None:
                return None
            previous = RelevanceHostProjectionMaintenanceAuthorityScope.from_payload(
                record.authority_scope
            )
            if previous.digest != scope_digest or previous.payload != record.authority_scope:
                return None
        return previous if _scope_matches_promotion(previous, promoted_record) else None
    except Exception:
        return None


def _source_facts(source, selected):
    authority_id, corpus_id = canonical_source_identity(source)
    return build_relevance_source_scope_facts(
        source=source,
        selected_authority=selected,
        source_authority_id=authority_id,
        source_corpus_id=corpus_id,
        connection_binding_digest=None,
    )


def _current_source_facts(source, selected, sealed, coordinate):
    if (
        type(source) is not ActivatedRelevanceSource
        or type(selected) is not ResolvedDomainRecordAuthority
        or type(sealed) is not SealedRelevanceRoute
        or type(coordinate) is not RelevanceHostLocalSourceCoordinate
        or selected.mode.kind is not DomainRecordAuthorityKind.CORE_LOCAL
        or sealed.provider.route_kind is not RelevanceRouteKind.HOST_LOCAL_PROJECTION
        or sealed.dataset.source_plugin_id != source.source_plugin_id
        or sealed.dataset.authority_mode != selected.mode
        or sealed.settings_revision != selected.settings_revision
        or sealed.dataset.semantic_facet_declaration_set_digest != source.semantic_facet_set_digest
        or sealed.dataset.relevance_route not in source.relevance_routes
        or any(
            getattr(sealed, name) != getattr(source, name)
            for name in (
                "source_plugin_version",
                "source_manifest_digest",
                "source_runtime_artifact_revision",
                "activation_lifecycle_revision",
                "relevance_route_set_digest",
            )
        )
    ):
        raise ValueError
    facets = RelevanceHostProjectionFacetSet.from_declarations(
        source_plugin_id=source.source_plugin_id,
        declarations=tuple(
            RelevanceHostProjectionFacetDeclaration(
                facet.facet_id, semantic_facet_declaration_digest(source.source_plugin_id, facet)
            )
            for facet in source.semantic_facets
        ),
    )
    facts = _source_facts(source, selected)
    if facts != coordinate.scope_facts or facets != coordinate.facet_set:
        raise ValueError
    return facts


def _scope_matches_promotion(scope, record):
    payload = record.authorization.payload
    return (
        scope.facet_set == record.facet_set
        and scope.embedding_vector_space_digest == record.ranking_descriptor.vector_space_digest
        and all(
            getattr(scope, name) == payload[name]
            for name in (
                "operation_route_digest",
                "source_authority_id",
                "source_corpus_id",
                "privacy_scope_digest",
                "tenant_scope_digest",
                "source_plugin_id",
                "provider_id",
                "provider_plugin_id",
                "provider_runtime_artifact_digest",
                "embedding_target_digest",
                "embedding_binding_digest",
            )
        )
    )

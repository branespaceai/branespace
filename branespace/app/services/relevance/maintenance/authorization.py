"""Exact persisted authority checks for host-local relevance maintenance."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from itertools import pairwise

from branespace.kernel.domain.extensions.relevance_declarations import (
    MAX_ACTIVATED_RELEVANCE_SOURCES,
    RelevanceRouteKind,
)
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_DOCUMENT_PURPOSE
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionLifecycleState,
)
from branespace.kernel.domain.relevance.host_projection_maintenance_authority import (
    RELEVANCE_HOST_PROJECTION_MAINTENANCE_CALLER_PLUGIN_ID,
    RELEVANCE_HOST_PROJECTION_MAINTENANCE_PERMISSION_NAME,
    RELEVANCE_HOST_PROJECTION_MAINTENANCE_REQUIRED_RISK_CLASS,
    RelevanceHostProjectionMaintenanceAuthorityScope,
    relevance_host_projection_maintenance_grant,
    require_projection_maintenance_grant,
)
from branespace.kernel.ports.governance.permissions import (
    ScopedPermissionGrantReadError,
    validate_current_grant_records,
)
from branespace.kernel.services.permissions.scoped_grants import effective_scoped_grant

from ..sources.coordinates import RelevanceHostLocalSourceCoordinate
from ..sources.routes import SealedRelevanceRoute
from .contracts import (
    RelevanceHostProjectionEmbeddingPreplan,
    RelevanceHostProjectionMaintenanceUnavailable,
    RelevanceHostProjectionPermissionUnavailable,
    RelevanceHostProjectionProviderPlan,
    RelevanceHostProjectionRouteDrifted,
)


def require_projection_operation_current(
    *, record, operation, durable, frozen, job, abandoned, retirement, recovery
):
    """Validate facts acquired together by the owning maintenance observation."""
    if retirement:
        if (
            not recovery
            or record.lifecycle_state is not RelevanceHostProjectionLifecycleState.OUTCOME_UNKNOWN
            or durable != record
            or frozen != record
            or abandoned is not None
            or job is None
            or job.state is not JobState.RUNNING
            or record.inflight_operation != operation
        ):
            raise RelevanceHostProjectionRouteDrifted("index retirement target changed")
        return
    if (
        durable is None
        or frozen is not None
        or job is None
        or job.state is not JobState.RUNNING
        or durable.lifecycle_state is not RelevanceHostProjectionLifecycleState.ACTIVE
        or durable.authorization_digest != record.authorization_digest
        or durable.acquisition_generation != record.acquisition_generation
        or durable.checkpoint.revision != record.checkpoint.revision
        or durable.checkpoint.target_revision != record.checkpoint.target_revision
        or durable.inflight_operation != operation
    ):
        raise RelevanceHostProjectionRouteDrifted(
            "relevance projection durable operation is no longer current"
        )


def build_relevance_host_projection_maintenance_authority_scope(
    *,
    sealed_route: SealedRelevanceRoute,
    source_coordinate: RelevanceHostLocalSourceCoordinate,
    provider_plan: (RelevanceHostProjectionEmbeddingPreplan | RelevanceHostProjectionProviderPlan),
) -> RelevanceHostProjectionMaintenanceAuthorityScope:
    """Bind a full exact maintenance scope after provider target selection."""

    if (
        type(sealed_route) is not SealedRelevanceRoute
        or type(source_coordinate) is not RelevanceHostLocalSourceCoordinate
        or type(provider_plan)
        not in {
            RelevanceHostProjectionEmbeddingPreplan,
            RelevanceHostProjectionProviderPlan,
        }
        or sealed_route.provider.route_kind is not RelevanceRouteKind.HOST_LOCAL_PROJECTION
    ):
        raise RelevanceHostProjectionMaintenanceUnavailable(
            "relevance maintenance authority scope is unavailable"
        )
    binding = provider_plan.document_embedding_child.binding
    vector = binding.vector_space.payload
    if (
        provider_plan.document_embedding_child.purpose != MODEL_EMBED_DOCUMENT_PURPOSE
        or provider_plan.embedding_binding_digest != binding.digest
        or binding.caller_plugin_id != sealed_route.provider.provider_plugin_id
    ):
        raise RelevanceHostProjectionMaintenanceUnavailable(
            "relevance maintenance embedding authority is inconsistent"
        )
    try:
        return RelevanceHostProjectionMaintenanceAuthorityScope(
            operation_route_digest=sealed_route.operation_route_digest,
            source_authority_id=source_coordinate.source_authority_id,
            source_corpus_id=source_coordinate.source_corpus_id,
            authority_binding_digest=source_coordinate.authority_binding_digest,
            privacy_scope_digest=source_coordinate.privacy_scope_digest,
            tenant_scope_digest=source_coordinate.tenant_scope_digest,
            source_plugin_id=sealed_route.dataset.source_plugin_id,
            source_plugin_version=sealed_route.source_plugin_version,
            source_manifest_digest=sealed_route.source_manifest_digest,
            source_runtime_artifact_revision=(sealed_route.source_runtime_artifact_revision),
            facet_set=source_coordinate.facet_set,
            provider_id=sealed_route.provider.provider_id,
            provider_plugin_id=sealed_route.provider.provider_plugin_id,
            provider_plugin_version=sealed_route.provider.provider_plugin_version,
            provider_manifest_digest=sealed_route.provider.provider_manifest_digest,
            provider_runtime_artifact_revision=(
                sealed_route.provider.provider_runtime_artifact_revision
            ),
            provider_runtime_artifact_digest=(
                sealed_route.provider.provider_runtime_artifact_digest
            ),
            route_destination_id=sealed_route.provider.destination_id,
            route_data_egress_class=sealed_route.provider.data_egress_class,
            embedding_target_digest=provider_plan.embedding_target_digest,
            embedding_binding_digest=provider_plan.embedding_binding_digest,
            embedding_provider_id=binding.provider_id,
            embedding_provider_plugin_id=binding.provider_plugin_id,
            embedding_model_id=binding.model_id,
            embedding_vector_space_digest=binding.vector_space_digest,
            embedding_provider_artifact_digest=vector["provider_artifact_digest"],
            embedding_data_egress_class=binding.data_egress_class,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise RelevanceHostProjectionMaintenanceUnavailable(
            "relevance maintenance authority scope is unavailable"
        ) from exc


def active_relevance_host_projection_maintenance_grant(
    *,
    authority_scope: RelevanceHostProjectionMaintenanceAuthorityScope,
    storage,
) -> ScopedPermissionGrant | None:
    """Return the exact active grant, denying malformed or unreadable state."""

    if type(authority_scope) is not RelevanceHostProjectionMaintenanceAuthorityScope:
        raise RelevanceHostProjectionMaintenanceUnavailable(
            "relevance maintenance authority scope is unavailable"
        )
    expected = authority_scope.grant
    try:
        record = storage.permission_record(
            caller_plugin_id=expected.caller_plugin_id,
            capability_name=expected.capability_name,
            risk_class=expected.risk_class,
            authority_scope_schema_id=expected.authority_scope_schema_id,
            authority_scope_digest=expected.authority_scope_digest,
        )
    except (ScopedPermissionGrantReadError, TypeError, ValueError) as exc:
        raise RelevanceHostProjectionPermissionUnavailable(
            "relevance maintenance permission registry is unavailable"
        ) from exc
    if record is None or record.status is ScopedPermissionGrantStatus.REVOKED:
        return None
    return require_relevance_host_projection_maintenance_grant_record(
        record=record,
        authority_scope=authority_scope,
    )


def active_relevance_host_projection_maintenance_scope_for_digest(
    *,
    authority_scope_digest: str,
    storage,
) -> RelevanceHostProjectionMaintenanceAuthorityScope | None:
    """Resolve one exact active persisted scope without running route planning."""

    expected = relevance_host_projection_maintenance_grant(
        authority_scope_digest=authority_scope_digest,
    )
    try:
        record = storage.permission_record(
            caller_plugin_id=expected.caller_plugin_id,
            capability_name=expected.capability_name,
            risk_class=expected.risk_class,
            authority_scope_schema_id=expected.authority_scope_schema_id,
            authority_scope_digest=expected.authority_scope_digest,
        )
    except (ScopedPermissionGrantReadError, TypeError, ValueError) as exc:
        raise RelevanceHostProjectionPermissionUnavailable(
            "relevance maintenance permission registry is unavailable"
        ) from exc
    if record is None or record.status is ScopedPermissionGrantStatus.REVOKED:
        return None
    return require_relevance_host_projection_maintenance_scope_record(
        record=record,
        authority_scope_digest=authority_scope_digest,
    )


def list_active_relevance_host_projection_maintenance_scopes(
    *,
    storage,
) -> tuple[RelevanceHostProjectionMaintenanceAuthorityScope, ...]:
    """Read a bounded exact active-scope snapshot before any provider planning."""

    history = storage.source.history
    restored = history.transition_sequence is not None
    # Allow room for two retained inventories alongside the current one.
    # The extra row is a completeness sentinel, never a partial result.
    raw_limit = MAX_ACTIVATED_RELEVANCE_SOURCES * (3 if restored else 1)
    try:
        records = storage.grants.list_current_grants(
            caller_plugin_id=RELEVANCE_HOST_PROJECTION_MAINTENANCE_CALLER_PLUGIN_ID,
            capability_name=RELEVANCE_HOST_PROJECTION_MAINTENANCE_PERMISSION_NAME,
            risk_class=RELEVANCE_HOST_PROJECTION_MAINTENANCE_REQUIRED_RISK_CLASS,
            status=ScopedPermissionGrantStatus.ACTIVE,
            limit=raw_limit + 1,
        )
        if type(records) is not tuple:
            raise ScopedPermissionGrantReadError("Invalid maintenance grant inventory.")
        if len(records) > raw_limit:
            raise RelevanceHostProjectionPermissionUnavailable(
                "relevance maintenance permission registry exceeds its discovery bound"
            )
        scopes = tuple(
            require_relevance_host_projection_maintenance_scope_record(
                record=record, authority_scope_digest=record.authority_scope_digest
            )
            for record in records
        )
        if any(a.authority_scope_digest >= b.authority_scope_digest for a, b in pairwise(records)):
            raise ScopedPermissionGrantReadError("Unordered maintenance grants.")
        if restored and records:
            scopes = _effective_maintenance_scopes(storage.grants, history, records, scopes)
    except (ScopedPermissionGrantReadError, AttributeError, TypeError, ValueError) as exc:
        raise RelevanceHostProjectionPermissionUnavailable(
            "relevance maintenance permission registry is unavailable"
        ) from exc
    if len(scopes) > MAX_ACTIVATED_RELEVANCE_SOURCES:
        raise RelevanceHostProjectionPermissionUnavailable(
            "relevance maintenance permission registry exceeds its active scope bound"
        )
    return scopes


def _effective_maintenance_scopes(grants, history, records, scopes):
    # Discovery has no revisions. Reconcile every occurrence in this same
    # snapshot, including retained rows that cannot authorize planning.
    selectors = tuple(record.to_grant() for record in records)
    acquire = getattr(grants, "get_current_set_with_event_revisions", None)
    pairs = (
        acquire(grants=selectors)
        if callable(acquire)
        else tuple(grants.get_current_with_event_revision(**asdict(key)) for key in selectors)
    )
    validate_current_grant_records(selectors, pairs)
    effective = []
    for listed, scope, (record, revision) in zip(records, scopes, pairs, strict=True):
        if record != listed:
            raise ScopedPermissionGrantReadError("Inconsistent maintenance grant.")
        if effective_scoped_grant(history, record, revision) is not None:
            effective.append(scope)
    return tuple(effective)


def relevance_host_projection_maintenance_scope_matches_route(
    *,
    authority_scope: RelevanceHostProjectionMaintenanceAuthorityScope,
    sealed_route: SealedRelevanceRoute,
    source_coordinate: RelevanceHostLocalSourceCoordinate,
) -> bool:
    """Match every route fact available before provider/model option resolution."""

    if (
        type(authority_scope) is not RelevanceHostProjectionMaintenanceAuthorityScope
        or type(sealed_route) is not SealedRelevanceRoute
        or type(source_coordinate) is not RelevanceHostLocalSourceCoordinate
    ):
        return False
    provider = sealed_route.provider
    return (
        provider.route_kind is RelevanceRouteKind.HOST_LOCAL_PROJECTION
        and authority_scope.operation_route_digest == sealed_route.operation_route_digest
        and authority_scope.source_authority_id == source_coordinate.source_authority_id
        and authority_scope.source_corpus_id == source_coordinate.source_corpus_id
        and authority_scope.authority_binding_digest == source_coordinate.authority_binding_digest
        and authority_scope.privacy_scope_digest == source_coordinate.privacy_scope_digest
        and authority_scope.tenant_scope_digest == source_coordinate.tenant_scope_digest
        and authority_scope.source_plugin_id == sealed_route.dataset.source_plugin_id
        and authority_scope.source_plugin_version == sealed_route.source_plugin_version
        and authority_scope.source_manifest_digest == sealed_route.source_manifest_digest
        and authority_scope.source_runtime_artifact_revision
        == sealed_route.source_runtime_artifact_revision
        and authority_scope.facet_set == source_coordinate.facet_set
        and authority_scope.provider_id == provider.provider_id
        and authority_scope.provider_plugin_id == provider.provider_plugin_id
        and authority_scope.provider_plugin_version == provider.provider_plugin_version
        and authority_scope.provider_manifest_digest == provider.provider_manifest_digest
        and authority_scope.provider_runtime_artifact_revision
        == provider.provider_runtime_artifact_revision
        and authority_scope.provider_runtime_artifact_digest
        == provider.provider_runtime_artifact_digest
        and authority_scope.route_destination_id == provider.destination_id
        and authority_scope.route_data_egress_class == provider.data_egress_class
    )


def require_relevance_host_projection_maintenance_grant_record(
    *,
    record: ScopedPermissionGrantRecord,
    authority_scope: RelevanceHostProjectionMaintenanceAuthorityScope,
) -> ScopedPermissionGrant:
    """Validate one record already read inside a caller-owned transaction."""

    try:
        return require_projection_maintenance_grant(record, authority_scope)
    except ValueError as error:
        raise RelevanceHostProjectionPermissionUnavailable(
            "relevance maintenance permission record is inconsistent"
        ) from error


def require_relevance_host_projection_maintenance_scope_record(
    *,
    record: ScopedPermissionGrantRecord,
    authority_scope_digest: str,
) -> RelevanceHostProjectionMaintenanceAuthorityScope:
    """Validate and reconstitute one active exact record selected only by digest."""

    scope = relevance_host_projection_maintenance_scope_from_record(
        record=record,
        authority_scope_digest=authority_scope_digest,
    )
    if record.status is not ScopedPermissionGrantStatus.ACTIVE:
        raise RelevanceHostProjectionPermissionUnavailable(
            "relevance maintenance permission record is inconsistent"
        )
    return scope


def relevance_host_projection_maintenance_scope_from_record(
    *,
    record: ScopedPermissionGrantRecord,
    authority_scope_digest: str,
) -> RelevanceHostProjectionMaintenanceAuthorityScope:
    """Validate and reconstitute an exact active or revoked persisted scope."""

    expected = relevance_host_projection_maintenance_grant(
        authority_scope_digest=authority_scope_digest,
    )
    try:
        scope = RelevanceHostProjectionMaintenanceAuthorityScope.from_payload(
            record.authority_scope
        )
        if (
            type(record) is not ScopedPermissionGrantRecord
            or record.caller_plugin_id != expected.caller_plugin_id
            or record.capability_name != expected.capability_name
            or record.risk_class is not expected.risk_class
            or record.authority_scope_schema_id != expected.authority_scope_schema_id
            or record.authority_scope_digest != expected.authority_scope_digest
            or scope.digest != authority_scope_digest
            or record.authority_scope != scope.payload
        ):
            raise ValueError
    except Exception as exc:
        raise RelevanceHostProjectionPermissionUnavailable(
            "relevance maintenance permission record is inconsistent"
        ) from exc
    return scope


def require_relevance_host_projection_maintenance_authorization(
    *,
    authority_scope: RelevanceHostProjectionMaintenanceAuthorityScope,
    storage,
) -> ScopedPermissionGrant:
    grant = active_relevance_host_projection_maintenance_grant(
        authority_scope=authority_scope,
        storage=storage,
    )
    if grant is None:
        raise RelevanceHostProjectionMaintenanceUnavailable(
            "relevance maintenance permission is needed"
        )
    return grant


@dataclass(slots=True)
class MaintenanceAuthorizationRead:
    """One canonical grant read, reusable only at its owning read's release."""

    storage: object
    grant: ScopedPermissionGrant
    consumed: bool = False

    def confirmed_at_release(self):
        if self.consumed:
            return False
        self.consumed = True
        current = getattr(self.storage, "current_operation", None)
        # Generic read completion confirms storage/history, not every domain
        # dependency read inside its snapshot. Only this closed operation's
        # exact grant was independently reacquired before physical release.
        return (
            current is not None
            and current.request.grant == self.grant
            and self.storage.read_completed_unchanged()
        )


def observe_maintenance_authorization(*, authority_scope, storage):
    require_relevance_host_projection_maintenance_authorization(
        authority_scope=authority_scope, storage=storage
    )
    return MaintenanceAuthorizationRead(storage, authority_scope.grant)


def confirm_maintenance_authorization(observation, repeat):
    """Use confirmed canonical reads; generic authorizers retain their callback."""
    if (
        type(observation) is not MaintenanceAuthorizationRead
        or not observation.confirmed_at_release()
    ):
        repeat()


__all__ = (
    "active_relevance_host_projection_maintenance_grant",
    "active_relevance_host_projection_maintenance_scope_for_digest",
    "build_relevance_host_projection_maintenance_authority_scope",
    "list_active_relevance_host_projection_maintenance_scopes",
    "relevance_host_projection_maintenance_scope_from_record",
    "relevance_host_projection_maintenance_scope_matches_route",
    "require_relevance_host_projection_maintenance_authorization",
    "require_relevance_host_projection_maintenance_grant_record",
    "require_relevance_host_projection_maintenance_scope_record",
)

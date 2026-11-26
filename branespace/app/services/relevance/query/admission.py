"""Durable query admission and proved nondispatch deferrals."""

import uuid
from dataclasses import replace

from branespace.app.services.relevance.persistence.operations import (
    ReceiptIdentityUnavailable,
    matching_query_grants,
    query_grant_revision,
    query_storage,
)
from branespace.app.services.relevance.persistence.query_reads import RelevanceQueryGrantReads
from branespace.kernel.domain.extensions.relevance_declarations import RelevanceRouteKind
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationKind,
    RelevanceQueryOperationRecord,
    RelevanceQueryOperationState,
)
from branespace.kernel.domain.relevance.query_v1 import RelevanceQueryAuthorityScope
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.relevance.query_commands import (
    QueryAuthorityBinding,
    QueryCommandIdentityUnavailable,
    QueryNonceConsumption,
    QueryOperationCreation,
)
from branespace.kernel.ports.relevance.relevance_queries import (
    RelevanceQueryOperationConflict,
    RelevanceQueryRouteBusy,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionError,
    TransactionOutcomeUnknownError,
)

from ..sources.routes import SealedRelevanceRoute
from .authorization import SPATIAL_RELEVANCE_CALLER_PLUGIN_ID, SPATIAL_RELEVANCE_PURPOSE_ID
from .coordinator import (
    RelevanceCoordinatedLane,
    RelevanceCoordinationLaneState,
    RelevanceCoordinationResult,
    RelevanceLanePreparationState,
)
from .preparation_values import _canonical_digest, _timestamp, _wall_clock_unix_ms
from .settlement_recovery import QuerySettlementRecoveryUnavailable

RELEVANCE_QUERY_ROUTE_KEY_DIGEST_PROTOCOL = "branespace.relevance_query.route_key_digest.v1"

_STALE_SOURCE = "relevance.invocation.source_no_longer_current"
_INVOCATION_BUSY = "relevance.invocation.provider_invocation_in_flight"
_SOURCE_REFRESH_PENDING = "relevance.source_refresh_pending"


class _ProductionRelevanceQueryAdmissionMixin:
    """Keep fresh snapshot admission with its existing query owner, never in HTTP."""

    def _create_operation(
        self,
        *,
        kind: RelevanceQueryOperationKind,
        sealed_route: SealedRelevanceRoute,
        focus_digest: str,
        focus_session_id: str | None = None,
    ) -> RelevanceQueryOperationRecord:
        authority_id = (
            f"{sealed_route.dataset.source_plugin_id}/{sealed_route.dataset.authority_mode.id}"
        )
        route_key = _canonical_digest(
            {
                "protocol": RELEVANCE_QUERY_ROUTE_KEY_DIGEST_PROTOCOL,
                "operation_kind": kind.value,
                "operation_route_digest": sealed_route.operation_route_digest,
                "authority_id": authority_id,
                "caller_plugin_id": SPATIAL_RELEVANCE_CALLER_PLUGIN_ID,
                "purpose_id": SPATIAL_RELEVANCE_PURPOSE_ID,
            }
        )
        operation_id = str(uuid.uuid4())
        coordinates = dict(
            operation_id=operation_id,
            operation_nonce=str(uuid.uuid4()),
            operation_kind=kind,
            runtime_generation=self._runtime_generation,
            route_key_digest=route_key,
            operation_route_digest=sealed_route.operation_route_digest,
            source_plugin_id=sealed_route.dataset.source_plugin_id,
            provider_plugin_id=sealed_route.provider.provider_plugin_id,
            authority_id=authority_id,
            caller_plugin_id=SPATIAL_RELEVANCE_CALLER_PLUGIN_ID,
            purpose_id=SPATIAL_RELEVANCE_PURPOSE_ID,
            focus_digest=focus_digest,
            focus_session_id=focus_session_id,
        )
        now = _timestamp(self._clock())
        operation = None
        creation_error = None
        try:
            with self._settlement_recovery.reserve(operation_id):
                try:
                    if _fixed_query_command_eligible(self):
                        candidate = RelevanceQueryOperationRecord(
                            **coordinates,
                            authority_scope_digest=None,
                            state=RelevanceQueryOperationState.PREPARED,
                            failure_code=None,
                            created_at=now,
                            updated_at=now,
                            nonce_consumed_at=None,
                            terminal_at=None,
                        )
                        operation = _execute_fixed_query_command(
                            self,
                            QueryOperationCreation(
                                self._storage_history, self._storage_principal, candidate, now
                            ),
                        )
                    else:
                        with query_storage(self) as storage, storage.transaction():
                            if (
                                storage.session is not None
                                and kind is RelevanceQueryOperationKind.QUERY
                            ):
                                storage.source.require_owned_conversation(focus_session_id)
                            operation = storage.queries.create(**coordinates, now=now)
                except TransactionOutcomeUnknownError as error:
                    creation_error = error
                    if operation is None:
                        # An unconfirmed rollback can precede the store's return.
                        # These are the exact attempted metadata, not proof that
                        # a row exists. Settlement must establish that identity.
                        operation = RelevanceQueryOperationRecord(
                            **coordinates,
                            authority_scope_digest=None,
                            state=RelevanceQueryOperationState.PREPARED,
                            failure_code=None,
                            created_at=now,
                            updated_at=now,
                            nonce_consumed_at=None,
                            terminal_at=None,
                        )
        except QuerySettlementRecoveryUnavailable as error:
            raise RelevanceQueryRouteBusy("Query receipt custody is unavailable.") from error
        if creation_error is not None:
            # Exit reservation normally and release the writer before recovery.
            # No provider was dispatched; a missing or conflicting durable row
            # retains custody instead of authorizing a replacement invocation.
            self._settle_query_operation(
                operation,
                provider_plugin_id=sealed_route.provider.provider_plugin_id,
                succeeded=False,
                failure_code="relevance.preparation_unavailable",
            )
            raise creation_error
        return operation

    def _bind_operation_scope(
        self,
        operation: RelevanceQueryOperationRecord,
        *,
        authority_scope: RelevanceQueryAuthorityScope,
    ) -> RelevanceQueryOperationRecord:
        if _fixed_query_command_eligible(self):
            return _execute_fixed_query_command(
                self,
                QueryAuthorityBinding(
                    self._storage_history,
                    self._storage_principal,
                    operation,
                    authority_scope.digest,
                    _timestamp(self._clock()),
                ),
            )
        with query_storage(self) as storage, storage.transaction():
            storage.retained_operation(operation)
            return storage.queries.bind_authority_scope(
                operation_id=operation.operation_id,
                operation_nonce=operation.operation_nonce,
                authority_scope_digest=authority_scope.digest,
                now=_timestamp(self._clock()),
            )

    def _consume_operation_nonce(
        self,
        operation: RelevanceQueryOperationRecord,
        *,
        nonce: str,
        authority_scope: RelevanceQueryAuthorityScope,
    ) -> bool:
        if nonce != operation.operation_nonce:
            return False
        try:
            if _fixed_query_command_eligible(self):
                _execute_fixed_query_command(
                    self,
                    QueryNonceConsumption(
                        self._storage_history,
                        self._storage_principal,
                        operation,
                        authority_scope.digest,
                        _timestamp(self._clock()),
                    ),
                )
                return True
            with query_storage(self) as storage, storage.transaction():
                storage.retained_operation(operation)
                storage.queries.consume_nonce(
                    operation_id=operation.operation_id,
                    operation_nonce=nonce,
                    operation_kind=operation.operation_kind,
                    authority_scope_digest=authority_scope.digest,
                    now=_timestamp(self._clock()),
                )
            return True
        except (
            CoreStorageUnavailable,
            ConversationStorageError,
            ReceiptIdentityUnavailable,
            RelevanceQueryOperationConflict,
            TransactionError,
        ):
            return False

    def query(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        max_results: int,
        caller_coordinate: str,
        source_plugin_ids: tuple[str, ...] | None = None,
    ) -> RelevanceCoordinationResult:
        coordinates = dict(
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            max_results=max_results,
            caller_coordinate=caller_coordinate,
            source_plugin_ids=source_plugin_ids,
        )
        result = self._query_once(**coordinates)
        proved = self._proved_undispatched_deferrals(result)
        enabled = _enabled_lanes(result)
        if not enabled or not all(
            lane in proved and lane.reason_code == _STALE_SOURCE for lane in enabled
        ):
            return _present_proved_deferrals(result, proved)
        deadline = min(lane.request.payload["deadline_unix_ms"] for lane in proved)
        if self._clock() >= deadline:
            return replace(result, source_refresh_pending=True)
        # Discovery, focus, grants and nonces are all reconstructed. The first
        # attempt's provider deadline is retained and there is no third attempt.
        # Mixed results never repeat completed or uncertain provider work.
        result = self._query_once(**coordinates, deadline_ceiling_unix_ms=deadline)
        return _present_proved_deferrals(result, self._proved_undispatched_deferrals(result))

    def _proved_undispatched_deferrals(
        self, result: RelevanceCoordinationResult
    ) -> tuple[RelevanceCoordinatedLane, ...]:
        lanes = tuple(
            lane
            for lane in _enabled_lanes(result)
            if not lane.completion_proven
            and lane.state is RelevanceCoordinationLaneState.INVOCATION_FAILED
            and (
                (
                    lane.reason_code == _STALE_SOURCE
                    and lane.source_refresh_required
                    and lane.route_kind is RelevanceRouteKind.HOST_LOCAL_PROJECTION
                )
                or lane.reason_code == _INVOCATION_BUSY
            )
            and lane.request is not None
        )
        if not lanes:
            return ()
        proved = []
        try:
            with query_storage(self, readonly=True) as storage, storage.snapshot():
                store = storage.queries
                for lane in lanes:
                    request = lane.request
                    current = store.get(request.operation_id)
                    if current is not None:
                        storage.require_operation(current)
                    if (
                        current is None
                        or current.state is not RelevanceQueryOperationState.FAILED
                        or current.operation_kind is not RelevanceQueryOperationKind.QUERY
                        or current.nonce_consumed_at is not None
                        or current.failure_code != lane.reason_code
                        or current.runtime_generation != self._runtime_generation
                        or current.operation_nonce != request.operation_seal.operation_nonce
                        or current.authority_scope_digest != request.authority_scope.digest
                        or current.source_plugin_id != lane.source_plugin_id
                        or current.authority_id != lane.authority_id
                        or current.focus_session_id
                        != request.payload["focus"]["conversation_brane_id"]
                    ):
                        continue
                    proved.append(lane)
        except Exception:
            # Missing settlement is not nondispatch proof, regardless of the
            # in-memory reason. Preserve the original result and its recovery.
            return ()
        return tuple(proved)

    def _grant_is_current(
        self,
        grant: ScopedPermissionGrant | None,
        *,
        expected: ScopedPermissionGrant | None,
        expected_revision: int | None = None,
        reads: RelevanceQueryGrantReads | None = None,
    ) -> bool:
        if (
            type(grant) is not ScopedPermissionGrant
            or type(expected) is not ScopedPermissionGrant
            or grant != expected
        ):
            return False
        try:
            if expected_revision is not None:
                revision = (
                    query_grant_revision(self, grant) if reads is None else reads.revision(grant)
                )
                return revision == expected_revision
            records = matching_query_grants(
                self,
                caller_plugin_id=grant.caller_plugin_id,
                capability_name=grant.capability_name,
                risk_class=grant.risk_class,
                authority_scope_schema_id=grant.authority_scope_schema_id,
                authority_scope_digest=grant.authority_scope_digest,
            )
            return len(records) == 1 and records[0].to_grant() == grant
        except Exception:
            return False


def _enabled_lanes(result):
    return tuple(
        lane
        for lane in result.lanes
        if lane.state
        not in {
            RelevanceCoordinationLaneState.NOT_DECLARED,
            RelevanceCoordinationLaneState.NOT_PARTICIPATING,
        }
    )


def _present_proved_deferrals(result, proved):
    if not proved:
        return result
    pending = all(
        lane in proved
        or (
            lane.state is RelevanceCoordinationLaneState.PREPARATION_UNAVAILABLE
            and lane.request is None
            and lane.reason_code
            in {
                RelevanceLanePreparationState.INDEXING_PENDING.value,
                RelevanceLanePreparationState.QUERY_BUSY.value,
            }
        )
        for lane in _enabled_lanes(result)
    )
    if pending and any(
        lane.reason_code in {_STALE_SOURCE, RelevanceLanePreparationState.INDEXING_PENDING.value}
        for lane in _enabled_lanes(result)
    ):
        return replace(result, source_refresh_pending=True)
    # Projection-only explanation: preserve the original coordinated diagnosis,
    # durable receipt, admitted claims, rank and coverage. This never authorizes
    # another invocation of the successful or uncertain lanes in a mixed result.
    identities = {
        (
            lane.source_plugin_id,
            lane.authority_id,
            lane.authority_mode_id,
            lane.route_kind.value,
            lane.request.payload["route"]["route_digest"],
        ): (
            _SOURCE_REFRESH_PENDING
            if lane.reason_code == _STALE_SOURCE
            else RelevanceLanePreparationState.QUERY_BUSY.value
        )
        for lane in proved
    }
    failed = []
    for route in result.federation.failed_routes:
        identity = (
            route.get("source_plugin_id"),
            route.get("authority_id"),
            route.get("authority_mode_id"),
            route.get("route_kind"),
            route.get("request_route_digest"),
        )
        pending_code = identities.get(identity)
        expected_reason = (
            _STALE_SOURCE if pending_code == _SOURCE_REFRESH_PENDING else _INVOCATION_BUSY
        )
        failed.append(
            {**route, "failure_code": pending_code}
            if pending_code is not None and route.get("failure_code") == expected_reason
            else route
        )
    return replace(result, federation=replace(result.federation, failed_routes=tuple(failed)))


def relevance_lane_is_proved_busy(
    result: RelevanceCoordinationResult, lane: RelevanceCoordinatedLane | None
) -> bool:
    """Adapt only owner-proved non-dispatch; raw invocation reasons are insufficient."""
    if lane is None:
        return False
    if (
        lane.state is RelevanceCoordinationLaneState.PREPARATION_UNAVAILABLE
        and lane.reason_code == RelevanceLanePreparationState.QUERY_BUSY.value
        and lane.request is None
    ):
        return True
    if (
        lane.state is not RelevanceCoordinationLaneState.INVOCATION_FAILED
        or lane.reason_code != _INVOCATION_BUSY
        or lane.request is None
        or lane.completion_proven
    ):
        return False
    expected = (
        lane.source_plugin_id,
        lane.authority_id,
        lane.authority_mode_id,
        lane.route_kind.value,
        lane.request.payload["route"]["route_digest"],
    )
    return any(
        route.get("failure_code") == RelevanceLanePreparationState.QUERY_BUSY.value
        and (
            route.get("source_plugin_id"),
            route.get("authority_id"),
            route.get("authority_mode_id"),
            route.get("route_kind"),
            route.get("request_route_digest"),
        )
        == expected
        for route in result.federation.failed_routes
    )


def _execute_fixed_query_command(owner, command):
    try:
        return owner._storage_provider.execute_relevance_query_command(command)
    except QueryCommandIdentityUnavailable as error:
        raise ReceiptIdentityUnavailable("Query receipt identity is unavailable.") from error


def _fixed_query_command_eligible(owner):
    from .preparation import ProductionRelevanceQueryService

    return type(owner) is ProductionRelevanceQueryService and owner._clock is _wall_clock_unix_ms

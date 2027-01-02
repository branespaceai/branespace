"""Exact query authority mutations on the inspector's selected writer."""

from dataclasses import asdict

from branespace.app.services.relevance.query.authorization import (
    RELEVANCE_AUTHORIZATION_ACTOR_ID,
    SPATIAL_RELEVANCE_CALLER_PLUGIN_ID,
    RelevanceAuthorizationCeremony,
    RelevanceAuthorizationCeremonyConflict,
)
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrantStatus
from branespace.kernel.domain.relevance.query_v1 import (
    RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
    RELEVANCE_QUERY_CAPABILITY_NAME,
    RELEVANCE_QUERY_REQUIRED_RISK_CLASS,
    RelevanceQueryAuthorityScope,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService

from .operations import query_storage


def create_query_authorization_ceremony(owner):
    return RelevanceAuthorizationCeremony(
        inspector=owner,
        history=owner._storage_history,
        change_authority=lambda scope, active, **guards: change_query_authority(
            owner, scope, active, **guards
        ),
        read_grant_state=lambda grant: read_query_grant_state(owner, grant),
    )


def read_query_grant_state(owner, grant):
    with query_storage(owner, readonly=True) as storage, storage.snapshot():
        if storage.session is None:
            raise CoreStorageUnavailable("Selected query grant review is unavailable.")
        return storage.session.scoped_permissions.get_current_with_event_revision(**asdict(grant))


def change_query_authority(
    owner,
    authority_scope: RelevanceQueryAuthorityScope,
    active: bool,
    *,
    expected_grant_state=None,
    require_review_current=None,
):
    if type(authority_scope) is not RelevanceQueryAuthorityScope or type(active) is not bool:
        raise RelevanceAuthorizationCeremonyConflict("Relevance authority scope changed.")
    with query_storage(owner) as storage, storage.transaction() as transaction:
        if require_review_current is not None:
            require_review_current(storage_session=storage.session)
        if storage.session is None:
            raise CoreStorageUnavailable("Selected query authority storage is unavailable.")
        routes = owner._discover_routes_in_snapshot(resolve_grants=True, storage=storage)
        matching = tuple(
            route
            for route in routes
            if route.source.source_plugin_id == authority_scope.payload["source"]["plugin_id"]
            and route.failure_code is None
            and not route.grant_read_failed
            and route.authority_scope == authority_scope
        )
        if len(matching) != 1:
            raise RelevanceAuthorizationCeremonyConflict("Relevance authority scope changed.")
        key = dict(
            caller_plugin_id=SPATIAL_RELEVANCE_CALLER_PLUGIN_ID,
            capability_name=RELEVANCE_QUERY_CAPABILITY_NAME,
            risk_class=RELEVANCE_QUERY_REQUIRED_RISK_CLASS,
            authority_scope_schema_id=RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
            authority_scope_digest=authority_scope.digest,
        )
        session = storage.session
        if (
            expected_grant_state is not None
            and session.scoped_permissions.get_current_with_event_revision(**key)
            != expected_grant_state
        ):
            raise RelevanceAuthorizationCeremonyConflict("Reviewed relevance permission changed.")
        service = ScopedPermissionGrantService(
            grants=session.scoped_permissions,
            events=session.events,
            transactions=session.transactions,
        )
        mutation = (
            service.grant_in_current_transaction
            if active
            else service.revoke_in_current_transaction
        )
        mutation(
            **key,
            scope=transaction,
            actor_id=RELEVANCE_AUTHORIZATION_ACTOR_ID,
            **({"authority_scope": authority_scope.payload} if active else {}),
        )
        applied_state = session.scoped_permissions.get_current_with_event_revision(**key)
        current, revision = applied_state
        if active:
            settled = (
                current is not None
                and current.status is ScopedPermissionGrantStatus.ACTIVE
                and current.authority_scope == authority_scope.payload
                and type(revision) is int
            )
        else:
            settled = current is None or current.status is ScopedPermissionGrantStatus.REVOKED
        if not settled:
            raise CoreStorageUnavailable("Query authority mutation could not be verified.")
        if require_review_current is not None:
            require_review_current(storage_session=storage.session)
        return applied_state

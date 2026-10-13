from __future__ import annotations

import hashlib
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.services.relevance.query.authorization import (
    RELEVANCE_AUTHORIZATION_ACTOR_ID,
    RelevanceAuthorizationCeremony,
    RelevanceAuthorizationCeremonyConflict,
    RelevanceAuthorizationCeremonyNotFound,
)
from branespace.app.services.relevance.query.preparation import (
    SPATIAL_RELEVANCE_CALLER_PLUGIN_ID,
    RelevanceAuthorizationInspection,
    RelevanceAuthorizationRouteInspection,
    RelevanceAuthorizationRouteState,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    SQLiteDatabaseSessionFactory,
    connect_existing_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
    read_scoped_permission_grants,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.relevance_declarations import RelevanceRouteKind
from branespace.kernel.domain.governance.scoped_permissions import (
    SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
    SCOPED_PERMISSION_REVOKED_EVENT_TYPE,
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.relevance.query_v1 import (
    RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
    RELEVANCE_QUERY_CAPABILITY_NAME,
    RELEVANCE_QUERY_REQUIRED_RISK_CLASS,
    RelevanceQueryAuthorityScope,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.contract.relevance._query_v1_test_support import _authority_query_request

_CALLER_COORDINATE = "local-node:test"


class RelevanceAuthorizationCeremonyTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary_directory = tempfile.TemporaryDirectory()
        self.home = ensure_home(Path(self._temporary_directory.name) / ".branespace")
        initialize_database(self.home)
        self.scope = _scope()
        self.source_plugin_id = self.scope.payload["source"]["plugin_id"]
        self.inspector = _GrantAwareInspector(app_home=self.home, scope=self.scope)
        self.ceremony = RelevanceAuthorizationCeremony(
            inspector=self.inspector,
            change_authority=self._change_authority,
        )

    def tearDown(self) -> None:
        self._temporary_directory.cleanup()

    def test_grant_and_revoke_are_exact_server_derived_and_idempotent(self) -> None:
        first_grant = self._grant()
        second_grant = self._grant()

        self.assertIs(
            first_grant.routes[0].state,
            RelevanceAuthorizationRouteState.AUTHORIZED,
        )
        self.assertIs(
            second_grant.routes[0].state,
            RelevanceAuthorizationRouteState.AUTHORIZED,
        )
        persisted = self._records()
        self.assertEqual(len(persisted), 1)
        self.assertEqual(persisted[0].authority_scope, self.scope.payload)
        self.assertEqual(persisted[0].authority_scope_digest, self.scope.digest)
        self.assertEqual(persisted[0].granted_by, RELEVANCE_AUTHORIZATION_ACTOR_ID)
        self.assertIs(persisted[0].status, ScopedPermissionGrantStatus.ACTIVE)
        self.assertEqual(self._event_count(SCOPED_PERMISSION_GRANTED_EVENT_TYPE), 1)

        first_revoke = self._revoke()
        second_revoke = self._revoke()

        self.assertIs(
            first_revoke.routes[0].state,
            RelevanceAuthorizationRouteState.PERMISSION_NEEDED,
        )
        self.assertIs(
            second_revoke.routes[0].state,
            RelevanceAuthorizationRouteState.PERMISSION_NEEDED,
        )
        persisted = self._records()
        self.assertEqual(len(persisted), 1)
        self.assertIs(persisted[0].status, ScopedPermissionGrantStatus.REVOKED)
        self.assertEqual(persisted[0].revoked_by, RELEVANCE_AUTHORIZATION_ACTOR_ID)
        self.assertEqual(self._event_count(SCOPED_PERMISSION_REVOKED_EVENT_TYPE), 1)
        self.assertTrue(
            all(call["caller_coordinate"] == _CALLER_COORDINATE for call in self.inspector.calls)
        )

    def test_stale_or_wrong_scope_digest_is_rejected_without_mutation(self) -> None:
        with self.assertRaisesRegex(
            RelevanceAuthorizationCeremonyConflict,
            "no longer current",
        ):
            self.ceremony.grant(
                focus_session_id="00000000-0000-4000-8000-000000000001",
                focus_turn_id=None,
                source_plugin_id=self.source_plugin_id,
                authority_scope_digest=_digest("stale-client-scope"),
                authorize_exact_scope=True,
                caller_coordinate=_CALLER_COORDINATE,
            )

        self.assertEqual(self._records(), ())
        self.assertEqual(self._event_count(SCOPED_PERMISSION_GRANTED_EVENT_TYPE), 0)

    def test_missing_source_is_not_conflated_with_a_scope_conflict(self) -> None:
        ceremony = RelevanceAuthorizationCeremony(
            inspector=_EmptyInspector(),
            change_authority=self._change_authority,
        )

        with self.assertRaisesRegex(
            RelevanceAuthorizationCeremonyNotFound,
            "source was not found",
        ):
            ceremony.revoke(
                focus_session_id="00000000-0000-4000-8000-000000000001",
                focus_turn_id=None,
                source_plugin_id=self.source_plugin_id,
                authority_scope_digest=self.scope.digest,
                revoke_exact_scope=True,
                caller_coordinate=_CALLER_COORDINATE,
            )

        self.assertEqual(self._records(), ())

    def _change_authority(self, scope, active):
        with SQLiteDatabaseSessionFactory(database_path(self.home)).existing() as connection:
            service = ScopedPermissionGrantService(
                grants=SQLiteScopedPermissionGrantStore(connection),
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            )
            operation = service.grant if active else service.revoke
            operation(
                caller_plugin_id=SPATIAL_RELEVANCE_CALLER_PLUGIN_ID,
                capability_name=RELEVANCE_QUERY_CAPABILITY_NAME,
                risk_class=RELEVANCE_QUERY_REQUIRED_RISK_CLASS,
                authority_scope_schema_id=RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
                authority_scope_digest=scope.digest,
                actor_id=RELEVANCE_AUTHORIZATION_ACTOR_ID,
                **({"authority_scope": scope.payload} if active else {}),
            )

    def _grant(self) -> RelevanceAuthorizationInspection:
        return self.ceremony.grant(
            focus_session_id="00000000-0000-4000-8000-000000000001",
            focus_turn_id="00000000-0000-4000-8000-000000000002",
            source_plugin_id=self.source_plugin_id,
            authority_scope_digest=self.scope.digest,
            authorize_exact_scope=True,
            caller_coordinate=_CALLER_COORDINATE,
        )

    def _revoke(self) -> RelevanceAuthorizationInspection:
        return self.ceremony.revoke(
            focus_session_id="00000000-0000-4000-8000-000000000001",
            focus_turn_id="00000000-0000-4000-8000-000000000002",
            source_plugin_id=self.source_plugin_id,
            authority_scope_digest=self.scope.digest,
            revoke_exact_scope=True,
            caller_coordinate=_CALLER_COORDINATE,
        )

    def _records(self):
        return read_scoped_permission_grants(
            database_path(self.home),
            caller_plugin_id=SPATIAL_RELEVANCE_CALLER_PLUGIN_ID,
            capability_name=RELEVANCE_QUERY_CAPABILITY_NAME,
            risk_class=RELEVANCE_QUERY_REQUIRED_RISK_CLASS,
            authority_scope_schema_id=RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
            authority_scope_digest=self.scope.digest,
        )

    def _event_count(self, event_type: str) -> int:
        with closing(connect_existing_database(database_path(self.home))) as connection:
            return sum(
                event.event_type == event_type
                for event in SQLiteEventStore(connection).list_events()
            )


class _GrantAwareInspector:
    def __init__(self, *, app_home: Path, scope: RelevanceQueryAuthorityScope) -> None:
        self._app_home = app_home
        self._scope = scope
        self.calls: list[dict[str, object]] = []

    def inspect_authorization(self, **kwargs: object) -> RelevanceAuthorizationInspection:
        self.calls.append(kwargs)
        records = read_scoped_permission_grants(
            database_path(self._app_home),
            caller_plugin_id=SPATIAL_RELEVANCE_CALLER_PLUGIN_ID,
            capability_name=RELEVANCE_QUERY_CAPABILITY_NAME,
            risk_class=RELEVANCE_QUERY_REQUIRED_RISK_CLASS,
            authority_scope_schema_id=RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
            authority_scope_digest=self._scope.digest,
            status=ScopedPermissionGrantStatus.ACTIVE,
            limit=2,
        )
        matching_grant = None if not records else records[0].to_grant()
        state = (
            RelevanceAuthorizationRouteState.PERMISSION_NEEDED
            if matching_grant is None
            else RelevanceAuthorizationRouteState.AUTHORIZED
        )
        return RelevanceAuthorizationInspection(
            routes=(
                RelevanceAuthorizationRouteInspection(
                    source_plugin_id=self._scope.payload["source"]["plugin_id"],
                    authority_id=self._scope.payload["authority"]["authority_id"],
                    authority_mode_id=self._scope.payload["authority"]["mode_id"],
                    route_kind=RelevanceRouteKind(self._scope.payload["route_kind"]),
                    state=state,
                    authority_scope=self._scope,
                    authority_scope_digest=self._scope.digest,
                    disclosure_class=self._scope.disclosure_class,
                    destination_id=self._scope.payload["destination"]["destination_id"],
                    data_egress_class=self._scope.payload["destination"]["egress_class"],
                    matching_active_grant=matching_grant,
                ),
            )
        )


class _EmptyInspector:
    def inspect_authorization(self, **_: object) -> RelevanceAuthorizationInspection:
        return RelevanceAuthorizationInspection(routes=())


def _scope() -> RelevanceQueryAuthorityScope:
    payload = _authority_query_request()["authority_scope"]
    return RelevanceQueryAuthorityScope.from_payload(payload)


def _digest(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


if __name__ == "__main__":
    unittest.main()

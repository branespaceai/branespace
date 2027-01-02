"""Existing authority owners against SQLite and an explicit disposable PostgreSQL."""

import os
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Event
from unittest.mock import patch

from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.governance.authority.composition import (
    SQLiteAuthorityStorageProvider,
)
from branespace.kernel.domain.governance.permissions import PermissionGrantStatus, RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantStatus,
    scoped_authority_scope_digest,
)
from branespace.kernel.domain.substrate.connections import (
    ConnectionOrigin,
    ConnectionValidationError,
)
from branespace.kernel.domain.substrate.secrets import SecretValue
from branespace.kernel.ports.governance.authority_storage import AuthorityStorageError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.connections.service import ConnectionLifecycleService
from branespace.kernel.services.permissions.grants import PermissionGrantService
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.support.substrate.home import sqlite_schema_home

KEY = dict(
    caller_plugin_id="fixture.agent", capability_name="model.infer", risk_class=RiskClass.HIGH
)
SCOPE = {"provider_id": "fixture.provider", "purpose": "response", "model": "Fixture-Model"}
SCOPED_KEY = dict(
    **KEY,
    authority_scope_schema_id="model.authority.v1",
    authority_scope_digest=scoped_authority_scope_digest(SCOPE),
)
SNAPSHOT = dict(
    connection_id="conn_" + "a" * 32,
    display_name="Fixture model",
    connection_type_id="fixture.model",
    declaring_plugin_id="fixture.provider",
    connection_type_digest="sha256:" + "a" * 64,
    settings={"region": "local"},
    secret_refs={"api_key": "env:BRANESPACE_FIXTURE_API_KEY"},
)
ORIGIN = ConnectionOrigin(surface="cli", authority="trusted_local_command")


class AuthorityStorageContract:
    def setUp(self):
        self.session = self.enterContext(self.provider.session())

    def authority_events(self):
        return tuple(
            event
            for event in self.session.events.list_events()
            if event.source in {"kernel.permissions", "kernel.connections"}
        )

    def service(self, kind, session=None):
        session = session or self.session
        classes = {
            "grant": (PermissionGrantService, "grants"),
            "scoped": (ScopedPermissionGrantService, "scoped_grants"),
            "connection": (ConnectionLifecycleService, "connections"),
        }
        cls, attribute = classes[kind]
        return cls(
            **{("connections" if kind == "connection" else "grants"): getattr(session, attribute)},
            events=session.events,
            transactions=session,
        )

    def grant_scoped(self, session=None):
        return self.service("scoped", session).grant(
            **SCOPED_KEY, authority_scope=SCOPE, actor_id="owner"
        )

    def create_connection(self, session=None, **overrides):
        return self.service("connection", session).create(
            **(SNAPSHOT | overrides), origin=ORIGIN, actor_id="owner"
        )

    def test_grant_revoke_regrant_idempotency_and_exact_keys_survive_reopen(self):
        service = self.service("grant")
        first = service.grant(**KEY, actor_id="owner")
        self.assertEqual(service.grant(**KEY, actor_id="other"), first)
        self.assertEqual(len(self.authority_events()), 1)
        revoked = service.revoke(**KEY, actor_id="owner")
        self.assertFalse(revoked.already_revoked)
        self.assertTrue(service.revoke(**KEY, actor_id="other").already_revoked)
        again = service.grant(**KEY, actor_id="owner")
        self.assertIs(again.status, PermissionGrantStatus.ACTIVE)
        self.assertEqual(len(self.authority_events()), 3)
        case_key = KEY | {"caller_plugin_id": "Fixture.agent"}
        service.grant(**case_key, actor_id="owner")
        with self.provider.session(readonly=True) as reopened, reopened.read_snapshot():
            self.assertEqual(reopened.grants.get(**KEY), again)
            self.assertEqual(len(reopened.grants.list_active_grants()), 2)
            self.assertIsNone(reopened.grants.get(**(KEY | {"risk_class": RiskClass.LOW})))

    def test_all_service_mutations_roll_back_when_event_append_fails(self):
        for kind, operation in (
            ("grant", lambda: self.service("grant").grant(**KEY, actor_id="owner")),
            ("scoped", self.grant_scoped),
            ("connection", self.create_connection),
        ):
            with (
                self.subTest(kind=kind),
                patch.object(self.session.events, "append", side_effect=RuntimeError("fixture")),
                self.assertRaises(RuntimeError),
            ):
                operation()
            self.assertIsNone(self.session.grants.get(**KEY))
            self.assertIsNone(self.session.scoped_grants.get(**SCOPED_KEY))
            self.assertIsNone(self.session.connections.get(SNAPSHOT["connection_id"]))
            self.assertEqual(self.authority_events(), ())

    def test_connection_projection_drift_fails_before_credential_read(self):
        self.create_connection()
        with self.session.transaction():
            self.session._connection.execute("UPDATE connections SET display_name = 'tampered'")
        with self.assertRaises(ConnectionValidationError):
            self.session.connections.get_active_with_event_revision(SNAPSHOT["connection_id"])

    def test_connection_revision_reader_owns_snapshot_across_concurrent_update(self):
        first = self.create_connection()
        _, revision = self.session.connections.get_active_with_event_revision(first.connection_id)
        with self.provider.session() as writer:
            original_get = self.session.connections.get

            def read_then_update(connection_id):
                record = original_get(connection_id)
                self.service("connection", writer).update(
                    **(SNAPSHOT | {"display_name": "Concurrent update"}),
                    origin=ORIGIN,
                    actor_id="owner",
                )
                return record

            with patch.object(self.session.connections, "get", side_effect=read_then_update):
                self.assertEqual(
                    self.session.connections.get_active_with_event_revision(first.connection_id),
                    (first, revision),
                )
        self.assertEqual(
            self.session.connections.get(first.connection_id).display_name, "Concurrent update"
        )

    def test_raw_secret_values_are_rejected_without_projection_or_event(self):
        for field in ("settings", "secret_refs"):
            with self.subTest(field=field), self.assertRaises((ValueError, TypeError)):
                self.create_connection(**{field: {"api_key": SecretValue("fixture-sensitive")}})
        self.assertEqual(self.session.connections.list_records(), ())
        self.assertEqual(self.authority_events(), ())

    def test_concurrent_services_commit_one_grant_and_event(self):
        def grant(_):
            with self.provider.session() as session:
                return self.service("grant", session).grant(**KEY, actor_id="owner")

        with ThreadPoolExecutor(max_workers=3) as workers:
            records = tuple(workers.map(grant, range(3)))
        self.assertEqual(records, (records[0],) * 3)
        self.assertEqual(len(self.authority_events()), 1)


class SQLiteAuthorityStorageTests(AuthorityStorageContract, unittest.TestCase):
    parameter = "?"

    def setUp(self):
        home = sqlite_schema_home(self.enterContext(tempfile.TemporaryDirectory()))
        self.provider = SQLiteAuthorityStorageProvider(database_path(home))
        super().setUp()

    def test_connection_revision_reader_owns_snapshot_across_concurrent_update(self):
        # DELETE journaling blocks the writer's commit until this reader ends.
        # Exercise that actual policy with a bounded independent writer.
        first = self.create_connection()
        _, revision = self.session.connections.get_active_with_event_revision(first.connection_id)
        ready, start, appended = Event(), Event(), Event()

        def update():
            with self.provider.session() as writer:
                append = writer.events.append

                def record_event(**kwargs):
                    event = append(**kwargs)
                    appended.set()
                    return event

                ready.set()
                if not start.wait(3):
                    raise RuntimeError("reader did not start")
                with patch.object(writer.events, "append", side_effect=record_event):
                    return self.service("connection", writer).update(
                        **(SNAPSHOT | {"display_name": "Concurrent update"}),
                        origin=ORIGIN,
                        actor_id="owner",
                    )

        with ThreadPoolExecutor(max_workers=1) as worker:
            pending = worker.submit(update)
            self.assertTrue(ready.wait(3))
            original_get = self.session.connections.get

            def read_then_update(connection_id):
                record = original_get(connection_id)
                self.assertTrue(self.session._connection.in_transaction)
                start.set()
                self.assertTrue(appended.wait(3))
                self.assertFalse(pending.done())
                return record

            with patch.object(self.session.connections, "get", side_effect=read_then_update):
                self.assertEqual(
                    self.session.connections.get_active_with_event_revision(first.connection_id),
                    (first, revision),
                )
            self.assertEqual(pending.result(timeout=3).display_name, "Concurrent update")


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLAuthorityStorageTests(AuthorityStorageContract, unittest.TestCase):
    parameter = "%s"

    def setUp(self):
        from branespace.data_layer.postgresql.database.connection import PostgreSQLDestination
        from branespace.data_layer.postgresql.database.schema import initialize_conversation_proof
        from branespace.data_layer.postgresql.governance.composition.session import (
            PostgreSQLAuthorityProofProvider,
        )

        credentials = dict(
            line.split("=", 1)
            for line in Path(os.environ["BRANESPACE_TEST_POSTGRES_ENV"]).read_text().splitlines()
            if line and not line.startswith("#")
        )
        destination = PostgreSQLDestination(
            host="127.0.0.1",
            port=int(os.environ["BRANESPACE_TEST_POSTGRES_PORT"]),
            database=credentials["POSTGRES_DB"],
            user=credentials["POSTGRES_USER"],
            namespace="rd_authority_" + uuid.uuid4().hex,
            password=lambda: credentials["POSTGRES_PASSWORD"],
            local_tcp=True,
        )
        self.provider = PostgreSQLAuthorityProofProvider(
            destination, initialize_conversation_proof(destination)
        )
        super().setUp()

    def test_scoped_inventory_uses_latest_event_for_each_exact_key(self):
        service = self.service("scoped")
        keys = [
            SCOPED_KEY | {"authority_scope_schema_id": name}
            for name in ("A.scope.v1", "a.scope.v1")
        ]
        first, second = [
            service.grant(**key, authority_scope=SCOPE, actor_id="owner") for key in keys
        ]
        other = keys[0] | {"caller_plugin_id": "Fixture.agent"}
        service.grant(**other, authority_scope=SCOPE, actor_id="owner")

        def inventory(status=ScopedPermissionGrantStatus.ACTIVE, limit=2):
            return self.session.scoped_grants.list_current_grants(**KEY, status=status, limit=limit)

        self.assertEqual(inventory(), (first, second))
        self.assertEqual(inventory(limit=1), (first,))
        self.assertEqual(
            self.session.scoped_grants.list_current_grants(
                **KEY,
                status=ScopedPermissionGrantStatus.ACTIVE,
                limit=1,
                authority_scope_schema_id=keys[1]["authority_scope_schema_id"],
            ),
            (second,),
        )
        revoked = service.revoke(**keys[0], actor_id="owner").record
        self.assertEqual(inventory(), (second,))
        self.assertEqual(inventory(ScopedPermissionGrantStatus.REVOKED), (revoked,))
        again = service.grant(**keys[0], authority_scope=SCOPE, actor_id="owner")
        self.assertEqual(inventory(), (again, second))
        self.assertEqual(inventory(ScopedPermissionGrantStatus.REVOKED), ())

    def test_exact_store_identity_is_required(self):
        wrong = replace(self.provider, expected_store_id=str(uuid.uuid4()))
        with self.assertRaises(AuthorityStorageError), wrong.session():
            self.fail("foreign namespace admitted")

    def test_revision_reads_reject_unserialized_read_committed(self):
        self.grant_scoped()
        self.create_connection()
        self.session._connection.execute("BEGIN ISOLATION LEVEL READ COMMITTED")
        try:
            with self.assertRaises(TransactionScopeError):
                self.session.scoped_grants.get_current_with_event_revision(**SCOPED_KEY)
            with self.assertRaises(TransactionScopeError):
                self.session.scoped_grants.get_current_set_with_event_revisions(
                    grants=(ScopedPermissionGrant(**SCOPED_KEY),),
                )
            with self.assertRaises(TransactionScopeError):
                self.session.scoped_grants.list_current_grants(
                    **KEY, status=ScopedPermissionGrantStatus.ACTIVE, limit=1
                )
            with self.assertRaises(TransactionScopeError):
                self.session.connections.get_active_with_event_revision(SNAPSHOT["connection_id"])
        finally:
            self.session._connection.execute("ROLLBACK")

    def test_mutations_require_exact_live_transaction_owner(self):
        from branespace.data_layer.postgresql.governance.permissions.grants import (
            PostgreSQLPermissionGrantStore,
        )
        from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork

        calls = (
            lambda: self.session.grants.grant(**KEY, granted_by="owner"),
            lambda: self.session.grants.revoke(**KEY, revoked_by="owner"),
            lambda: self.session.scoped_grants.grant(
                **SCOPED_KEY, authority_scope=SCOPE, granted_by="owner"
            ),
            lambda: self.session.scoped_grants.revoke(**SCOPED_KEY, revoked_by="owner"),
            lambda: self.session.connections.create(**SNAPSHOT),
            lambda: self.session.connections.update(**SNAPSHOT),
            lambda: self.session.connections.mark_disabled(connection_id=SNAPSHOT["connection_id"]),
            lambda: self.session.connections.mark_deleted(connection_id=SNAPSHOT["connection_id"]),
            lambda: self.session.connections.set_global_default(
                connection_type_id=SNAPSHOT["connection_type_id"],
                connection_id=SNAPSHOT["connection_id"],
            ),
        )
        for call in calls:
            with self.assertRaises(TransactionScopeError):
                call()
        foreign = PostgreSQLPermissionGrantStore(
            self.session._connection, PostgreSQLUnitOfWork(self.session._connection)
        )
        with self.session.transaction(), self.assertRaises(TransactionScopeError):
            foreign.grant(**KEY, granted_by="owner")

    def test_read_snapshot_keeps_grant_event_and_connection_revision_coherent(self):
        self.grant_scoped()
        self.create_connection()
        with self.provider.session(readonly=True) as reader, reader.read_snapshot():
            before_grant = reader.scoped_grants.get_current_with_event_revision(**SCOPED_KEY)
            before_list = reader.scoped_grants.list_current_grants(
                **KEY, status=ScopedPermissionGrantStatus.ACTIVE, limit=1
            )
            before_connection = reader.connections.get_active_with_event_revision(
                SNAPSHOT["connection_id"]
            )
            self.service("scoped").revoke(**SCOPED_KEY, actor_id="owner")
            self.service("connection").disable(
                connection_id=SNAPSHOT["connection_id"], origin=ORIGIN, actor_id="owner"
            )
            self.assertEqual(
                reader.scoped_grants.get_current_with_event_revision(**SCOPED_KEY), before_grant
            )
            self.assertEqual(
                reader.scoped_grants.list_current_grants(
                    **KEY, status=ScopedPermissionGrantStatus.ACTIVE, limit=1
                ),
                before_list,
            )
            self.assertEqual(
                reader.connections.get_active_with_event_revision(SNAPSHOT["connection_id"]),
                before_connection,
            )
        after, revision = self.session.scoped_grants.get_current_with_event_revision(**SCOPED_KEY)
        self.assertEqual(
            self.session.scoped_grants.list_current_grants(
                **KEY, status=ScopedPermissionGrantStatus.ACTIVE, limit=1
            ),
            (),
        )
        self.assertIs(after.status, ScopedPermissionGrantStatus.REVOKED)
        self.assertGreater(revision, before_grant[1])

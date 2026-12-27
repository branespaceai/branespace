"""Existing authority owners against SQLite and an explicit disposable PostgreSQL."""

import os
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from pathlib import Path
from threading import Event
from unittest.mock import patch

from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.governance.authority.composition import (
    SQLiteAuthorityStorageProvider,
)
from branespace.kernel.domain.governance.permissions import PermissionGrantStatus, RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
    ScopedPermissionGrant,
    ScopedPermissionGrantStatus,
    scoped_authority_scope_digest,
)
from branespace.kernel.domain.substrate.connections import (
    ConnectionOrigin,
    ConnectionStatus,
    ConnectionValidationError,
)
from branespace.kernel.domain.substrate.secrets import SecretValue
from branespace.kernel.ports.governance.authority_storage import AuthorityStorageError
from branespace.kernel.ports.governance.permissions import ScopedPermissionGrantReadError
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

    def test_scoped_revision_fences_regrant_even_when_timestamps_match(self):
        first = self.grant_scoped()
        _, revision = self.session.scoped_grants.get_current_with_event_revision(**SCOPED_KEY)
        self.service("scoped").revoke(**SCOPED_KEY, actor_id="owner")
        self.grant_scoped()
        # Deliberately equal timestamps cannot conceal a revoke/regrant cycle.
        with self.session.transaction():
            self.session._connection.execute(
                "UPDATE scoped_permission_grants SET granted_at = " + self.parameter,
                (first.granted_at,),
            )
        with self.provider.session(readonly=True) as reopened, reopened.read_snapshot():
            current, after = reopened.scoped_grants.get_current_with_event_revision(**SCOPED_KEY)
            self.assertEqual(current.granted_at, first.granted_at)
            self.assertGreater(after, revision)
            self.assertIs(current.status, ScopedPermissionGrantStatus.ACTIVE)
            self.assertEqual(
                reopened.scoped_grants.get_current_with_event_revision(
                    **(SCOPED_KEY | {"caller_plugin_id": "Fixture.agent"})
                ),
                (None, None),
            )

    def test_scoped_revision_rejects_noncanonical_projection_and_wrong_source(self):
        self.grant_scoped()
        with self.session.transaction():
            self.session.events.append(
                event_type=SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
                source="fixture.foreign",
                actor_id="owner",
                payload={**SCOPED_KEY, "risk_class": "high", "authority_scope": SCOPE},
            )
        with self.assertRaises(ScopedPermissionGrantReadError):
            self.session.scoped_grants.get_current_with_event_revision(**SCOPED_KEY)

    def test_scoped_projection_without_canonical_event_is_not_authority(self):
        with self.session.transaction():
            self.session.scoped_grants.grant(
                **SCOPED_KEY, authority_scope=SCOPE, granted_by="owner"
            )
        with self.assertRaises(ScopedPermissionGrantReadError):
            self.session.scoped_grants.get_current_with_event_revision(**SCOPED_KEY)

    def test_scoped_set_reads_exact_keys_and_missing_evidence_in_one_call(self):
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        first = self.grant_scoped()
        wanted = (
            first.to_grant(),
            ScopedPermissionGrant(
                **(
                    SCOPED_KEY
                    | {
                        "caller_plugin_id": "Fixture.agent",
                    }
                )
            ),
        )
        with self.session.transaction():
            store = self.session.scoped_grants
            expected = tuple(store.get_current_with_event_revision(**asdict(key)) for key in wanted)
            meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
            with meter.enabled(), meter.measure("grant_set"):
                observed = store.get_current_set_with_event_revisions(grants=wanted)
            self.assertEqual(observed, expected)
            self.assertEqual(observed[1], (None, None))
            report = meter.report()
            self.assertTrue(report["valid"])
            self.assertEqual(report["windows"]["grant_set"]["product"]["execute"], 1)
        self.service("scoped").revoke(**SCOPED_KEY, actor_id="owner")
        revoked = store.get_current_set_with_event_revisions(grants=wanted)
        self.assertIs(revoked[0][0].status, ScopedPermissionGrantStatus.REVOKED)
        self.assertGreater(revoked[0][1], observed[0][1])

    def test_scoped_set_chunks_the_complete_ordered_set_without_truncation(self):
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        records = []
        for index in range(17):
            payload = {**SCOPE, "model": f"fixture-{index}"}
            records.append(
                self.service("scoped").grant(
                    **(
                        SCOPED_KEY
                        | {"authority_scope_digest": scoped_authority_scope_digest(payload)}
                    ),
                    authority_scope=payload,
                    actor_id="owner",
                )
            )
        wanted = tuple(record.to_grant() for record in reversed(records))
        store = self.session.scoped_grants
        with self.session.transaction():
            meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
            with meter.enabled(), meter.measure("grant_set"):
                result = store.get_current_set_with_event_revisions(grants=wanted)
                self.assertEqual(store.get_current_set_with_event_revisions(grants=()), ())
            self.assertEqual(tuple(record for record, _ in result), tuple(reversed(records)))
            report = meter.report()
            self.assertTrue(report["valid"])
            self.assertEqual(report["windows"]["grant_set"]["product"]["execute"], 3)
        for invalid in (list(wanted), wanted[:1] * 2, (None,)):
            with (
                self.subTest(kind=type(invalid).__name__),
                self.assertRaises(ScopedPermissionGrantReadError),
            ):
                store.get_current_set_with_event_revisions(grants=invalid)

    def test_scoped_set_preserves_a_substituted_single_key_reader(self):
        first = self.grant_scoped()
        store = self.session.scoped_grants
        with (
            self.session.read_snapshot(),
            patch.object(
                store,
                "get_current_with_event_revision",
                wraps=store.get_current_with_event_revision,
            ) as reader,
        ):
            result = store.get_current_set_with_event_revisions(grants=(first.to_grant(),))
            self.assertEqual(result[0][0], first)
            reader.assert_called_once_with(**SCOPED_KEY)

    def test_scoped_set_preserves_rebound_reader_and_validator_refusals(self):
        first = self.grant_scoped()
        store = self.session.scoped_grants
        with self.provider.session(readonly=True) as other:
            foreign = other.scoped_grants
        refused = (ScopedPermissionGrantReadError, TransactionScopeError)
        with self.session.read_snapshot():
            for name in (
                "get_current_with_event_revision",
                "_read_current_grant",
                "_read_current_with_event_revision",
            ):
                if not hasattr(store, name):
                    continue
                with self.subTest(reader=name), patch.object(store, name, getattr(foreign, name)):
                    with self.assertRaises(refused):
                        store.get_current_with_event_revision(**SCOPED_KEY)
                    with self.assertRaises(refused):
                        store.get_current_set_with_event_revisions(grants=(first.to_grant(),))
            rows = getattr(store, "_rows", None)
            if rows is not None:
                foreign._rows.keys = ()
                with patch.object(rows, "validate", foreign._rows.validate):
                    with self.assertRaises(ScopedPermissionGrantReadError):
                        store.get_current_with_event_revision(**SCOPED_KEY)
                    with self.assertRaises(ScopedPermissionGrantReadError):
                        store.get_current_set_with_event_revisions(grants=(first.to_grant(),))

    def test_scoped_set_rejects_noncanonical_evidence_in_any_member(self):
        first = self.grant_scoped()
        key = SCOPED_KEY | {"caller_plugin_id": "fixture.orphan"}
        with self.session.transaction():
            orphan = self.session.scoped_grants.grant(
                **key, authority_scope=SCOPE, granted_by="owner"
            )
        for wanted in (
            (first.to_grant(), orphan.to_grant()),
            (orphan.to_grant(), first.to_grant()),
        ):
            with (
                self.subTest(first=wanted[0].caller_plugin_id),
                self.assertRaises(ScopedPermissionGrantReadError),
            ):
                self.session.scoped_grants.get_current_set_with_event_revisions(grants=wanted)

    def test_scoped_enumeration_filters_exactly_and_returns_bounded_canonical_order(self):
        service = self.service("scoped")
        records = []
        for model in ("alpha", "beta", "gamma"):
            payload = {**SCOPE, "model": model}
            key = {**SCOPED_KEY, "authority_scope_digest": scoped_authority_scope_digest(payload)}
            records.append(service.grant(**key, authority_scope=payload, actor_id="owner"))
        service.grant(
            **(SCOPED_KEY | {"caller_plugin_id": "Fixture.agent"}),
            authority_scope=SCOPE,
            actor_id="owner",
        )
        self.grant_scoped()
        service.revoke(**SCOPED_KEY, actor_id="owner")
        expected = tuple(sorted(records, key=lambda record: record.authority_scope_digest))
        with self.session.read_snapshot():
            self.assertEqual(
                self.session.scoped_grants.list_current_grants(
                    **KEY, status=ScopedPermissionGrantStatus.ACTIVE, limit=2
                ),
                expected[:2],
            )
            self.assertEqual(
                self.session.scoped_grants.list_current_grants(
                    **KEY, status=ScopedPermissionGrantStatus.ACTIVE, limit=4
                ),
                expected,
            )
            (revoked,) = self.session.scoped_grants.list_current_grants(
                **KEY, status=ScopedPermissionGrantStatus.REVOKED, limit=4
            )
            self.assertEqual(revoked.authority_scope_digest, SCOPED_KEY["authority_scope_digest"])

    def test_scoped_enumeration_rejects_projection_without_canonical_fact(self):
        with self.session.transaction():
            self.session.scoped_grants.grant(
                **SCOPED_KEY, authority_scope=SCOPE, granted_by="owner"
            )
        with self.assertRaises(ScopedPermissionGrantReadError):
            self.session.scoped_grants.list_current_grants(
                **KEY, status=ScopedPermissionGrantStatus.ACTIVE, limit=2
            )

    def test_scoped_enumeration_does_not_ignore_latest_wrong_source(self):
        self.grant_scoped()
        with self.session.transaction():
            self.session.events.append(
                event_type=SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
                source="fixture.foreign",
                actor_id="owner",
                payload={**SCOPED_KEY, "risk_class": "high", "authority_scope": SCOPE},
            )
        with self.assertRaises(ScopedPermissionGrantReadError):
            self.session.scoped_grants.list_current_grants(
                **KEY, status=ScopedPermissionGrantStatus.ACTIVE, limit=2
            )

    def test_scoped_enumeration_rejects_unbounded_or_invalid_filters(self):
        values = dict(**KEY, status=ScopedPermissionGrantStatus.ACTIVE, limit=2)
        for key, invalid in (
            ("limit", None),
            ("limit", 0),
            ("limit", -1),
            ("limit", True),
            ("caller_plugin_id", None),
            ("capability_name", " "),
            ("risk_class", None),
            ("status", None),
        ):
            with (
                self.subTest(field=key, invalid=invalid),
                self.assertRaises(ScopedPermissionGrantReadError),
            ):
                self.session.scoped_grants.list_current_grants(**{**values, key: invalid})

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

    def test_connection_lifecycle_defaults_and_current_event_revision(self):
        service = self.service("connection")
        first = self.create_connection()
        current, revision = self.session.connections.get_active_with_event_revision(
            first.connection_id
        )
        self.assertEqual(current, first)
        default = service.set_global_default(
            connection_type_id=first.connection_type_id,
            connection_id=first.connection_id,
            origin=ORIGIN,
            actor_id="owner",
        )
        self.assertEqual(default.connection_id, first.connection_id)
        changed = service.update(
            **(SNAPSHOT | {"display_name": "Changed"}), origin=ORIGIN, actor_id="owner"
        )
        current, after = self.session.connections.get_active_with_event_revision(
            first.connection_id
        )
        self.assertEqual(current, changed)
        self.assertGreater(after, revision)
        with self.provider.session(readonly=True) as reopened, reopened.read_snapshot():
            self.assertEqual(
                reopened.connections.get(first.connection_id).secret_refs, SNAPSHOT["secret_refs"]
            )
            self.assertEqual(
                reopened.connections.get_global_default(first.connection_type_id), default
            )
        service.disable(connection_id=first.connection_id, origin=ORIGIN, actor_id="owner")
        with self.assertRaises(ConnectionValidationError):
            self.session.connections.get_active_with_event_revision(first.connection_id)
        self.assertTrue(
            service.disable(
                connection_id=first.connection_id, origin=ORIGIN, actor_id="owner"
            ).already_disabled
        )
        with self.assertRaises(ConnectionValidationError):
            service.set_global_default(
                connection_type_id=first.connection_type_id,
                connection_id=first.connection_id,
                origin=ORIGIN,
                actor_id="owner",
            )
        service.delete(connection_id=first.connection_id, origin=ORIGIN, actor_id="owner")
        self.assertIs(
            self.session.connections.get(first.connection_id).status, ConnectionStatus.DELETED
        )
        with self.assertRaises(ConnectionValidationError):
            service.update(**SNAPSHOT, origin=ORIGIN, actor_id="owner")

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

    def test_projection_json_duplicate_keys_are_not_reinterpreted(self):
        self.create_connection()
        with self.session.transaction():
            self.session._connection.execute(
                "UPDATE connections SET settings_json = " + self.parameter,
                ('{"region":"local","region":"foreign"}',),
            )
        with self.assertRaises(ConnectionValidationError):
            self.session.connections.get(SNAPSHOT["connection_id"])

    def test_existing_authority_survives_failed_revoke_and_connection_update(self):
        grant = self.grant_scoped()
        connection = self.create_connection()
        before = self.authority_events()
        operations = (
            lambda: self.service("scoped").revoke(**SCOPED_KEY, actor_id="owner"),
            lambda: self.service("connection").update(
                **(SNAPSHOT | {"display_name": "Rejected"}), origin=ORIGIN, actor_id="owner"
            ),
            lambda: self.service("connection").disable(
                connection_id=connection.connection_id, origin=ORIGIN, actor_id="owner"
            ),
            lambda: self.service("connection").delete(
                connection_id=connection.connection_id, origin=ORIGIN, actor_id="owner"
            ),
            lambda: self.service("connection").set_global_default(
                connection_id=connection.connection_id,
                connection_type_id=connection.connection_type_id,
                origin=ORIGIN,
                actor_id="owner",
            ),
        )
        for operation in operations:
            with (
                patch.object(self.session.events, "append", side_effect=RuntimeError("fixture")),
                self.assertRaises(RuntimeError),
            ):
                operation()
            self.assertEqual(self.session.scoped_grants.get(**SCOPED_KEY), grant)
            self.assertEqual(self.session.connections.get(connection.connection_id), connection)
            self.assertIsNone(
                self.session.connections.get_global_default(connection.connection_type_id)
            )
            self.assertEqual(self.authority_events(), before)

    def test_raw_secret_values_are_rejected_without_projection_or_event(self):
        for field in ("settings", "secret_refs"):
            with self.subTest(field=field), self.assertRaises((ValueError, TypeError)):
                self.create_connection(**{field: {"api_key": SecretValue("fixture-sensitive")}})
        self.assertEqual(self.session.connections.list_records(), ())
        self.assertEqual(self.authority_events(), ())

    def test_foreign_participants_are_rejected_for_write_and_read(self):
        with self.provider.session() as other:
            original = self.session.scoped_grants
            self.session.scoped_grants = other.scoped_grants
            try:
                with self.assertRaises(TransactionScopeError), self.session.transaction():
                    self.fail("foreign write participant admitted")
                with self.assertRaises(TransactionScopeError), self.session.read_snapshot():
                    self.fail("foreign read participant admitted")
            finally:
                self.session.scoped_grants = original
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

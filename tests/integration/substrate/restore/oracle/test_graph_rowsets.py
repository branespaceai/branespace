"""Native graph rowsets preserve storage history, large selectors and CLOB values."""

import json
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.substrate.branes import (
    BRANE_CREATED_EVENT_TYPE,
    BRANE_EVENT_SOURCE,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.integration.relevance.storage.fixture import select_initialized_native_provider
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.oracle.test_relevance_contracts import (
    SelectedOracleFixture,
)


class OracleHistoryRowsetTests(OracleRestoreFixture):
    def test_receipt_lookups_follow_the_pin_and_reject_a_new_storage_history(self):
        from branespace.data_layer.oracle.runtime import history

        def observe(pin):
            with (
                self.native.session() as session,
                session.transactions.read_snapshot(),
                patch.object(history, "rows", wraps=history.rows) as read,
            ):
                actual = history.read_current_admission(
                    session.connection,
                    session.transactions,
                    expected_identity=self.identity,
                    expected_history=pin,
                ).history
            read.assert_called_once()
            _, sql, binds = read.call_args.args
            for kind, required in (
                ("anchor", pin is not None and pin.anchor_id is not None),
                ("history", pin is not None and pin.transition_event_id is not None),
            ):
                self.assertEqual(f"storage_{kind}_id" in binds, required)
                self.assertEqual(f"storage_{kind}_touching" in sql, required)
            return actual

        original = observe(None)
        enrolled = self.enroll()
        with self.assertRaises(CoreStorageUnavailable):
            observe(original)
        self.assertEqual(observe(enrolled), enrolled)
        restored = self.publish_next(enrolled)
        with self.assertRaises(CoreStorageUnavailable):
            observe(enrolled)
        self.assertEqual(observe(restored), restored)


class OracleGraphRowsetTests(SelectedOracleFixture):
    def setUp(self):
        super().setUp()
        self.storage = select_initialized_native_provider(
            self, self.storage, engine="oracle", identity=self.identity
        )
        self.assertNotEqual(self.runtime.user, self.runtime.namespace)
        self.assertTrue(self.storage.connection_owner._lifecycle_profile)

    def _warm_connection(self):
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            native = session._connection._lease.connection
            self.assertFalse(session._connection.discarded)
        self.assertTrue(session._fact_cleanup_receipt.confirmed)
        return native

    def test_large_brane_sets_preserve_unicode_order_duplicates_and_missing_ids(self):
        import oracledb

        known = {}
        with self.storage.session() as session, session.transaction():
            for label in ("žluťoučký", "🪐東京"):
                identity = "fixture.graph." + label + "." + str(uuid4())
                event = session.events.append(
                    event_type=BRANE_CREATED_EVENT_TYPE,
                    actor_id="fixture",
                    source=BRANE_EVENT_SOURCE,
                    payload={"brane_id": identity, "brane_type": "fixture.graph"},
                )
                known[identity] = session.branes.create_brane(
                    brane_id=identity, brane_type="fixture.graph", source_event_id=event.id
                )
        first, second = known
        native = self._warm_connection()
        with patch("oracledb.connect", wraps=oracledb.connect) as opened:
            for count in (200, 600):
                with self.subTest(selectors=count):
                    missing = tuple(
                        f"fixture.missing.ž🪐.{index:04d}." + "x" * 32
                        for index in reversed(range(count - 4))
                    )
                    selectors = (second, *missing, first, second, "fixture.missing.final")
                    self.assertEqual(len(selectors), count)
                    unique = tuple(dict.fromkeys(selectors))
                    self.assertGreater(
                        len(json.dumps([(value,) for value in unique], ensure_ascii=True)), 4000
                    )
                    with self.storage.session(readonly=True) as session, session.read_snapshot():
                        self.assertIs(session._connection._lease.connection, native)
                        found = session.branes.get_branes(selectors)
                        self.assertEqual(found, tuple(known.get(value) for value in selectors))
                        self.assertEqual(session.branes.get_branes(()), ())
                        # createlob is an escape method: any call latches this
                        # flag even when the returned locator is not retained.
                        self.assertFalse(session._connection.discarded)
                    self.assertTrue(session._fact_cleanup_receipt.confirmed)
                    self.assertIs(self._warm_connection(), native)
                    self.assertEqual(self.storage.connection_owner.state().owned, 1)
            opened.assert_not_called()
        self.assertEqual(self.storage.connection_owner.state().cleanup_failures, 0)

    def test_unicode_selector_chunks_preserve_escaped_text_and_duplicate_rows(self):
        import oracledb

        from branespace.data_layer.common.agent_custody.graph_sets.rowsets import selector_table
        from branespace.data_layer.oracle.database.statements import rows

        text = "🪐" * 600 + '"\\\n' + "ž" * 300
        self.assertLess(len(text.encode("utf-8")), 4000)
        expected = ((0, text), (1, "O'Reilly\\path\n東京"), (2, text))
        self.assertGreater(len(json.dumps(expected, ensure_ascii=True)), 8000)
        native = self._warm_connection()
        with patch("oracledb.connect", wraps=oracledb.connect) as opened:
            for _ in range(2):
                with self.storage.session(readonly=True) as session, session.read_snapshot():
                    self.assertIs(session._connection._lease.connection, native)
                    cte, parameters = selector_table(
                        "unicode", expected, ("selector_index", "payload"), dialect="oracle"
                    )
                    actual = rows(
                        session._connection,
                        "WITH "
                        + cte
                        + " SELECT selector_index,payload FROM rel_set_unicode ORDER BY selector_index",
                        parameters,
                    )
                    self.assertEqual(
                        actual,
                        tuple(
                            {"selector_index": index, "payload": value} for index, value in expected
                        ),
                    )
                    self.assertFalse(session._connection.discarded)
                self.assertTrue(session._fact_cleanup_receipt.confirmed)
                self.assertIs(self._warm_connection(), native)
            opened.assert_not_called()
        self.assertEqual(self.storage.connection_owner.state().cleanup_failures, 0)

    def test_scoped_risk_binding_preserves_canonical_revocation_and_warm_transport(self):
        import oracledb

        from branespace.kernel.domain.governance.permissions import RiskClass
        from branespace.kernel.domain.governance.scoped_permissions import (
            ScopedPermissionGrantStatus,
            scoped_authority_scope_digest,
        )
        from branespace.kernel.services.permissions.scoped_grants import (
            ScopedPermissionGrantService,
        )

        authority = {"fixture": str(uuid4())}
        key = dict(
            caller_plugin_id="fixture.permission",
            capability_name="fixture.read",
            risk_class=RiskClass.LOW,
            authority_scope_schema_id="fixture.scope.v1",
            authority_scope_digest=scoped_authority_scope_digest(authority),
        )
        native, previous = self._warm_connection(), 0
        with patch("oracledb.connect", wraps=oracledb.connect) as opened:
            for status in (ScopedPermissionGrantStatus.ACTIVE, ScopedPermissionGrantStatus.REVOKED):
                with self.storage.session() as session:
                    self.assertIs(session._connection._lease.connection, native)
                    service = ScopedPermissionGrantService(
                        grants=session.scoped_permissions,
                        events=session.events,
                        transactions=session.transactions,
                    )
                    if status is ScopedPermissionGrantStatus.ACTIVE:
                        service.grant(**key, authority_scope=authority, actor_id="fixture")
                    else:
                        service.revoke(**key, actor_id="fixture")
                    self.assertFalse(session._connection.discarded)
                self.assertTrue(session._fact_cleanup_receipt.confirmed)
                with self.storage.session(readonly=True) as session, session.read_snapshot():
                    self.assertIs(session._connection._lease.connection, native)
                    record, revision = session.scoped_permissions.get_current_with_event_revision(
                        **key
                    )
                    self.assertIs(record.status, status)
                    self.assertIs(record.risk_class, RiskClass.LOW)
                    self.assertEqual(record.authority_scope, authority)
                    self.assertGreater(revision, previous)
                    previous = revision
                    selection = dict(
                        caller_plugin_id=key["caller_plugin_id"],
                        capability_name=key["capability_name"],
                        risk_class=key["risk_class"],
                        status=status,
                        limit=2,
                    )
                    self.assertEqual(
                        session.scoped_permissions.list_current_grants(
                            **selection,
                            authority_scope_schema_id=key["authority_scope_schema_id"],
                        ),
                        (record,),
                    )
                    self.assertEqual(
                        session.scoped_permissions.list_current_grants(
                            **selection,
                            authority_scope_schema_id="fixture.other_scope.v1",
                        ),
                        (),
                    )
                    self.assertFalse(session._connection.discarded)
                self.assertTrue(session._fact_cleanup_receipt.confirmed)
                self.assertIs(self._warm_connection(), native)
            opened.assert_not_called()
        self.assertEqual(self.storage.connection_owner.state().cleanup_failures, 0)

    def _projection_values(self, value):
        # This isolated adapter fixture never invokes or authorizes a command.
        return dict(
            storage_key=uuid4().bytes * 2,
            command_name="fixture.clob_transport",
            command_origin="fixture",
            authority_scope="fixture.clob_transport",
            caller_plugin_id=value,
            idempotency_key=str(uuid4()),
            request_digest="sha256:" + "a" * 64,
            state="in_progress",
            created_at="2026-11-19T00:00:00Z",
            updated_at="2026-11-19T00:00:00Z",
            expires_at="2026-11-20T00:00:00Z",
        )

    def _project_text(self, session, values):
        from branespace.data_layer.oracle.database.records import project

        project(
            session._connection,
            session.transactions,
            "command_idempotency",
            values,
            keys=("storage_key",),
            clob_parameters=("caller_plugin_id",),
        )

    def _read_projection_text(self, session, key):
        from branespace.data_layer.oracle.database.statements import row

        return row(
            session._connection,
            "SELECT caller_plugin_id AS text_value, "
            "CASE WHEN caller_plugin_id IS NULL THEN 1 ELSE 0 END AS is_null, "
            "DBMS_LOB.GETLENGTH(caller_plugin_id) AS text_length "
            "FROM command_idempotency WHERE storage_key=:storage_key",
            {"storage_key": key},
        )

    def test_long_clob_insert_update_and_null_preserve_text_and_warm_transport(self):
        import oracledb

        native = self._warm_connection()
        with patch("oracledb.connect", wraps=oracledb.connect) as opened:
            for initial, updated in (
                ("a" * 40001, "b" * 41003),
                ("🪐ž東京" * 9000, "東京ž🪐" * 9001),
            ):
                self.assertGreater(len(initial), 32767)
                self.assertGreater(len(updated), 32767)
                values = self._projection_values(initial)
                for operation, value in (("insert", initial), ("update", updated), ("null", None)):
                    with self.subTest(operation=operation, unicode=initial.startswith("🪐")):
                        values["caller_plugin_id"] = value
                        with self.storage.session() as session, session.transaction():
                            self.assertIs(session._connection._lease.connection, native)
                            self._project_text(session, values)
                            self.assertFalse(session._connection.discarded)
                        self.assertTrue(session._fact_cleanup_receipt.confirmed)
                        with (
                            self.storage.session(readonly=True) as session,
                            session.read_snapshot(),
                        ):
                            self.assertIs(session._connection._lease.connection, native)
                            found = self._read_projection_text(session, values["storage_key"])
                            self.assertEqual(found["text_value"], value)
                            self.assertEqual(found["is_null"], int(value is None))
                            self.assertFalse(session._connection.discarded)
                        self.assertTrue(session._fact_cleanup_receipt.confirmed)
                        self.assertIs(self._warm_connection(), native)
            opened.assert_not_called()
        self.assertEqual(self.storage.connection_owner.state().cleanup_failures, 0)

    def test_empty_clob_insert_and_updates_preserve_null_distinction_and_warm_transport(self):
        import oracledb

        native = self._warm_connection()
        values = self._projection_values("")
        with patch("oracledb.connect", wraps=oracledb.connect) as opened:
            changes = (("empty_insert", ""), ("null_update", None), ("empty_update", ""))
            for operation, value in changes:
                with self.subTest(operation=operation):
                    values["caller_plugin_id"] = value
                    with self.storage.session() as session, session.transaction():
                        self.assertIs(session._connection._lease.connection, native)
                        self._project_text(session, values)
                        self.assertFalse(session._connection.discarded)
                    self.assertTrue(session._fact_cleanup_receipt.confirmed)
                    with self.storage.session(readonly=True) as session, session.read_snapshot():
                        self.assertIs(session._connection._lease.connection, native)
                        found = self._read_projection_text(session, values["storage_key"])
                        if value is None:
                            self.assertEqual(
                                found, {"text_value": None, "is_null": 1, "text_length": None}
                            )
                        else:
                            # Some native fetch modes represent an empty CLOB
                            # as None; SQL NULL and length remain authoritative.
                            self.assertEqual((found["is_null"], found["text_length"]), (0, 0))
                        self.assertFalse(session._connection.discarded)
                    self.assertTrue(session._fact_cleanup_receipt.confirmed)
                    self.assertIs(self._warm_connection(), native)
                    self.assertEqual(self.storage.connection_owner.state().owned, 1)
            opened.assert_not_called()
        self.assertEqual(self.storage.connection_owner.state().cleanup_failures, 0)

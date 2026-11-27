"""Real SQLite denial projection, bounded cold reads, backfill and rollback."""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from time import time_ns
from uuid import uuid4

from branespace.data_layer.common.authorization_journal.resource.resource_custody import (
    OAuthResourceUseUnavailable,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    load_migrations,
    run_migrations,
)
from branespace.data_layer.sqlite.governance.authorizations.resource_use import (
    require_recipient_current,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.remote.operations import (
    CATALOG_EVENTS,
    catalog_dispatch_fact,
    catalog_rejected_fact,
    catalog_reservation_fact,
)
from tests.contract.tools.remote.test_catalog_operations import dispatch, reservation


class RecipientProjectionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "projection.sqlite3"
        self.database = connect_database(self.path)
        self.addCleanup(self.database.close)
        run_migrations(self.database, load_migrations())
        self.events = SQLiteEventStore(self.database)
        self.reserved = reservation("oauth_bearer")
        self.binding = self.reserved.record.payload["authority_scope"][
            "authorization_binding_digest"
        ]
        self.rejected = catalog_rejected_fact(
            dispatch(self.reserved), diagnostic_code="credential_reflection_blocked"
        )

    def append(self, kind, payload):
        return self.events.append(
            event_type=kind,
            actor_id="local.node.operator",
            source="kernel.agent_tools",
            payload=payload,
        )

    def reserve(self):
        return self.append(CATALOG_EVENTS[0], catalog_reservation_fact(self.reserved.record))

    def test_denial_is_durable_and_exactly_scoped(self):
        self.reserve()
        self.append(
            CATALOG_EVENTS[1],
            catalog_dispatch_fact(self.reserved, dispatched_at_epoch_ms=1_000_001),
        )
        self.append(CATALOG_EVENTS[3], self.rejected)
        with self.assertRaises(OAuthResourceUseUnavailable):
            require_recipient_current(self.database, None, self.binding)
        fresh = connect_database(self.path)
        self.addCleanup(fresh.close)
        with self.assertRaises(OAuthResourceUseUnavailable):
            require_recipient_current(fresh, None, self.binding)
        require_recipient_current(fresh, None, "sha256:" + "b" * 64)
        for sql in (
            "DELETE FROM oauth_recipient_rejections",
            "UPDATE oauth_recipient_rejections SET binding_digest=binding_digest",
        ):
            with self.assertRaises(sqlite3.IntegrityError):
                fresh.execute(sql)

    def test_projection_failure_rolls_back_event_in_autocommit_and_outer_transaction(self):
        self.reserve()
        self.database.execute(
            "CREATE TRIGGER reject_projection BEFORE INSERT ON oauth_recipient_rejections "
            "BEGIN SELECT RAISE(ABORT, 'injected failure'); END"
        )
        before = self.events.list_events()
        for outer in (False, True):
            with self.subTest(outer=outer):
                if outer:
                    self.database.execute("BEGIN")
                with self.assertRaisesRegex(sqlite3.IntegrityError, "injected failure"):
                    self.append(CATALOG_EVENTS[3], self.rejected)
                self.assertEqual(self.events.list_events(), before)
                self.assertEqual(self.database.in_transaction, outer)
                if outer:
                    self.database.execute("COMMIT")
        self.assertEqual(self.events.list_events(), before)

    def test_missing_projection_fails_closed_without_persisting_negative_event(self):
        self.reserve()
        before = self.events.list_events()
        self.database.execute("DROP TABLE oauth_recipient_rejections")
        with self.assertRaises(sqlite3.OperationalError):
            require_recipient_current(self.database, None, self.binding)
        with self.assertRaises(sqlite3.OperationalError):
            self.append(CATALOG_EVENTS[3], self.rejected)
        self.assertEqual(self.events.list_events(), before)

    def test_one_indexed_read_stays_bounded_with_resource_history(self):
        previous = 0
        for count in (1, 10, 100, 1000):
            for _ in range(count - previous):
                item = reservation("oauth_bearer")
                record = dict(item.record.payload, operation_id=str(uuid4()))
                from branespace.kernel.domain.tools.remote.operations import CatalogOperationRecord

                self.append(
                    CATALOG_EVENTS[0], catalog_reservation_fact(CatalogOperationRecord(record))
                )
            previous = count
            fresh = connect_database(self.path)
            try:
                statements, steps = [], []
                fresh.set_trace_callback(statements.append)
                fresh.set_progress_handler(lambda steps=steps: steps.append(1) or 0, 1)
                require_recipient_current(fresh, None, self.binding)
                fresh.set_trace_callback(None)
                fresh.set_progress_handler(None, 0)
                self.assertEqual(len(statements), 1)
                self.assertLess(len(steps), 30)
                plan = fresh.execute(
                    "EXPLAIN QUERY PLAN SELECT 1 FROM oauth_recipient_rejections "
                    "WHERE binding_digest=? LIMIT 1",
                    (self.binding,),
                ).fetchall()
                self.assertTrue(any("COVERING INDEX" in row[3] for row in plan))
            finally:
                fresh.close()

    def legacy_database(self, facts):
        old = connect_database(self.path.parent / "old.sqlite3")
        self.addCleanup(old.close)
        run_migrations(old, tuple(m for m in load_migrations() if int(m.version) < 15))
        for kind, payload in facts:
            old.execute(
                "INSERT INTO events(id,event_type,actor_id,source,payload_json) VALUES(?,?,?,?,?)",
                (
                    str(uuid4()),
                    kind,
                    "local.node.operator",
                    "kernel.agent_tools",
                    json.dumps(to_json_compatible(payload)),
                ),
            )
        return old

    def test_migration_backfills_old_negative_facts_without_changing_events(self):
        old = self.legacy_database(
            (
                (CATALOG_EVENTS[0], catalog_reservation_fact(self.reserved.record)),
                (
                    CATALOG_EVENTS[1],
                    catalog_dispatch_fact(self.reserved, dispatched_at_epoch_ms=1_000_001),
                ),
                (CATALOG_EVENTS[3], self.rejected),
            )
        )
        before = SQLiteEventStore(old).list_events()
        run_migrations(old, load_migrations())
        self.assertEqual(SQLiteEventStore(old).list_events(), before)
        with self.assertRaises(OAuthResourceUseUnavailable):
            require_recipient_current(old, None, self.binding)

    def test_malformed_old_denial_blocks_its_binding_and_refuses_full_replay(self):
        binding = "sha256:" + "b" * 64
        old = self.legacy_database(
            (
                (
                    "kernel.agent_tool.recipient_acceptance.invalidated",
                    {"authorization_binding_digest": binding},
                ),
            )
        )
        before = SQLiteEventStore(old).list_events()
        migrations = load_migrations()
        run_migrations(old, tuple(m for m in migrations if int(m.version) <= 15))
        with self.assertRaises(OAuthResourceUseUnavailable):
            require_recipient_current(old, None, binding)
        with self.assertRaises(OAuthResourceUseUnavailable):
            run_migrations(old, migrations)
        self.assertEqual(SQLiteEventStore(old).list_events(), before)

    def test_direct_rejection_remains_unknown_and_blocks_only_its_binding(self):
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.direct_invocations import (
            direct_resource_dispatch,
            direct_resource_trace,
        )
        from tests.contract.authorization.ceremonies.test_direct_resource_invocations import records

        base, reserved, dispatch = records()
        reserved = dict(reserved, deadline_epoch_ms=time_ns() // 1_000_000 + 45_000)
        dispatch = direct_resource_dispatch(reserved, dispatch["protected_resource_dispatch"])
        terminal = {
            "state": "outcome_unknown",
            "diagnostic_code": "credential_reflection_blocked",
            "response_admission_digest": None,
        }
        for marker, settlement in ((None, None), (dispatch, None), (dispatch, terminal)):
            self.events.append(
                event_type="kernel.capability.invocation.traced",
                actor_id=base["caller_plugin_id"],
                source="kernel.capabilities.invocation",
                payload=direct_resource_trace(
                    base, reservation=reserved, dispatch=marker, settlement=settlement
                ),
            )
        with self.assertRaises(OAuthResourceUseUnavailable):
            require_recipient_current(
                self.database, None, reserved["authority_scope"]["authorization_binding_digest"]
            )
        self.assertEqual(
            self.events.list_events()[-1].payload["protected_resource_invocation"]["settlement"],
            terminal,
        )

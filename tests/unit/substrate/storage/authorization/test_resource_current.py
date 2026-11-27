"""Canonical append, bounded custody reads, and explicit projection recovery."""

import json
import sqlite3
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.common.authorization_journal.resource.current_projection import (
    complete_projection,
    rebuild_projection,
)
from branespace.data_layer.common.authorization_journal.resource.current_query import (
    current_idle_facts,
)
from branespace.data_layer.common.authorization_journal.resource.resource_custody import (
    OAuthResourceUseUnavailable,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.execution.operations import (
    TOOL_INVOCATION_DISPATCH_EVENT,
    TOOL_INVOCATION_RESERVED_EVENT,
    TOOL_INVOCATION_SETTLED_EVENT,
    ToolInvocationReservation,
    tool_invocation_dispatch_fact,
    tool_invocation_settlement_fact,
)
from branespace.kernel.domain.tools.remote.operations import (
    CATALOG_EVENTS,
    CatalogOperationRecord,
    catalog_dispatch_fact,
    catalog_rejected_fact,
    catalog_reservation_fact,
    replay_catalog_event,
)
from branespace.kernel.domain.tools.remote.recipient_acceptance import (
    RECIPIENT_ACCEPTANCE_EVENTS,
    recipient_invalidated_event,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.direct_invocations import (
    direct_resource_dispatch,
    direct_resource_trace,
)
from tests.contract.authorization.ceremonies.test_direct_resource_invocations import records
from tests.contract.tools.agent.test_binding_authority import DIGEST
from tests.contract.tools.agent.test_invocation_records import observation, reservation_payload
from tests.contract.tools.agent.test_run_approvals import NOW
from tests.contract.tools.remote.test_catalog_operations import record_payload
from tests.contract.tools.remote.test_recipient_acceptance import recipient_record


class ResourceCurrentTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:", isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        self.db.executescript(
            "CREATE TABLE events(sequence INTEGER PRIMARY KEY AUTOINCREMENT,id TEXT UNIQUE,event_type TEXT,"
            "actor_id TEXT,source TEXT,payload_json TEXT,created_at TEXT "
            "DEFAULT(strftime('%Y-%m-%dT%H:%M:%SZ','now')));"
        )
        migrations = Path("branespace/data_layer/sqlite/migrations/oauth")
        self.db.executescript((migrations / "0015_oauth_recipient_index.sql").read_text())
        self.db.executescript((migrations / "0021_oauth_resource_current.sql").read_text())
        complete_projection(self.db, dialect="sqlite")
        self.events = SQLiteEventStore(self.db)

    def idle(self, *, binding=DIGEST, replacement=False):
        value = current_idle_facts(self.db, binding, dialect="sqlite")
        value.require_idle(replacement=replacement)
        return value

    def catalog(self, *, terminal=True, reflection=False):
        record = CatalogOperationRecord(
            dict(record_payload("oauth_bearer"), operation_id=str(uuid4()))
        )
        fact = catalog_reservation_fact(record)
        current = replay_catalog_event(None, CATALOG_EVENTS[0], fact)
        self.events.append(
            event_type=CATALOG_EVENTS[0],
            source="kernel.agent_tools",
            actor_id="local.node.operator",
            payload=fact,
        )
        fact = catalog_dispatch_fact(current, dispatched_at_epoch_ms=1_000_001)
        current = replay_catalog_event(current, CATALOG_EVENTS[1], fact)
        self.events.append(
            event_type=CATALOG_EVENTS[1],
            source="kernel.agent_tools",
            actor_id="local.node.operator",
            payload=fact,
        )
        if terminal:
            fact = catalog_rejected_fact(
                current,
                diagnostic_code="credential_reflection_blocked"
                if reflection
                else "provider_unavailable",
            )
            self.events.append(
                event_type=CATALOG_EVENTS[3],
                source="kernel.agent_tools",
                actor_id="local.node.operator",
                payload=fact,
            )
        return record

    def direct(self, state, *, reflection=False):
        base, reserved, dispatch = records()
        identity = str(uuid4())
        base = dict(base, invocation_id=identity)
        reserved = dict(
            reserved, invocation_id=identity, deadline_epoch_ms=time.time_ns() // 1_000_000 + 30_000
        )
        dispatch = direct_resource_dispatch(reserved, dispatch["protected_resource_dispatch"])
        for marker, settlement in (
            (None, None),
            (dispatch, None),
            (
                dispatch,
                dict(
                    state=state,
                    diagnostic_code="credential_reflection_blocked" if reflection else None,
                    response_admission_digest=DIGEST if state == "succeeded" else None,
                ),
            ),
        ):
            self.events.append(
                event_type="kernel.capability.invocation.traced",
                source="kernel.capabilities.invocation",
                actor_id=base["caller_plugin_id"],
                payload=direct_resource_trace(
                    base, reservation=reserved, dispatch=marker, settlement=settlement
                ),
            )

    def tool(self):
        # This fixture exercises the event port and custody projection only;
        # it does not pretend to admit or execute a live agent tool.
        record = ToolInvocationReservation(
            dict(
                reservation_payload(remote=True, authentication="oauth_bearer"),
                invocation_id=str(uuid4()),
            )
        )
        for kind, payload in (
            (TOOL_INVOCATION_RESERVED_EVENT, record.reserved_fact()),
            (
                TOOL_INVOCATION_DISPATCH_EVENT,
                tool_invocation_dispatch_fact(record, dispatched_at=NOW),
            ),
            (
                TOOL_INVOCATION_SETTLED_EVENT,
                tool_invocation_settlement_fact(
                    record,
                    observation=observation(record, success=True, confirmed=True),
                    dispatched=True,
                    response_admission_digest=DIGEST,
                    result_bytes=1,
                    settled_at=NOW,
                ),
            ),
        ):
            self.events.append(
                event_type=kind,
                source="kernel.agent_tools",
                actor_id=record.approval.actor_id,
                payload=payload,
            )
        return record

    def test_empty_binding_and_completed_catalog_are_idle(self):
        self.idle()
        record = self.catalog()
        self.idle(binding=record.payload["authority_scope"]["authorization_binding_digest"])

    def test_static_recipient_invalidation_is_not_oauth_resource_custody(self):
        payload = recipient_invalidated_event(recipient_record())
        event = self.events.append(
            event_type=RECIPIENT_ACCEPTANCE_EVENTS[1],
            source="kernel.agent_tools",
            actor_id="local.node.operator",
            payload=payload,
        )
        row = self.db.execute(
            "SELECT oauth_use_kind,oauth_use_identity,oauth_use_present FROM events WHERE id=?",
            (event.id,),
        ).fetchone()
        self.assertEqual(tuple(row), (None, None, 0))
        self.idle()
        rebuild_projection(self.db, dialect="sqlite")
        self.idle()
        self.assertEqual(self.db.execute("SELECT count(*) FROM events").fetchone()[0], 1)
        # Partial OAuth evidence cannot be hidden as an unrelated static fact.
        with self.assertRaises(OAuthResourceUseUnavailable):
            self.events.append(
                event_type=RECIPIENT_ACCEPTANCE_EVENTS[1],
                source="kernel.agent_tools",
                actor_id="local.node.operator",
                payload={"schema_version": 1, "invocation_id": str(uuid4())},
            )
        self.assertEqual(self.db.execute("SELECT count(*) FROM events").fetchone()[0], 1)

    def test_missing_global_singleton_cannot_be_marked_complete_by_backfill(self):
        self.db.execute("UPDATE oauth_resource_use_projection_state SET complete=0")
        self.db.execute("DELETE FROM oauth_resource_use_global")
        with self.assertRaises(OAuthResourceUseUnavailable):
            complete_projection(self.db, dialect="sqlite")
        self.assertEqual(
            self.db.execute("SELECT complete FROM oauth_resource_use_projection_state").fetchone()[
                0
            ],
            0,
        )

    def test_unknown_and_reflection_are_not_released_by_elapsed_time(self):
        self.direct("outcome_unknown")
        with self.assertRaises(OAuthResourceUseUnavailable):
            self.idle()
        with self.assertRaises(OAuthResourceUseUnavailable):
            self.idle(replacement=True)

    def test_direct_projection_uses_one_complete_audit_query_per_append(self):
        statements = []
        self.db.set_trace_callback(statements.append)
        try:
            self.direct("succeeded")
        finally:
            self.db.set_trace_callback(None)
        reads = [sql for sql in statements if sql.lstrip().upper().startswith(("SELECT", "WITH"))]
        self.assertEqual(len(reads), 3)
        self.assertTrue(all(sql.startswith("WITH append_lineage AS") for sql in reads))
        self.idle()

    def test_catalog_and_tool_projection_acquire_all_inputs_once_per_append(self):
        for append in (self.catalog, self.tool):
            with self.subTest(kind=append.__name__):
                statements = []
                self.db.set_trace_callback(statements.append)
                try:
                    append()
                finally:
                    self.db.set_trace_callback(None)
                reads = [
                    sql for sql in statements if sql.lstrip().upper().startswith(("SELECT", "WITH"))
                ]
                self.assertEqual(len(reads), 3)
                self.assertTrue(all(sql.startswith("WITH append_lineage AS") for sql in reads))
                rows = self.db.execute(
                    "SELECT held_refresh_count,held_replacement_count "
                    "FROM oauth_resource_use_bindings"
                ).fetchall()
                self.assertTrue(rows)
                self.assertTrue(all(tuple(row) == (0, 0) for row in rows))

    def test_direct_fused_append_preserves_projection_and_canonical_corruption_checks(self):
        base, reserved, dispatch = records()
        reserved = dict(reserved, deadline_epoch_ms=time.time_ns() // 1_000_000 + 30_000)
        dispatch = direct_resource_dispatch(reserved, dispatch["protected_resource_dispatch"])

        def append(marker):
            return self.events.append(
                event_type="kernel.capability.invocation.traced",
                source="kernel.capabilities.invocation",
                actor_id=base["caller_plugin_id"],
                payload=direct_resource_trace(base, reservation=reserved, dispatch=marker),
            )

        append(None)
        for statement in (
            "UPDATE oauth_resource_use_projection_state SET complete=0",
            "DELETE FROM oauth_resource_use_global",
            "UPDATE oauth_resource_use_global SET last_sequence=last_sequence+1",
            "DELETE FROM oauth_resource_use_current",
            "UPDATE oauth_resource_use_current SET last_sequence=last_sequence+1",
            "DELETE FROM oauth_resource_use_bindings",
            "DELETE FROM events",
            "UPDATE events SET payload_json=json_set(payload_json,"
            "'$.protected_resource_invocation.reservation.deadline_epoch_ms','invalid')",
        ):
            with self.subTest(statement=statement):
                self.db.execute("SAVEPOINT corrupted_direct")
                try:
                    self.db.execute(statement)
                    before = self.db.execute("SELECT count(*) FROM events").fetchone()[0]
                    with self.assertRaises(OAuthResourceUseUnavailable):
                        append(dispatch)
                    self.assertEqual(
                        self.db.execute("SELECT count(*) FROM events").fetchone()[0], before
                    )
                finally:
                    self.db.execute("ROLLBACK TO corrupted_direct")
                    self.db.execute("RELEASE corrupted_direct")

    def test_explicit_replacement_only_releases_proved_reflection(self):
        self.direct("outcome_unknown", reflection=True)
        with self.assertRaises(OAuthResourceUseUnavailable):
            self.idle()
        self.idle(replacement=True)

    def test_missing_aggregate_and_single_false_idle_corruptions_fail_closed(self):
        record = self.catalog(terminal=False)
        binding = record.payload["authority_scope"]["authorization_binding_digest"]
        for statement in (
            "DELETE FROM oauth_resource_use_bindings",
            "DELETE FROM oauth_resource_use_current",
            "UPDATE oauth_resource_use_bindings SET held_refresh_count=0,held_replacement_count=0",
            "UPDATE oauth_resource_use_current SET held_refresh=0,held_replacement=0",
        ):
            with self.subTest(statement=statement):
                self.db.execute("SAVEPOINT corrupted")
                try:
                    self.db.execute(statement)
                    with self.assertRaises(OAuthResourceUseUnavailable):
                        self.idle(binding=binding)
                finally:
                    self.db.execute("ROLLBACK TO corrupted")
                    self.db.execute("RELEASE corrupted")

    def test_skipped_resource_event_is_rejected_by_independent_global_frontier(self):
        record = CatalogOperationRecord(record_payload("oauth_bearer"))
        self.db.execute(
            "INSERT INTO events(id,event_type,actor_id,source,payload_json) VALUES(?,?,?,?,?)",
            (
                str(uuid4()),
                CATALOG_EVENTS[0],
                "local.node.operator",
                "kernel.agent_tools",
                json.dumps(to_json_compatible(catalog_reservation_fact(record))),
            ),
        )
        with self.assertRaises(OAuthResourceUseUnavailable):
            self.idle()

    def test_current_idle_rejects_missing_or_malformed_canonical_prefix(self):
        self.direct("succeeded")
        self.idle()
        for statement in (
            "DELETE FROM events WHERE sequence=1",
            "DELETE FROM events WHERE sequence=2",
            "UPDATE events SET payload_json=json_set(payload_json,"
            "'$.protected_resource_invocation.reservation.deadline_epoch_ms','invalid') "
            "WHERE sequence=1",
        ):
            with self.subTest(statement=statement):
                self.db.execute("SAVEPOINT corrupted")
                try:
                    self.db.execute(statement)
                    with self.assertRaises(OAuthResourceUseUnavailable):
                        self.idle()
                finally:
                    self.db.execute("ROLLBACK TO corrupted")
                    self.db.execute("RELEASE corrupted")
        self.idle()

    def test_failed_projection_append_rolls_back_event_and_all_derived_rows(self):
        with (
            patch(
                "branespace.data_layer.common.authorization_journal.resource.current_projection._advance",
                side_effect=OAuthResourceUseUnavailable,
            ),
            self.assertRaises(OAuthResourceUseUnavailable),
        ):
            self.catalog()
        self.assertEqual(self.db.execute("SELECT count(*) FROM events").fetchone()[0], 0)
        self.idle()

    def test_completed_history_does_not_expand_idle_query_work(self):
        measurements = []
        total = 0
        for count in (1, 10, 100, 1000):
            while total < count:
                record = self.tool()
                total += 1
            statements, steps = [], []
            self.db.set_trace_callback(statements.append)
            self.db.set_progress_handler(lambda steps=steps: steps.append(1) and 0, 100)
            try:
                self.idle(binding=record.approval.payload["authorization_binding_digest"])
            finally:
                self.db.set_trace_callback(None)
                self.db.set_progress_handler(None, 0)
            self.assertEqual(
                sum(s.lstrip().upper().startswith(("SELECT", "WITH")) for s in statements), 1
            )
            measurements.append(len(steps) * 100)
        self.assertLessEqual(max(measurements), min(measurements) + 1000, measurements)

    def test_explicit_rebuild_preserves_canonical_history_and_restores_exact_flags(self):
        self.direct("outcome_unknown", reflection=True)
        canonical = tuple(
            tuple(row) for row in self.db.execute("SELECT * FROM events ORDER BY sequence")
        )
        self.db.execute("DELETE FROM oauth_resource_use_current")
        self.db.execute("DELETE FROM oauth_resource_use_bindings")
        rebuild_projection(self.db, dialect="sqlite")
        with self.assertRaises(OAuthResourceUseUnavailable):
            self.idle()
        self.idle(replacement=True)
        self.assertEqual(
            tuple(tuple(row) for row in self.db.execute("SELECT * FROM events ORDER BY sequence")),
            canonical,
        )
        complete_projection(self.db, dialect="sqlite")
        self.idle(replacement=True)

    def test_incomplete_and_failed_rebuild_never_release_custody(self):
        self.direct("outcome_unknown")
        self.db.execute("UPDATE oauth_resource_use_projection_state SET complete=0")
        with self.assertRaises(OAuthResourceUseUnavailable):
            self.idle()
        before = tuple(
            tuple(row) for row in self.db.execute("SELECT * FROM oauth_resource_use_current")
        )
        with (
            patch(
                "branespace.data_layer.common.authorization_journal.resource.current_projection._advance",
                side_effect=OAuthResourceUseUnavailable,
            ),
            self.assertRaises(OAuthResourceUseUnavailable),
        ):
            complete_projection(self.db, dialect="sqlite")
        self.assertEqual(
            tuple(
                tuple(row) for row in self.db.execute("SELECT * FROM oauth_resource_use_current")
            ),
            before,
        )
        self.assertEqual(
            self.db.execute("SELECT complete FROM oauth_resource_use_projection_state").fetchone()[
                0
            ],
            0,
        )

    def test_malformed_historical_resource_fact_blocks_explicit_rebuild(self):
        self.db.execute(
            "INSERT INTO events(id,event_type,actor_id,source,payload_json) VALUES(?,?,?,?,?)",
            (str(uuid4()), CATALOG_EVENTS[1], "local.node.operator", "kernel.agent_tools", "{}"),
        )
        self.db.execute("UPDATE oauth_resource_use_projection_state SET complete=0")
        with self.assertRaises(OAuthResourceUseUnavailable):
            complete_projection(self.db, dialect="sqlite")
        self.assertEqual(
            self.db.execute("SELECT complete FROM oauth_resource_use_projection_state").fetchone()[
                0
            ],
            0,
        )


if __name__ == "__main__":
    unittest.main()

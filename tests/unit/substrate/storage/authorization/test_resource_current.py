"""Canonical append, bounded custody reads, and explicit projection recovery."""

import sqlite3
import time
import unittest
from pathlib import Path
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
from branespace.kernel.services.connections.oauth._journals.direct_invocations import (
    direct_resource_dispatch,
    direct_resource_trace,
)
from tests.contract.authorization.ceremonies.test_direct_resource_invocations import records
from tests.contract.tools.agent.test_binding_authority import DIGEST
from tests.contract.tools.agent.test_invocation_records import observation, reservation_payload
from tests.contract.tools.agent.test_run_approvals import NOW
from tests.contract.tools.remote.test_catalog_operations import record_payload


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
        command = migrations.parent / "commands/0072_oauth_resource_projection.sql"
        self.db.executescript(command.read_text())
        complete_projection(self.db, dialect="sqlite")
        self.events = SQLiteEventStore(self.db)

    def prevent_frontier_advance(self):
        self.db.execute(
            "CREATE TEMP TRIGGER refuse_frontier BEFORE UPDATE ON oauth_resource_use_global "
            "WHEN NEW.last_sequence > 0 BEGIN SELECT RAISE(IGNORE); END"
        )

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

    def test_failed_projection_append_rolls_back_event_and_all_derived_rows(self):
        self.prevent_frontier_advance()
        before = tuple(self.db.iterdump())
        with self.assertRaises(OAuthResourceUseUnavailable):
            self.catalog()
        self.assertEqual(tuple(self.db.iterdump()), before)
        self.idle()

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


if __name__ == "__main__":
    unittest.main()

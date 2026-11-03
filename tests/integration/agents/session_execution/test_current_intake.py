"""Current admission stays bounded while explicit receipts retain full audits."""

import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from branespace.kernel.domain.agents.routing.attempts import (
    ROUTING_ATTEMPT_BRANE,
    RoutingAttempt,
    RoutingAttemptConflict,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInputConflict
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from tests.integration.relevance.performance.meter import SQLiteMeter
from tests.integration.substrate.persistence import test_direct_turn_storage as direct


def seed_route(session, scope, conversation, *, terminal=True):
    """Exact canonical reserve graph, avoiding inventory work during cost setup."""
    store = session.routing_attempts
    record = RoutingAttempt(
        attempt_id=str(uuid4()),
        session_id=conversation,
        router_profile_id="preset_" + "a" * 32,
        router_profile_revision="rev_" + "a" * 32,
        request_key_digest="sha256:" + uuid4().hex * 2,
        request_digest="sha256:" + "b" * 64,
        submitted_content_object_id="c" * 64,
    )
    event = store._append(record)
    session.branes.create_brane(
        brane_id=record.attempt_id,
        brane_type=ROUTING_ATTEMPT_BRANE,
        source_event_id=event.id,
    )
    session._connection.execute(
        """INSERT INTO conversation_routing_attempts
        (attempt_id,conversation_id,request_key_digest,state,revision,turn_id,
         latest_event_id,payload_json,history_transition_id)
        VALUES (?,?,?,?,?,?,?,?,(SELECT id FROM events
          WHERE event_type='kernel.storage.history_transitioned.v1'
          ORDER BY sequence DESC LIMIT 1))""",
        (
            record.attempt_id,
            conversation,
            record.request_key_digest,
            record.state,
            record.revision,
            None,
            event.id,
            canonical_json_bytes(record.payload()).decode(),
        ),
    )
    store._create_relation(record, "conversation", conversation, event.id)
    return store.advance(record, scope=scope, state="cancelled") if terminal else record


class SQLiteCurrentIntakeTests(unittest.TestCase):
    setUp = direct.SQLiteDirectTurnTests.setUp
    reopen = direct.SQLiteDirectTurnTests.reopen
    conversation = direct.DirectTurnContract.conversation

    def test_retired_route_growth_keeps_current_guard_work_bounded(self):
        conversation = self.conversation()
        meter = SQLiteMeter(progress_interval=1)
        count = 0
        with meter.enabled():
            for target in (1, 32, 512):
                with self.provider.session() as session, session.transaction() as scope:
                    for _ in range(count, target):
                        seed_route(session, scope, conversation)
                count = target
                with (
                    self.provider.session() as session,
                    session.transaction() as scope,
                    meter.measure(f"routing.{target}"),
                ):
                    session.intake.require_direct_submission_available(
                        conversation,
                        "direct",
                        scope=scope,
                    )
        report = meter.report()
        self.assertTrue(report["valid"])
        self.assertEqual(report["lifecycle"]["live"], 0)
        windows = report["windows"]
        self.assertEqual(
            [sum(w["statements"].get(k, 0) for k in ("SELECT", "WITH")) for w in windows], [5, 5, 5]
        )
        work = [w["vm_steps_approx"] for w in windows]
        self.assertLessEqual(max(work) - min(work), 100, work)

    def test_missing_projection_and_changed_scope_cannot_hide_current_route(self):
        first, second = self.conversation(), self.conversation()
        with self.provider.session() as session, session.transaction() as scope:
            route = seed_route(session, scope, first, terminal=False)
            session._connection.execute("SAVEPOINT missing")
            session._connection.execute(
                "DELETE FROM conversation_routing_attempts WHERE attempt_id=?",
                (route.attempt_id,),
            )
            with self.assertRaises(RoutingAttemptConflict):
                session.intake.require_direct_submission_available(first, "direct", scope=scope)
            session._connection.execute("ROLLBACK TO missing")
            session._connection.execute("RELEASE missing")
            payload = route.payload()
            payload.update(session_id=second, state="cancelled", revision=2)
            session.events.append(
                event_type="kernel.profile_routing.attempt.updated",
                source="kernel.profile_routing",
                actor_id="local.node.operator",
                payload=payload,
            )
            for conversation in (first, second):
                with self.assertRaises(RoutingAttemptConflict):
                    session.intake.require_direct_submission_available(
                        conversation,
                        "direct",
                        scope=scope,
                    )

    def test_retired_graph_is_audited_only_when_explicitly_inspected(self):
        conversation = self.conversation()
        with self.provider.session() as session, session.transaction() as scope:
            route = seed_route(session, scope, conversation)
            session._connection.execute(
                "UPDATE branes SET brane_type='fixture.changed' WHERE id=?",
                (route.attempt_id,),
            )
            session.intake.require_direct_submission_available(conversation, "direct", scope=scope)
            with self.assertRaises(RoutingAttemptConflict):
                session.routing_attempts.get(route.attempt_id)

    def test_explicit_claim_keeps_settled_owner_visible(self):
        conversation = self.conversation()
        with self.provider.session() as session, session.transaction() as scope:
            route = seed_route(session, scope, conversation)
            self.assertEqual(session.intake._facts(conversation), ([], [[], [], []]))
            events, rows = session.intake._facts(
                conversation,
                claims={"routing": route.attempt_id},
            )
            self.assertEqual(len(events), 1)
            self.assertEqual(rows[0][0]["attempt_id"], route.attempt_id)

    def test_runtime_cannot_modify_heads_and_missing_head_blocks_further_source(self):
        conversation = self.conversation()
        with self.provider.session() as session, session.transaction() as scope:
            route = seed_route(session, scope, conversation, terminal=False)
            from branespace.data_layer.sqlite.runtime.schema import runtime_authorizer

            session._connection.set_authorizer(runtime_authorizer)
            for sql in (
                "DELETE FROM conversation_intake_heads",
                "UPDATE conversation_intake_heads SET candidate=0",
            ):
                with self.assertRaises(sqlite3.DatabaseError):
                    session._connection.execute(sql)
            session._connection.set_authorizer(None)
        with closing(sqlite3.connect(self.path)) as operator, operator:
            operator.execute(
                "DELETE FROM conversation_intake_heads WHERE record_id=?", (route.attempt_id,)
            )
        with (
            self.provider.session() as session,
            session.transaction(),
            self.assertRaises(sqlite3.DatabaseError),
        ):
            session.routing_attempts._append(route.advance(state="cancelled"))

    def test_backfill_preserves_actor_and_intermediate_scope_change_evidence(self):
        first, second = self.conversation(), self.conversation()
        with self.provider.session() as session, session.transaction() as scope:
            route = seed_route(session, scope, first)
            for conversation, actor in ((second, "fixture.actor"), (first, "local.node.operator")):
                payload = route.payload()
                payload["session_id"] = conversation
                session.events.append(
                    event_type="kernel.profile_routing.attempt.updated",
                    source="kernel.profile_routing",
                    actor_id=actor,
                    payload=payload,
                )
        sql = Path(
            "branespace/data_layer/sqlite/migrations/agents/0032_current_intake_heads.sql"
        ).read_text()
        with closing(sqlite3.connect(self.path)) as operator, operator:
            before = operator.execute("SELECT * FROM conversation_intake_heads").fetchall()
            operator.execute("DELETE FROM conversation_intake_heads")
            for block in sql.split("INSERT INTO conversation_intake_heads\nWITH facts AS (")[1:]:
                backfill = (
                    "INSERT INTO conversation_intake_heads\nWITH facts AS ("
                    + block.split("CREATE TRIGGER", 1)[0]
                )
                operator.executescript(backfill)
            self.assertEqual(
                operator.execute("SELECT * FROM conversation_intake_heads").fetchall(), before
            )

    def test_malformed_current_candidates_are_bounded_and_not_silently_dropped(self):
        conversation = self.conversation()
        with self.provider.session() as session, session.transaction() as scope:
            for _ in range(3):
                session.events.append(
                    event_type="kernel.profile_routing.attempt.updated",
                    source="kernel.profile_routing",
                    actor_id="local.node.operator",
                    payload={
                        "attempt_id": str(uuid4()),
                        "session_id": conversation,
                        "state": "unknown",
                    },
                )
            with self.assertRaises(PendingInputConflict):
                session.intake.require_direct_submission_available(
                    conversation, "direct", scope=scope
                )

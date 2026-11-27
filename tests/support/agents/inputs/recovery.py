"""Recovered intake integrity shared by the five native history contracts."""

from datetime import UTC, datetime
from importlib import import_module
from unittest.mock import patch
from uuid import uuid4


def remove_intake_projection(session, *, table, key, identity):
    # Keep the canonical reservation so the next intake must detect its missing projection.
    dialect = type(session).__module__.split(".")[2]
    parameter = ":identity" if dialect in {"sqlite", "oracle"} else "%(identity)s"
    sql = f"DELETE FROM {table} WHERE {key}={parameter}"
    params = {"identity": identity}
    if dialect in {"sqlite", "postgresql"}:
        session._connection.execute(sql, params).close()
    else:
        statements = import_module(f"branespace.data_layer.{dialect}.database.statements")
        statements.execute(session._connection, sql, params)


class RecoveredIntakeContract:
    def test_direct_intake_refuses_missing_projection_of_retired_routing_parent(self):
        from branespace.app.services.agents.sessions.lifecycle.storage import create_conversation
        from branespace.data_layer.common.agent_custody.inputs import routing_reads
        from branespace.kernel.domain.agents.routing.attempts import (
            RoutingAttempt,
            RoutingAttemptConflict,
        )
        from branespace.kernel.domain.agents.sessions.session_turns import (
            AgentSessionTurnValidationError,
        )

        history = self.enroll()
        provider = self.provider(history)
        conversation, _ = create_conversation(
            clock=lambda: datetime(2026, 10, 5, tzinfo=UTC),
            authority_scope="intake-recovery",
            idempotency_key=str(uuid4()),
            actor_id="local.node.operator",
            origin="local.http",
            provider=provider,
        )
        route = RoutingAttempt(
            attempt_id=str(uuid4()),
            session_id=conversation.conversation_id,
            router_profile_id="preset_" + "a" * 32,
            router_profile_revision="rev_" + "b" * 32,
            request_key_digest="sha256:" + uuid4().hex * 2,
            request_digest="sha256:" + "c" * 64,
            submitted_content_object_id="d" * 64,
        )
        with provider.session() as session, session.transaction() as scope:
            session.routing_attempts.reserve(route, scope=scope)
        with provider.session(readonly=True) as session, session.read_snapshot():
            with patch.object(routing_reads, "_read", wraps=routing_reads._read) as reads:
                self.assertEqual(
                    session.routing_attempts.by_request(route.request_key_digest), route
                )
                self.assertIsNone(session.routing_attempts.by_request("sha256:" + "e" * 64))
            lookups = [
                call.args[1:3] for call in reads.call_args_list if "FROM candidates" in call.args[1]
            ]
            self.assertEqual(len(lookups), 2)
            if type(session).__module__.startswith("branespace.data_layer.sqlite."):
                for query, params in lookups:
                    plan = session._connection.execute(
                        "EXPLAIN QUERY PLAN " + query, params
                    ).fetchall()
                    self.assertTrue(
                        any(
                            "events_correlation_request_key_digest" in step[3]
                            and "<expr>=?" in step[3]
                            for step in plan
                        ),
                        [step[3] for step in plan],
                    )
        restored = self.provider(self.publish_next(history))
        with restored.session() as session, session.transaction() as scope:
            session.intake.require_direct_submission_available(route.session_id, "new", scope=scope)
            remove_intake_projection(
                session,
                table="conversation_routing_attempts",
                key="attempt_id",
                identity=route.attempt_id,
            )
        with (
            restored.session() as session,
            session.transaction() as scope,
            self.assertRaises((RoutingAttemptConflict, AgentSessionTurnValidationError)),
        ):
            session.intake.require_direct_submission_available(route.session_id, "new", scope=scope)
        with (
            restored.session(readonly=True) as session,
            session.read_snapshot(),
            self.assertRaises(RoutingAttemptConflict),
        ):
            session.routing_attempts.by_request(route.request_key_digest)

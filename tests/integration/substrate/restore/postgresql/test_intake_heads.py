"""Native structural intake locators and bounded actual direct-submission guards."""

import json
import os
import tempfile
import time
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from psycopg import Error, sql

from branespace.app.services.agents.sessions.lifecycle.storage import create_conversation
from branespace.data_layer.postgresql.database.connection import open_connection
from branespace.data_layer.postgresql.database.migrations import (
    load_migrations,
    run_forward_migrations,
)
from branespace.data_layer.postgresql.runtime.privileges import require_runtime_privileges
from branespace.kernel.domain.agents.routing.attempts import ROUTING_ATTEMPT_BRANE, RoutingAttempt
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnValidationError
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture

FAMILIES = (
    (
        "routing",
        "attempt_id",
        "kernel.profile_routing.attempt.updated",
        "kernel.profile_routing",
        "cancelled",
    ),
    (
        "pending",
        "input_id",
        "kernel.conversation_inputs.updated",
        "kernel.conversation_inputs",
        "removed",
    ),
    ("occurrence", "occurrence_id", "kernel.scheduling.occurrence", "kernel.scheduling", "skipped"),
)


def append(
    connection,
    family,
    identity,
    conversation,
    state="pending",
    *,
    actor="local.node.operator",
    raw=None,
):
    _, key, event_type, source, _ = family
    payload = raw or json.dumps({key: identity, "session_id": conversation, "state": state})
    return connection.execute(
        "INSERT INTO events(id,event_type,actor_id,source,payload_json) VALUES(%s,%s,%s,%s,%s) RETURNING id,sequence",
        (str(uuid4()), event_type, actor, source, payload),
    ).fetchone()


def head(connection, identity):
    return connection.execute(
        "SELECT * FROM conversation_intake_heads WHERE record_id=%s", (identity,)
    ).fetchone()


def plan_work(plan):
    """Keep only native work counters and public schema names, never predicates."""
    return {
        key: plan[key]
        for key in (
            "Node Type",
            "Relation Name",
            "Index Name",
            "Actual Rows",
            "Actual Loops",
            "Rows Removed by Filter",
            "Shared Hit Blocks",
            "Shared Read Blocks",
        )
        if key in plan
    } | {"Plans": [plan_work(child) for child in plan.get("Plans", ())]}


@contextmanager
def predecessor(case):
    destination = replace(case.operator, namespace="intake_previous_" + uuid4().hex)
    migrations = load_migrations()
    index = next(i for i, value in enumerate(migrations) if value.name == "current_intake_heads")
    with open_connection(destination, namespace_required=False) as connection:
        connection.execute(
            sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(destination.namespace))
        )
    try:
        with open_connection(destination) as connection:
            connection.execute(
                "CREATE TABLE core_schema_migrations(version TEXT PRIMARY KEY,"
                "name TEXT NOT NULL,checksum TEXT NOT NULL)"
            )
            connection.execute(
                "CREATE TABLE core_storage_identity(singleton INTEGER PRIMARY KEY,history_id TEXT NOT NULL)"
            )
            connection.execute("INSERT INTO core_storage_identity VALUES(1,%s)", (str(uuid4()),))
            run_forward_migrations(connection, migrations=migrations[:index])
            yield connection, migrations[: index + 1]
    finally:
        with open_connection(destination, namespace_required=False) as connection:
            connection.execute(
                sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(destination.namespace))
            )


class PostgreSQLIntakeHeadTests(PostgreSQLRestoreFixture):
    def test_current_canonical_owner_and_explicit_terminal_claim_remain_visible(self):
        provider = self.provider()
        conversation = create_conversation(
            clock=lambda: datetime(2026, 10, 5, 12, tzinfo=UTC),
            authority_scope="proof",
            idempotency_key=str(uuid4()),
            actor_id="local.node.operator",
            origin="local.http",
            provider=provider,
        )[0].conversation_id
        with provider.session() as session, session.transaction() as scope:
            record = self.seed_terminal(session, scope, conversation, terminal=False)
            with self.assertRaises(AgentSessionTurnValidationError):
                session.intake.require_direct_submission_available(
                    conversation, "direct", scope=scope
                )
            session._connection.execute("SAVEPOINT intake_projection_missing")
            try:
                session._connection.execute(
                    "DELETE FROM conversation_routing_attempts WHERE attempt_id=%s",
                    (record.attempt_id,),
                )
                with self.assertRaises(AgentSessionTurnValidationError):
                    session.intake.require_direct_submission_available(
                        conversation, "direct", scope=scope
                    )
            finally:
                session._connection.execute("ROLLBACK TO SAVEPOINT intake_projection_missing")
                session._connection.execute("RELEASE SAVEPOINT intake_projection_missing")
            session.routing_attempts.advance(record, scope=scope, state="cancelled")
            session.intake.require_direct_submission_available(conversation, "direct", scope=scope)
            events, rows = session.intake._facts(
                conversation, claims={"routing": record.attempt_id}
            )
            self.assertEqual(len(events), 1)
            self.assertEqual([row["attempt_id"] for row in rows[0]], [record.attempt_id])

    def test_native_archive_restores_heads_and_trigger_only_authority(self):
        from branespace.data_layer.postgresql.database.native_tools import (
            export_core,
            prepare_replacement,
        )
        from tests.integration.substrate.restore.native.native_tools_fixture import (
            DockerPostgreSQLTools,
        )

        identity, conversation = str(uuid4()), str(uuid4())
        with open_connection(self.runtime) as connection:
            append(connection, FAMILIES[0], identity, conversation, "cancelled")
            retained = head(connection, identity)
        history = self.enroll()
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path, tools = directory / "intake.dump", DockerPostgreSQLTools(self.operator)
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            artifact = export_core(snapshot, tools, self.operator, path)
        transition = replace(
            self.transition(history, departed),
            backup_digest=artifact.archive_digest,
            fingerprint_digest=artifact.fingerprint.digest,
        )
        with open_connection(self.runtime) as connection:
            append(connection, FAMILIES[0], identity, str(uuid4()))
            self.assertEqual(head(connection, identity)["invalid"], 1)
        with namespace.restoration(expected_history=history, departed=departed) as lease:
            with prepare_replacement(
                lease, tools, self.operator, path, artifact.archive_digest, artifact.fingerprint
            ) as prepared:
                self.assertEqual(prepared.replace(), artifact.fingerprint)
            with lease.transaction() as (_, scope):
                current = lease.publish_history(transition, scope=scope)
        namespace.finish_restoration(transition, current)
        with open_connection(self.runtime) as connection:
            require_runtime_privileges(connection, self.runtime)
            self.assertEqual(head(connection, identity), retained)
            append(connection, FAMILIES[0], identity, conversation)
            self.assertEqual(head(connection, identity)["candidate"], 1)

    def test_all_families_are_structural_sticky_and_rollback_coupled(self):
        conversation, other = str(uuid4()), str(uuid4())
        with open_connection(self.runtime) as connection:
            for family in FAMILIES:
                identity = str(uuid4())
                initial = append(
                    connection,
                    family,
                    identity,
                    None if family[0] == "occurrence" else conversation,
                )
                append(connection, family, identity, conversation, family[-1])
                current = head(connection, identity)
                self.assertEqual((current["invalid"], current["candidate"]), (0, 0))
                self.assertEqual(current["first_event_id"], initial["id"])
                self.assertEqual(current["origin_session_id"], conversation)
                with self.assertRaisesRegex(RuntimeError, "rollback"), connection.transaction():
                    append(connection, family, identity, other)
                    self.assertEqual(head(connection, identity)["invalid"], 1)
                    raise RuntimeError("rollback")
                self.assertEqual(head(connection, identity), current)
                append(connection, family, identity, other)
                append(connection, family, identity, conversation, family[-1])
                self.assertEqual(
                    (
                        head(connection, identity)["invalid"],
                        head(connection, identity)["candidate"],
                    ),
                    (1, 1),
                )
            actor_identity = str(uuid4())
            append(connection, FAMILIES[1], actor_identity, conversation, actor="principal-one")
            append(
                connection,
                FAMILIES[1],
                actor_identity,
                conversation,
                "removed",
                actor="principal-two",
            )
            self.assertEqual(head(connection, actor_identity)["invalid"], 1)
            duplicate = str(uuid4())
            append(
                connection,
                FAMILIES[0],
                duplicate,
                conversation,
                raw=json.dumps(
                    {"attempt_id": duplicate, "session_id": conversation, "state": "cancelled"}
                )[:-1]
                + ',"state":"cancelled"}',
            )
            self.assertEqual(head(connection, duplicate)["invalid"], 1)
            for value in ("界" * 5000, [str(uuid4())], 12, None):
                append(connection, FAMILIES[0], value, conversation, "cancelled")
            rows = connection.execute(
                "SELECT record_key,invalid,candidate FROM conversation_intake_heads WHERE record_id IS NULL"
            ).fetchall()
            self.assertEqual(len(rows), 4)
            self.assertTrue(all((row["invalid"], row["candidate"]) == (1, 1) for row in rows))
            with self.assertRaises(Error), connection.transaction():
                connection.execute("UPDATE conversation_intake_heads SET candidate=0")

    def test_missing_head_and_widened_trigger_authority_fail_closed(self):
        identity, conversation = str(uuid4()), str(uuid4())
        with open_connection(self.runtime) as connection:
            append(connection, FAMILIES[0], identity, conversation)
        with open_connection(self.operator) as connection:
            connection.execute(
                "DELETE FROM conversation_intake_heads WHERE record_id=%s", (identity,)
            )
        with open_connection(self.runtime) as connection:
            before = connection.execute("SELECT MAX(sequence) AS head FROM events").fetchone()
            with self.assertRaises(Error), connection.transaction():
                append(connection, FAMILIES[0], identity, conversation, "cancelled")
            self.assertEqual(
                connection.execute("SELECT MAX(sequence) AS head FROM events").fetchone(), before
            )
        for privilege, grantee in (
            (sql.SQL("EXECUTE ON FUNCTION maintain_current_intake_head()"), sql.SQL("PUBLIC")),
            (sql.SQL("UPDATE(candidate) ON conversation_intake_heads"), sql.Identifier(self.role)),
        ):
            with open_connection(self.operator) as connection:
                connection.execute(sql.SQL("GRANT {} TO {}").format(privilege, grantee))
            try:
                with (
                    open_connection(self.runtime) as connection,
                    self.assertRaises(CoreStorageUnavailable),
                ):
                    require_runtime_privileges(connection, self.runtime)
            finally:
                with open_connection(self.operator) as connection:
                    connection.execute(sql.SQL("REVOKE {} FROM {}").format(privilege, grantee))

    def test_forward_backfill_preserves_intermediate_scope_and_actor_drift(self):
        conversation, other = str(uuid4()), str(uuid4())
        with predecessor(self) as (connection, migrations):
            identities = []
            for family in FAMILIES:
                identity = str(uuid4())
                first = append(connection, family, identity, conversation)
                append(connection, family, identity, other)
                append(connection, family, identity, conversation, family[-1])
                identities.append((identity, first))
            stable = str(uuid4())
            append(connection, FAMILIES[0], stable, conversation)
            append(connection, FAMILIES[0], stable, conversation, "cancelled")
            actor = str(uuid4())
            append(connection, FAMILIES[1], actor, conversation, actor="principal-one")
            append(connection, FAMILIES[1], actor, conversation, actor="principal-two")
            append(connection, FAMILIES[1], actor, conversation, "removed", actor="principal-one")
            self.assertEqual(run_forward_migrations(connection, migrations=migrations), 1)
            for identity, first in identities:
                selected = head(connection, identity)
                self.assertEqual((selected["invalid"], selected["candidate"]), (1, 1))
                self.assertEqual(selected["first_event_id"], first["id"])
                self.assertEqual(
                    (selected["origin_session_id"], selected["session_id"]),
                    (conversation, conversation),
                )
            self.assertEqual(head(connection, stable)["candidate"], 0)
            self.assertEqual(head(connection, actor)["invalid"], 1)
            append(connection, FAMILIES[0], stable, conversation)
            self.assertEqual(head(connection, stable)["candidate"], 1)

    def test_actual_guard_uses_five_reads_across_terminal_histories(self):
        provider = self.provider()
        conversation = create_conversation(
            clock=lambda: datetime(2026, 10, 5, 12, tzinfo=UTC),
            authority_scope="proof",
            idempotency_key=str(uuid4()),
            actor_id="local.node.operator",
            origin="local.http",
            provider=provider,
        )[0].conversation_id
        metrics, count = [], 0
        for target in (1, 32, 512):
            with provider.session() as session, session.transaction() as scope:
                for _ in range(count, target):
                    self.seed_terminal(session, scope, conversation)
            count = target
            observations = self.observe_guard(provider, conversation)
            metrics.append(
                dict(terminal=target, statements=len(observations), queries=observations)
            )
        # This explicit native-maintenance discriminator is recorded, not hidden
        # setup. Dead index versions after real reserve/cancel churn are engine
        # maintenance work, distinct from application history reconstruction.
        started = time.perf_counter()
        with open_connection(self.operator) as connection:
            connection.execute(
                "VACUUM ANALYZE conversation_intake_heads, conversation_routing_attempts"
            )
        maintenance_seconds = time.perf_counter() - started
        observations = self.observe_guard(provider, conversation)
        metrics.append(
            dict(
                terminal=512,
                after_native_maintenance=True,
                maintenance_seconds=maintenance_seconds,
                statements=len(observations),
                queries=observations,
            )
        )
        evidence = os.environ.get("BRANE_PG_EVIDENCE_DIRECTORY")
        if evidence:
            Path(evidence, "intake-current-work.json").write_text(json.dumps(metrics, indent=2))
        self.assertEqual({window["statements"] for window in metrics}, {5})

    @staticmethod
    def observe_guard(provider, conversation):
        with provider.session() as session, session.transaction() as scope:
            session.require_participants(scope)
            native = session._connection.native_for_validation()
            execute, observations = type(native).execute, []

            def measured(connection, statement, *args, **kwargs):
                if (
                    connection is native
                    and isinstance(statement, str)
                    and statement.startswith(("SELECT", "WITH"))
                ):
                    plan = execute(
                        connection,
                        "EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) " + statement,
                        *args,
                        **kwargs,
                    ).fetchone()["QUERY PLAN"][0]["Plan"]
                    observations.append(
                        dict(
                            buffers=plan.get("Shared Hit Blocks", 0)
                            + plan.get("Shared Read Blocks", 0),
                            rows=plan["Actual Rows"],
                            plan=plan_work(plan),
                        )
                    )
                return execute(connection, statement, *args, **kwargs)

            with patch.object(type(native), "execute", measured):
                session.intake.require_direct_submission_available(
                    conversation, "direct", scope=scope
                )
            return observations

    @staticmethod
    def seed_terminal(session, scope, conversation, *, terminal=True):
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
            brane_id=record.attempt_id, brane_type=ROUTING_ATTEMPT_BRANE, source_event_id=event.id
        )
        session._connection.execute(
            "INSERT INTO conversation_routing_attempts(attempt_id,conversation_id,request_key_digest,"
            "state,revision,turn_id,latest_event_id,payload_json) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s)",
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
        if terminal:
            assert store.advance(record, scope=scope, state="cancelled").state == "cancelled"
        return record

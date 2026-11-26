"""Native Oracle ledger/graph contracts, using an explicitly disposable fixture.

BRANESPACE_TEST_ORACLE_FIXTURE names a private directory with ready.json
(loopback port and service_name) and credentials.json (disposable SYS password).
Each run creates its own owner/runtime users and drops only those exact users.
No Oracle startup-provider eligibility is implied by this substrate slice.
"""

from __future__ import annotations

import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.substrate.branes import RelationParticipant
from branespace.kernel.domain.substrate.events import EventValidationError
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionCommitOutcomeUnknownError,
    TransactionError,
    TransactionRollbackOutcomeUnknownError,
    TransactionScopeError,
)
from tests.support.substrate.oracle import (
    ORACLE_AVAILABLE,
    ORACLE_REQUIRED,
    OracleFixture,
    oracledb,
)


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleCreationLookupTests(OracleFixture, unittest.TestCase):
    """Creation indexes must retain the original canonical candidate set."""

    initialize_storage = False

    @classmethod
    def setUpClass(cls):
        from branespace.data_layer.oracle.database.migrations import load_migrations

        super().setUpClass()
        with (
            oracledb.connect(
                user=cls.owner.user, password=cls.owner.password(), **cls.native
            ) as db,
            db.cursor() as cursor,
        ):
            cursor.execute(
                "CREATE TABLE events (sequence NUMBER PRIMARY KEY, "
                "event_type VARCHAR2(128), payload_json CLOB CHECK (payload_json IS JSON))"
            )
            cursor.execute("CREATE TABLE relations (id VARCHAR2(36) PRIMARY KEY)")
            cursor.execute(
                "CREATE TABLE relation_participants (relation_id VARCHAR2(36), "
                "target_type VARCHAR2(32),target_id VARCHAR2(36))"
            )
            cls.migrations = tuple(
                item
                for item in load_migrations()
                if item.name.endswith(("turn_creation_lookup", "catalog_operation_lookup"))
            )
            for migration in cls.migrations:
                cursor.execute(migration.source)

    def setUp(self):
        self.db = self.enterContext(
            oracledb.connect(user=self.owner.user, password=self.owner.password(), **self.native)
        )
        self.cursor = self.enterContext(self.db.cursor())
        self.cursor.execute("DELETE FROM events")

    def insert(self, rows):
        self.cursor.executemany(
            "INSERT INTO events VALUES (:1,:2,:3)",
            [(index, kind, payload) for index, (kind, payload) in enumerate(rows, 1)],
        )
        self.db.commit()

    def test_catalog_locator_keeps_exact_malformed_and_oversized_candidates(self):
        from branespace.data_layer.oracle.database.event_queries import (
            CATALOG_OPERATION_LOOKUP,
            catalog_operation_match,
            identity_match,
        )
        from branespace.kernel.domain.tools.remote.operations import CATALOG_EVENTS

        target, other = str(uuid4()), str(uuid4())
        payloads = [
            json.dumps({"operation_id": value})
            for value in (
                target,
                other,
                None,
                1,
                True,
                [target],
                {"nested": target},
                target + " ",
                "?",
                "x" * 600,
                "é" * 300,
            )
        ]
        payloads += [
            json.dumps({"operation_id": target})[:-1] + ',"nested":{"x":1,"x":2}}',
            '{"operation_id":"' + target + '","operation_id":"' + other + '"}',
            '{"operation_id":"' + other + '","operation_id":"' + target + '"}',
        ]
        self.insert([(kind, payload) for kind in CATALOG_EVENTS for payload in payloads])
        for kind in CATALOG_EVENTS:
            for value in (target, other, "?", "x" * 600, "é" * 300):
                args = dict(kind=kind, identity=value)
                base = "SELECT sequence FROM events WHERE event_type=:kind AND "
                self.cursor.execute(
                    base + identity_match("operation_id", "identity") + " ORDER BY sequence", args
                )
                original = self.cursor.fetchall()
                self.cursor.execute(
                    base + catalog_operation_match("identity") + " ORDER BY sequence", args
                )
                self.assertEqual(self.cursor.fetchall(), original)
                self.assertTrue(original)
        self.assertTrue(
            any(
                " ".join(CATALOG_OPERATION_LOOKUP.split()) in " ".join(item.source.split())
                for item in self.migrations
            )
        )

    def test_catalog_lineage_uses_its_index(self):
        from branespace.data_layer.oracle.database.event_queries import catalog_operation_match

        target = str(uuid4())
        self.insert(
            [
                (
                    "kernel.agent_tool.catalog.observed",
                    json.dumps(
                        {
                            "operation_id": target if i == 2000 else str(uuid4()),
                            "record": "x" * 512,
                        }
                    ),
                )
                for i in range(2001)
            ]
        )
        self.cursor.callproc("DBMS_STATS.GATHER_TABLE_STATS", [self.owner.user, "EVENTS"])
        query = (
            "SELECT sequence FROM events WHERE event_type='kernel.agent_tool.catalog.observed' AND "
            + catalog_operation_match("identity")
        )
        self.cursor.execute(
            "EXPLAIN PLAN SET STATEMENT_ID='catalog' FOR " + query, {"identity": target}
        )
        self.cursor.execute("SELECT object_name FROM plan_table WHERE statement_id='catalog'")
        self.assertIn(("EVENTS_CATALOG_OPERATION_IDENTITY",), self.cursor.fetchall())
        self.cursor.execute(query, {"identity": target})
        self.assertEqual(self.cursor.fetchall(), [(2001,)])

    def test_catalog_relation_join_retains_adjacent_and_duplicate_candidates(self):
        from branespace.data_layer.agent_custody.graph_sets.catalogs import _catalog_query

        direct, adjacent, foreign, absent = (str(uuid4()) for _ in range(4))
        self.cursor.executemany(
            "INSERT INTO relations VALUES (:1)", [(value,) for value in (direct, adjacent, foreign)]
        )
        self.cursor.executemany(
            "INSERT INTO relation_participants VALUES (:1,:2,:3)",
            [
                (direct, "brane", direct),
                (adjacent, "brane", direct),
                (adjacent, "brane", direct),
                (foreign, "event", direct),
            ],
        )
        for identities in ((direct,), (direct, direct, absent), (adjacent,), (absent,)):
            with self.subTest(identities=identities):
                header = (
                    "WITH cg_requested(operation_id) AS ("
                    + " UNION ALL ".join(
                        f"SELECT :cg_id{i} FROM dual" for i in range(len(identities))
                    )
                    + ") "
                )
                parameters = {f"cg_id{i}": value for i, value in enumerate(identities)}
                original = (
                    "SELECT * FROM relations WHERE id IN (SELECT operation_id FROM cg_requested) "
                    "OR id IN (SELECT relation_id FROM relation_participants WHERE target_type='brane' "
                    "AND target_id IN (SELECT operation_id FROM cg_requested))"
                )
                self.cursor.execute(header + original, parameters)
                expected = sorted(self.cursor.fetchall())
                self.cursor.execute(
                    header + _catalog_query(identities, "oracle")[3]["relation"], parameters
                )
                self.assertEqual(sorted(self.cursor.fetchall()), expected)
                self.assertEqual(
                    len(expected),
                    0 if identities == (absent,) else 1 if identities == (adjacent,) else 2,
                )

    def test_creation_locators_preserve_typed_duplicate_and_oversized_facts(self):
        from branespace.data_layer.oracle.database.event_queries import (
            CREATION_LOOKUPS,
            creation_identity_match,
            identity_match,
        )

        target, other = str(uuid4()), str(uuid4())
        rows = []
        for field in CREATION_LOOKUPS:
            kind = "kernel." + field.removesuffix("_id") + ".created"
            payloads = [
                json.dumps({field: value})
                for value in (
                    target,
                    target,
                    other,
                    None,
                    123,
                    True,
                    [target],
                    {"nested": target},
                    target + "suffix",
                    "",
                    "?",
                    "x" * 600,
                    "é" * 300,
                )
            ]
            payloads += [
                "{}",
                '{"'
                + field
                + '":'
                + json.dumps(target)
                + ',"'
                + field
                + '":'
                + json.dumps(other)
                + "}",
                '{"'
                + field
                + '":'
                + json.dumps(other)
                + ',"'
                + field
                + '":'
                + json.dumps(target)
                + "}",
                json.dumps({field: target})[:-1] + ',"nested":{"x":1,"x":2}}',
            ]
            rows.extend((kind, payload) for payload in payloads)
        self.insert(rows)
        for field, expression in CREATION_LOOKUPS.items():
            kind = "kernel." + field.removesuffix("_id") + ".created"
            for value in (target, other, "?", "x" * 600, "é" * 300):
                with self.subTest(field=field, value_length=len(value)):
                    base = "SELECT sequence FROM events WHERE event_type=:kind AND "
                    args = dict(kind=kind, identity=value)
                    self.cursor.execute(
                        base + identity_match(field, "identity") + " ORDER BY sequence", args
                    )
                    original = self.cursor.fetchall()
                    self.cursor.execute(
                        base + creation_identity_match(field, "identity") + " ORDER BY sequence",
                        args,
                    )
                    self.assertEqual(self.cursor.fetchall(), original)
                    self.assertTrue(original)
            self.assertTrue(
                any(
                    " ".join(expression.split()) in " ".join(item.source.split())
                    for item in self.migrations
                )
            )

    def test_selected_creations_use_indexes_without_scanning_unrelated_creations(self):
        from time import perf_counter

        from branespace.data_layer.oracle.database.event_queries import (
            CREATION_LOOKUPS,
            creation_identity_match,
            identity_match,
        )

        target = str(uuid4())
        self.insert(
            [
                (
                    "kernel." + field.removesuffix("_id") + ".created",
                    json.dumps({field: target if i == 2000 else str(uuid4()), "record": "x" * 512}),
                )
                for field in CREATION_LOOKUPS
                for i in range(2001)
            ]
        )
        self.cursor.callproc("DBMS_STATS.GATHER_TABLE_STATS", [self.owner.user, "EVENTS"])
        samples = {}
        for field in CREATION_LOOKUPS:
            kind = "kernel." + field.removesuffix("_id") + ".created"
            base = "SELECT sequence FROM events WHERE event_type=:kind AND "
            args = dict(kind=kind, identity=target)
            indexed = base + creation_identity_match(field, "identity")
            self.cursor.execute(
                "EXPLAIN PLAN SET STATEMENT_ID='" + field + "' FOR " + indexed, args
            )
            self.cursor.execute(
                "SELECT object_name FROM plan_table WHERE statement_id=:identity",
                dict(identity=field),
            )
            expected_index = "EVENTS_" + field.removesuffix("_id").upper() + "_CREATION_IDENTITY"
            self.assertIn((expected_index,), self.cursor.fetchall())
            for name, predicate in (
                ("original", identity_match(field, "identity")),
                ("indexed", creation_identity_match(field, "identity")),
            ):
                times = []
                for _ in range(3):
                    started = perf_counter()
                    self.cursor.execute(base + predicate, args)
                    self.assertEqual(len(self.cursor.fetchall()), 1)
                    times.append(round((perf_counter() - started) * 1000, 3))
                samples[field + "." + name] = times
        print("creation_lookup_ms=" + json.dumps(samples))


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleExecutionLookupTests(OracleFixture, unittest.TestCase):
    initialize_storage = False

    @classmethod
    def setUpClass(cls):
        from branespace.data_layer.oracle.database.migrations import load_migrations

        super().setUpClass()
        with (
            oracledb.connect(
                user=cls.owner.user, password=cls.owner.password(), **cls.native
            ) as db,
            db.cursor() as cursor,
        ):
            cursor.execute(
                "CREATE TABLE events (sequence NUMBER PRIMARY KEY, "
                "event_type VARCHAR2(128), payload_json CLOB CHECK (payload_json IS JSON))"
            )
            cls.migrations = tuple(
                item for item in load_migrations() if item.name.endswith("run_event_lookup")
            )
            for migration in cls.migrations:
                cursor.execute(migration.source)

    def setUp(self):
        self.db = self.enterContext(
            oracledb.connect(user=self.owner.user, password=self.owner.password(), **self.native)
        )
        self.cursor = self.enterContext(self.db.cursor())
        self.cursor.execute("DELETE FROM events")

    def insert(self, payloads):
        self.cursor.executemany(
            "INSERT INTO events VALUES (:1,'test.event',:2)",
            [(index, payload) for index, payload in enumerate(payloads, 1)],
        )
        self.db.commit()

    def test_execution_candidates_preserve_duplicates_types_lengths_and_order(self):
        from branespace.data_layer.oracle.database.event_queries import (
            EXECUTION_LOOKUPS,
            identity_match,
        )
        from branespace.data_layer.oracle.substrate.events import _correlation

        target, other = str(uuid4()), str(uuid4())
        values = (
            target,
            target,
            other,
            None,
            123,
            True,
            [target],
            {"nested": target},
            target + "suffix",
            "",
            "?",
            "x" * 600,
            "é" * 300,
            "é" + target,
        )
        payloads = ["{}", json.dumps({"job_id": target, "run_id": target})]
        for field in EXECUTION_LOOKUPS:
            payloads.extend(json.dumps({field: value}) for value in values)
            payloads.extend(
                (
                    '{"'
                    + field
                    + '":'
                    + json.dumps(target)
                    + ',"'
                    + field
                    + '":'
                    + json.dumps(other)
                    + "}",
                    '{"'
                    + field
                    + '":'
                    + json.dumps(other)
                    + ',"'
                    + field
                    + '":'
                    + json.dumps(target)
                    + "}",
                    json.dumps({field: target})[:-1] + ',"nested":{"x":1,"x":2}}',
                )
            )
        self.insert(payloads)
        for value in (target, other, "?", "x" * 600, "é" * 300, "é" + target):
            for fields in (("job_id",), ("run_id",), ("job_id", "run_id")):
                with self.subTest(fields=fields, value_length=len(value)):
                    args = dict.fromkeys(fields, value)
                    original = " OR ".join(
                        "(" + identity_match(field, field) + ")" for field in fields
                    )
                    indexed = " OR ".join(
                        "(" + _correlation(field, value) + ")" for field in fields
                    )
                    base = "SELECT sequence FROM events WHERE "
                    for tail in (
                        " ORDER BY sequence",
                        " ORDER BY sequence FETCH FIRST 1 ROWS ONLY",
                    ):
                        self.cursor.execute(base + original + tail, args)
                        expected = self.cursor.fetchall()
                        self.cursor.execute(base + indexed + tail, args)
                        self.assertEqual(self.cursor.fetchall(), expected)
                        self.assertTrue(expected)
        for expression in EXECUTION_LOOKUPS.values():
            self.assertTrue(
                any(
                    " ".join(expression.split()) in " ".join(item.source.split())
                    for item in self.migrations
                )
            )

    def test_model_steering_run_lookup_keeps_conflicting_and_malformed_turn_evidence(self):
        from branespace.data_layer.agent_custody.turns.run_binding import input_run_turn_query
        from branespace.data_layer.oracle.database.event_queries import execution_identity_match

        run, projected, historical, ambiguous, foreign = (str(uuid4()) for _ in range(5))
        turn_event = "kernel.conversation.turn.agent_run_bound"
        payload = json.dumps({"run_id": run, "turn_id": ambiguous})
        events = [
            (turn_event, json.dumps({"run_id": run, "turn_id": historical})),
            (turn_event, payload[:-1] + ',"nested":{"k":1,"k":2}}'),
            (turn_event, json.dumps({"run_id": run, "turn_id": "invalid"})),
            (turn_event, json.dumps({"run_id": [run], "turn_id": foreign})),
            ("unrelated.event", json.dumps({"run_id": run, "turn_id": foreign})),
        ]
        self.cursor.executemany(
            "INSERT INTO events VALUES (:1,:2,:3)",
            [(index, kind, value) for index, (kind, value) in enumerate(events, 1)],
        )
        query = input_run_turn_query("oracle")
        self.assertIn(execution_identity_match("run_id", "input_run"), query)
        self.cursor.execute(
            "WITH conversation_agent_turns AS (SELECT :projected AS turn_id, :input_run AS run_id FROM dual) "
            + query,
            dict(
                input_run=run, projected=projected, input_turn_pattern="kernel.conversation.turn.%"
            ),
        )
        self.assertEqual({row[0] for row in self.cursor}, {projected, historical, ambiguous, None})

    def test_job_or_run_query_uses_sparse_indexes(self):
        from time import perf_counter

        from branespace.data_layer.oracle.database.event_queries import identity_match
        from branespace.data_layer.oracle.substrate.events import _correlation

        target = str(uuid4())
        self.insert(
            [
                json.dumps({field: str(uuid4()), "record": "x" * 1024})
                for field in ("job_id", "run_id", "unrelated")
                for _ in range(2000)
            ]
            + [
                json.dumps({"job_id": target, "run_id": target}),
                json.dumps({"run_id": target}),
                json.dumps({"job_id": target}),
            ]
        )
        self.cursor.callproc("DBMS_STATS.GATHER_TABLE_STATS", [self.owner.user, "EVENTS"])
        args = dict(job_id=target, run_id=target)
        queries = {
            name: "SELECT sequence FROM events WHERE ("
            + match("job_id")
            + ") OR ("
            + match("run_id")
            + ") ORDER BY sequence"
            for name, match in (
                ("original", lambda field: identity_match(field, field)),
                ("indexed", lambda field: _correlation(field, target)),
            )
        }
        self.cursor.execute(
            "EXPLAIN PLAN SET STATEMENT_ID='execution_lookup' FOR " + queries["indexed"], args
        )
        self.cursor.execute(
            "SELECT object_name FROM plan_table WHERE statement_id='execution_lookup'"
        )
        plan = self.cursor.fetchall()
        self.assertIn(("EVENTS_JOB_IDENTITY",), plan)
        self.assertIn(("EVENTS_RUN_IDENTITY",), plan)
        samples = {name: [] for name in queries}
        for cycle in range(5):
            for name in tuple(queries) if cycle % 2 == 0 else tuple(reversed(queries)):
                started = perf_counter()
                self.cursor.execute(queries[name], args)
                self.assertEqual(self.cursor.fetchall(), [(6001,), (6002,), (6003,)])
                samples[name].append(round((perf_counter() - started) * 1000, 3))
        print("execution_lookup_ms=" + json.dumps(samples))


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleSubstrateTests(OracleFixture, unittest.TestCase):
    def append(self, session, payload=None, *, event_type=None):
        return session.events.append(
            event_type=event_type or "test.oracle." + str(uuid4()),
            actor_id=None,
            source="test.oracle",
            payload=payload or {},
        )

    def test_kernel_graph_commands_survive_fresh_native_connections(self):
        with self.session() as session:
            first = session.service.create_brane(brane_type="core.message", actor_id=None)
            second = session.service.create_brane(brane_type="core.artifact", actor_id=None)
            relation = session.service.create_relation(
                relation_type="derived_from",
                actor_id="principal.local",
                participants=(
                    RelationParticipant("source", "brane", first.id, 1),
                    RelationParticipant("output", "brane", second.id, 2),
                ),
            )
        with self.session() as reader, reader.transactions.read_snapshot():
            self.assertEqual(reader.branes.get_brane(first.id), first)
            self.assertEqual(reader.relations.get_relation(relation.id), relation)
            self.assertEqual(reader.relations.list_relations_for_brane(first.id), (relation,))
            self.assertEqual(
                reader.relations.find_relation_by_type_and_participants(
                    relation_type=relation.relation_type, participants=relation.participants
                ),
                relation,
            )
            self.assertEqual(
                reader.events.get_event(first.source_event_id).payload["brane_id"], first.id
            )

    def test_event_and_projection_rollback_together(self):
        with self.session() as session:
            with self.assertRaises(LookupError), session.transactions.transaction() as scope:
                brane = session.service.create_brane_in_current_transaction(
                    scope=scope, brane_type="fixture.rollback", actor_id=None
                )
                raise LookupError("reject the whole command")
            session.transactions.require_rolled_back(scope)
        with self.session() as reader, reader.transactions.read_snapshot():
            self.assertIsNone(reader.events.get_event(brane.source_event_id))
            self.assertIsNone(reader.branes.get_brane(brane.id))

    def test_rejected_relation_restores_savepoint_when_outer_command_continues(self):
        with self.session() as session, session.transactions.transaction():
            event = self.append(session)
            missing = str(uuid4())
            with self.assertRaises(oracledb.Error):
                session.relations.create_relation(
                    relation_id=missing,
                    relation_type="fixture.invalid",
                    source_event_id=event.id,
                    participants=(
                        RelationParticipant("one", "event", event.id, 1),
                        RelationParticipant("two", "brane", str(uuid4()), 2),
                    ),
                )
            self.assertIsNone(session.relations.get_relation(missing))
            after = self.append(session)
        with self.session() as reader:
            self.assertEqual(reader.events.get_event(after.id), after)
            self.assertIsNone(reader.relations.get_relation(missing))

    def test_bounded_participant_batches_preserve_rows_and_fragment_rollback(self):
        from branespace.data_layer.oracle.database import statements

        participants = tuple(
            RelationParticipant("member", "event", str(uuid4()), index + 1) for index in range(101)
        )
        with self.session() as session, session.transactions.transaction():
            event = self.append(session)
            with patch.object(statements, "execute", wraps=statements.execute) as submitted:
                relation = session.relations.create_relation(
                    relation_id=str(uuid4()),
                    relation_type="fixture.batched",
                    source_event_id=event.id,
                    participants=participants,
                    weight=0.25,
                    schema_version=2,
                )
            batches = [
                call
                for call in submitted.call_args_list
                if call.args[1].startswith("INSERT INTO relation_participants ")
            ]
            self.assertEqual(len(batches), 2)
            self.assertEqual(session.relations.get_relation(relation.id), relation)
            failed_id = str(uuid4())
            invalid = participants[:100] + (
                RelationParticipant("missing", "brane", str(uuid4()), 101),
            )
            with self.assertRaises(oracledb.Error):
                session.relations.create_relation(
                    relation_id=failed_id,
                    relation_type="fixture.batched.failure",
                    source_event_id=event.id,
                    participants=invalid,
                )
            self.assertIsNone(session.relations.get_relation(failed_id))
            with session.connection.cursor() as cursor:
                cursor.execute(
                    "SELECT COUNT(*) FROM relation_participants WHERE relation_id=:id", id=failed_id
                )
                self.assertEqual(cursor.fetchone()[0], 0)
            after = self.append(session)
        with self.session() as reader, reader.transactions.read_snapshot():
            self.assertEqual(reader.relations.get_relation(relation.id), relation)
            self.assertEqual(relation.participants, participants)
            self.assertEqual((relation.weight, relation.schema_version), (0.25, 2))
            self.assertEqual(reader.events.get_event(after.id), after)
            self.assertIsNone(reader.relations.get_relation(failed_id))

    def test_append_only_is_enforced_natively_and_runtime_has_no_ddl(self):
        with self.session() as session, session.transactions.transaction():
            event = self.append(session)
        with self.session(owner=True) as session, session.transactions.transaction():
            for statement in (
                "UPDATE events SET source='changed' WHERE id=:id",
                "DELETE FROM events WHERE id=:id",
            ):
                with (
                    session.connection.cursor() as cursor,
                    self.assertRaises(oracledb.Error) as captured,
                ):
                    cursor.execute(statement, id=event.id)
                self.assertEqual(captured.exception.args[0].code, 20002)
        with self.session() as session:
            for statement in (
                "TRUNCATE TABLE events",
                "ALTER TABLE events ADD forbidden NUMBER",
                "CREATE TABLE forbidden (id NUMBER)",
                "DROP TABLE events",
            ):
                with session.connection.cursor() as cursor, self.assertRaises(oracledb.Error):
                    cursor.execute(statement)
            self.assertEqual(session.events.get_event(event.id), event)

    def test_contended_writer_never_enters_body_and_resumes_after_release(self):
        with self.session() as holder, holder.transactions.transaction():
            first = self.append(holder)
            with (
                self.session() as waiting,
                self.assertRaises(TransactionAdmissionBusy),
                waiting.transactions.transaction(defer_unstarted=True),
            ):
                self.fail("contention entered the caller body")
            with self.session() as reader, reader.transactions.read_snapshot():
                self.assertIsNone(reader.events.get_event(first.id))
                self.assertLess(reader.events.head_sequence(), first.sequence)
        with self.session() as writer, writer.transactions.transaction():
            second = self.append(writer)
            self.assertGreater(second.sequence, first.sequence)
        with self.session() as reader:
            self.assertEqual(reader.events.get_event_at_sequence(first.sequence), first)
            self.assertEqual(reader.events.get_event_at_sequence(second.sequence), second)

    def test_multiple_queries_retain_one_snapshot_across_another_commit(self):
        with self.session() as reader, reader.transactions.read_snapshot():
            head = reader.events.head_sequence()
            with self.session() as writer:
                brane = writer.service.create_brane(brane_type="fixture.snapshot", actor_id=None)
            self.assertEqual(reader.events.head_sequence(), head)
            self.assertIsNone(reader.events.get_event(brane.source_event_id))
            self.assertIsNone(reader.branes.get_brane(brane.id))
        with self.session() as reader, reader.transactions.read_snapshot():
            self.assertEqual(reader.branes.get_brane(brane.id), brane)

    def test_first_command_receipt_preserves_a_concurrent_read_snapshot(self):
        from branespace.kernel.domain.governance.command_idempotency import CommandIdempotencyScope

        key = {
            "scope": CommandIdempotencyScope("fixture.command", "local.cli", "fixture.scope"),
            "idempotency_key": str(uuid4()),
        }
        with self.session() as reader, self.session() as writer:
            with reader.transactions.read_snapshot():
                self.assertIsNone(reader.commands.get(**key))
                with writer.transactions.transaction():
                    receipt = writer.commands.reserve(
                        **key,
                        request_digest="sha256:" + "1" * 64,
                        selected_provider_id=None,
                        invocation_id=None,
                        now="2026-10-01T00:00:00Z",
                        expires_at="2026-10-02T00:00:00Z",
                    )
                self.assertIsNone(reader.commands.get(**key))
            with reader.transactions.read_snapshot():
                self.assertEqual(reader.commands.get(**key), receipt.record)

    def test_segment_maintenance_preserves_existing_extents_and_unrelated_tables(self):
        from branespace.data_layer.oracle.database.connection import _SUBSTRATE_TABLES
        from branespace.data_layer.oracle.database.locks import session_lock
        from branespace.data_layer.oracle.database.migrations import (
            _materialize_core_segments,
        )

        with (
            self.session(owner=True) as owner,
            owner.connection.cursor() as cursor,
            session_lock(owner.connection, self.owner.namespace, "initialization") as custody,
        ):
            cursor.execute(
                "CREATE TABLE fixture_deferred_other (id NUMBER) SEGMENT CREATION DEFERRED"
            )
            try:
                allocated = dict(
                    cursor.execute("SELECT table_name,segment_created FROM user_tables")
                )
                self.assertEqual(
                    {name for name in _SUBSTRATE_TABLES if allocated.get(name) != "YES"}, set()
                )
                inspect_extents = (
                    "SELECT segment_name,extents FROM user_segments "
                    "WHERE segment_name IN ('EVENTS','BRANES','RELATIONS','RELATION_PARTICIPANTS',"
                    "'CONVERSATION_PENDING_INPUTS','CONVERSATION_ROUTING_ATTEMPTS') "
                    "ORDER BY segment_name"
                )
                existing = cursor.execute(inspect_extents).fetchall()
                self.assertEqual(
                    [name for name, _ in existing],
                    [
                        "BRANES",
                        "CONVERSATION_PENDING_INPUTS",
                        "CONVERSATION_ROUTING_ATTEMPTS",
                        "EVENTS",
                        "RELATIONS",
                        "RELATION_PARTICIPANTS",
                    ],
                )
                _materialize_core_segments(owner.connection, require_custody=custody.require_held)
                self.assertEqual(cursor.execute(inspect_extents).fetchall(), existing)
                self.assertEqual(
                    cursor.execute(
                        "SELECT segment_created FROM user_tables WHERE table_name='FIXTURE_DEFERRED_OTHER'"
                    ).fetchone(),
                    ("NO",),
                )
            finally:
                cursor.execute("DROP TABLE fixture_deferred_other PURGE")

    def test_lost_commit_acknowledgement_is_unknown_without_replaying(self):
        with self.session(lost="commit") as session:
            with (
                self.assertRaises(TransactionCommitOutcomeUnknownError),
                session.transactions.transaction() as scope,
            ):
                event = self.append(session)
            with self.assertRaises(TransactionScopeError):
                session.transactions.require_rolled_back(scope)
            with self.assertRaises(TransactionError), session.transactions.transaction():
                self.fail("uncertain connection reused")
        with self.session() as reader:
            self.assertEqual(reader.events.get_event(event.id), event)
            self.assertEqual(
                reader.events.list_events_by_type(event_types=(event.event_type,)), (event,)
            )

    def test_lost_rollback_acknowledgement_is_not_confirmed_abort(self):
        with self.session(lost="rollback") as session:
            with (
                self.assertRaises(TransactionRollbackOutcomeUnknownError),
                session.transactions.transaction() as scope,
            ):
                event = self.append(session)
                raise LookupError("synthetic body failure")
            with self.assertRaises(TransactionScopeError):
                session.transactions.require_rolled_back(scope)
        with self.session() as reader:
            self.assertIsNone(reader.events.get_event(event.id))

    def test_scope_rejects_foreign_connection_thread_and_completed_use(self):
        with self.session() as first, self.session() as second:
            with first.transactions.transaction() as scope:
                with self.assertRaises(TransactionScopeError):
                    second.transactions.require_active(scope)
                with self.assertRaises(TransactionScopeError):
                    first.transactions.require_active_for_connection(
                        scope, connection=second.connection
                    )
                with (
                    ThreadPoolExecutor(max_workers=1) as workers,
                    self.assertRaises(TransactionScopeError),
                ):
                    workers.submit(first.transactions.require_active, scope).result(timeout=2)
            with self.assertRaises(TransactionScopeError):
                first.transactions.require_active(scope)

    def test_readonly_snapshot_rejects_native_mutation_and_nested_transactions(self):
        with self.session() as session, session.transactions.read_snapshot():
            with self.assertRaises(TransactionError), session.transactions.transaction():
                self.fail("nested writer entered")
            with session.connection.cursor() as cursor, self.assertRaises(oracledb.Error):
                cursor.execute(
                    "INSERT INTO events (id,event_type,source,payload_json) "
                    "VALUES (:id,'test.readonly','test','{}')",
                    id=str(uuid4()),
                )

    def test_json_string_correlations_filter_before_limit(self):
        kind, identity = "test.correlated." + str(uuid4()), "Abé" + str(uuid4())
        with self.session() as session, session.transactions.transaction():
            for value in (identity.lower(), 123, None, [identity], {"nested": identity}, True):
                self.append(session, {"run_id": value}, event_type=kind)
            wanted = self.append(
                session, {"run_id": identity, "operation_id": "operation"}, event_type=kind
            )
        with self.session() as reader, reader.transactions.read_snapshot():
            self.assertEqual(
                reader.events.list_events_by_type(event_types=(kind,), run_id=identity, limit=1),
                (wanted,),
            )
            self.assertEqual(
                reader.events.list_events_for_run_by_type(
                    run_id=identity, event_type=kind, operation_id="operation", limit=1
                ),
                (wanted,),
            )
            self.assertEqual(
                reader.events.list_events_for_job_or_run(job_id=str(uuid4()), run_id=identity),
                (wanted,),
            )
            self.assertEqual(reader.events.list_events_by_type(event_types=()), ())

    def test_json_text_preserves_empty_values_unicode_and_large_payloads(self):
        payload = {"empty": "", "null": None, "unicode": "é🙂東京", "large": "α" * 33000}
        with self.session() as session, session.transactions.transaction():
            event = self.append(session, payload)
        with self.session() as reader:
            self.assertEqual(reader.events.get_event(event.id), event)
            self.assertEqual(
                reader.events.read_results_after(after_sequence=event.sequence - 1, limit=1)[
                    0
                ].event,
                event,
            )

    def test_duplicate_keys_remain_visible_to_canonical_validation(self):
        event_id = str(uuid4())
        with (
            self.session() as session,
            session.transactions.transaction(),
            session.connection.cursor() as cursor,
        ):
            cursor.execute(
                "INSERT INTO events (id,event_type,source,payload_json) "
                "VALUES (:id,'test.ambiguous','test',:payload)",
                id=event_id,
                payload='{"private":"one","private":"two"}',
            )
            cursor.execute("SELECT sequence FROM events WHERE id=:id", id=event_id)
            sequence = cursor.fetchone()[0]
        with self.session() as reader:
            with self.assertRaises(EventValidationError) as captured:
                reader.events.get_event(event_id)
            self.assertIsNone(captured.exception.__context__)
            diagnostic = reader.events.read_results_after(after_sequence=sequence - 1, limit=1)[0]
            self.assertIsNone(diagnostic.event)
            self.assertEqual(diagnostic.error, "payload must decode from valid JSON.")

    def test_cached_event_queries_keep_each_raw_json_value(self):
        kind = "test.cached-json." + str(uuid4())
        created = []
        with self.session() as session, session.transactions.transaction():
            for index in range(36):
                payload = {
                    "index": index,
                    "identity": str(uuid4()),
                    "text": "é🙂" * (1, 300, 17000)[index % 3],
                    "empty": "",
                    "null": None,
                }
                event = self.append(session, payload, event_type=kind)
                created.append(event)
                self.assertEqual(event.payload, payload)
                self.assertEqual(session.events.get_event(created[0].id), created[0])
                self.assertEqual(session.events.get_event(event.id), event)
            self.assertEqual(
                session.events.list_events_by_type(event_types=(kind,)), tuple(created)
            )
        with self.session() as session:
            for event in reversed(created):
                self.assertEqual(session.events.get_event(event.id), event)

    def test_empty_cached_lookup_preserves_raw_json_after_insert(self):
        from branespace.data_layer.oracle.database.statements import execute, row

        event_id = str(uuid4())
        statement = "SELECT * FROM events WHERE id=:id"
        payload = '{"ordinary":"first","ordinary":"second"}'
        with self.session() as session, session.transactions.transaction():
            self.assertIsNone(row(session.connection, statement, {"id": event_id}))
            execute(
                session.connection,
                "INSERT INTO events (id,event_type,source,payload_json) "
                "VALUES (:id,'test.cached-json','test',:payload)",
                {"id": event_id, "payload": payload},
            )
            for _ in range(3):
                self.assertEqual(
                    row(session.connection, statement, {"id": event_id})["payload_json"], payload
                )

    def test_relation_inventory_and_adjacency_keep_complete_ordered_participants(self):
        kind = "test.graph." + str(uuid4())
        anchor = str(uuid4())
        with self.session() as session, session.transactions.transaction():
            event = self.append(session)
            created = []
            for _ in range(3):
                created.append(
                    session.relations.create_relation(
                        relation_id=str(uuid4()),
                        relation_type=kind,
                        source_event_id=event.id,
                        participants=(
                            RelationParticipant("anchor", "event", anchor, 1),
                            RelationParticipant("peer", "event", str(uuid4()), 2),
                        ),
                    )
                )
        expected = tuple(sorted(created, key=lambda x: (x.created_at, x.id)))
        with self.session() as reader, reader.transactions.read_snapshot():
            self.assertEqual(
                reader.relations.list_relations_for_target_by_types(
                    target_type="event", target_id=anchor, relation_types=(kind,), limit=10
                ),
                expected,
            )
            self.assertEqual(
                tuple(
                    r.relation
                    for r in reader.relations.read_results_by_types(
                        relation_types=(kind,), limit=10
                    )
                ),
                expected,
            )
            page = reader.relations.read_adjacency_window(
                anchor_target_type="event",
                anchor_target_id=anchor,
                relation_type=kind,
                limit=1,
                after_sequence=0,
            )
            self.assertEqual(len(page), 3)
            self.assertEqual({r.source_event_sequence for r in page}, {event.sequence})
            self.assertEqual(
                reader.relations.read_adjacency_window(
                    anchor_target_type="event",
                    anchor_target_id=anchor,
                    relation_type=kind,
                    limit=1,
                    before_sequence=event.sequence,
                ),
                (),
            )

    def test_runtime_credentials_cannot_read_an_unrelated_owner_namespace(self):
        with (
            self.session() as session,
            session.connection.cursor() as cursor,
            self.assertRaises(oracledb.Error),
        ):
            cursor.execute("SELECT password FROM SYS.USER$")

    def test_binary_identity_and_ordering_do_not_use_linguistic_session_defaults(self):
        kind = "test.exact." + str(uuid4())
        with self.session() as session, session.transactions.transaction():
            event = self.append(session, {"job_id": "Aé"}, event_type=kind)
        with self.session() as reader:
            self.assertEqual(
                reader.events.list_events_by_type(event_types=(kind,), job_id="Aé"), (event,)
            )
            for value in ("aé", "Ae", "Aé "):
                if value.endswith(" "):
                    with self.assertRaises(ValueError):
                        reader.events.list_events_by_type(event_types=(kind,), job_id=value)
                else:
                    self.assertEqual(
                        reader.events.list_events_by_type(event_types=(kind,), job_id=value), ()
                    )

    def test_rejects_scope_free_writes_without_creating_an_event(self):
        with self.session() as session:
            before = session.events.head_sequence()
            with self.assertRaises(TransactionScopeError):
                self.append(session)
            self.assertEqual(session.events.head_sequence(), before)

    def test_connection_failure_exposes_only_closed_storage_diagnostic(self):
        from branespace.data_layer.oracle.database.connection import open_connection

        with (
            self.assertRaises(ConversationStorageError) as captured,
            open_connection(replace(self.runtime, password=lambda: "synthetic-incorrect-password")),
        ):
            self.fail("incorrect password admitted")
        self.assertEqual(str(captured.exception), "Oracle storage is unavailable.")

    def test_namespace_with_synonyms_is_not_admitted_as_owned_storage(self):
        from branespace.data_layer.oracle.database.connection import open_connection

        # The runtime owns no tables. A private synonym must not make it look
        # like a second Core namespace or redirect an owned-table query.
        with self.admin() as admin, admin.cursor() as cursor:
            for table in (
                "events",
                "branes",
                "relations",
                "relation_participants",
                "core_write_serialization",
            ):
                cursor.execute(
                    f"CREATE SYNONYM {self.runtime.user}.{table} FOR {self.owner.user}.{table}"
                )
        with (
            self.assertRaisesRegex(ConversationStorageError, "substrate is incomplete"),
            open_connection(replace(self.runtime, namespace=self.runtime.user)),
        ):
            self.fail("synonyms admitted as owned storage")

    def test_native_statement_failure_is_rolled_back_before_sequence_reuse(self):
        with self.session() as session:
            with self.assertRaises(oracledb.Error), session.transactions.transaction():
                rolled_back = self.append(session)
                # A duplicate projected identifier fails after canonical append.
                session.branes.create_brane(
                    brane_id="duplicate." + rolled_back.id,
                    brane_type="test",
                    source_event_id=rolled_back.id,
                )
                session.branes.create_brane(
                    brane_id="duplicate." + rolled_back.id,
                    brane_type="test",
                    source_event_id=rolled_back.id,
                )
            with session.transactions.transaction():
                committed = self.append(session)
                self.assertEqual(committed.sequence, rolled_back.sequence)
        with self.session() as reader:
            self.assertIsNone(reader.events.get_event(rolled_back.id))
            self.assertEqual(reader.events.get_event_at_sequence(committed.sequence), committed)

    def test_invalid_relation_occupies_its_diagnostic_page_slot(self):
        kind, anchor = "test.invalid." + str(uuid4()), str(uuid4())
        with self.session(owner=True) as session, session.transactions.transaction():
            event = self.append(session)
            invalid = session.relations.create_relation(
                relation_id=str(uuid4()),
                relation_type=kind,
                source_event_id=event.id,
                participants=(
                    RelationParticipant("anchor", "event", anchor, 1),
                    RelationParticipant("peer", "event", str(uuid4()), 2),
                ),
            )
            with session.connection.cursor() as cursor:
                cursor.execute(
                    "DELETE FROM relation_participants WHERE relation_id=:id AND position=2",
                    id=invalid.id,
                )
        with self.session() as reader, reader.transactions.read_snapshot():
            results = reader.relations.read_results_for_target(
                target_type="event", target_id=anchor, limit=1
            )
            self.assertEqual(len(results), 1)
            self.assertEqual(results[0].relation_id, invalid.id)
            self.assertIsNone(results[0].relation)
            self.assertEqual(results[0].error, "relation registry contains invalid data.")

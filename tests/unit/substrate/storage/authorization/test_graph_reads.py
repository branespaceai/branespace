"""Complete native ceremony graph batches preserve malformed and repair evidence."""

import importlib
import importlib.util
import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch


class RelationSelectorBatchTests(unittest.TestCase):
    def test_batch_partition_does_not_compile_a_statement_for_each_selector(self):
        from branespace.data_layer.common.agent_custody.graph_sets import read
        from branespace.kernel.domain.substrate.branes import RelationParticipant
        from branespace.kernel.ports.substrate.relations import RelationMatch, RelationTargetWindow

        selectors = (
            RelationMatch(
                "fixture.match",
                (
                    RelationParticipant("source", "brane", "one", 1),
                    RelationParticipant("target", "brane", "two", 2),
                ),
            ),
            RelationTargetWindow("brane", "one", ("fixture.match", "fixture.other"), 2),
        ) * 100
        for dialect in ("sqlite", "postgresql", "mysql", "oracle", "sqlserver"):
            with self.subTest(dialect=dialect):
                with patch.object(
                    read, "_query", side_effect=AssertionError("per-selector SQL compilation")
                ):
                    batches = tuple(read._batches(selectors, dialect))
                self.assertEqual(
                    tuple(item for batch, _, _ in batches for item in batch), selectors
                )
                for batch, oversized, compact in batches:
                    self.assertFalse(oversized)
                    sql, _ = read._query(batch, dialect, compact=compact)
                    self.assertLessEqual(read._binding_count(sql, dialect), 900)

    def test_wide_window_batches_bound_actual_bindings_and_keep_oversized_order(self):
        from branespace.data_layer.common.agent_custody.graph_sets import read
        from branespace.kernel.ports.substrate.relations import RelationTargetWindow

        selectors = tuple(
            RelationTargetWindow(
                "brane", str(index), tuple(f"fixture.type{kind}" for kind in range(width)), 2
            )
            for index, width in enumerate((1, 120, 120, 120, 1001, 1, 299, 2))
        )
        for dialect in ("sqlite", "postgresql", "mysql", "oracle", "sqlserver"):
            with self.subTest(dialect=dialect):
                batches = tuple(read._batches(selectors, dialect))
                self.assertEqual(
                    tuple(item for batch, _, _ in batches for item in batch), selectors
                )
                self.assertEqual(len(batches), 1)
                self.assertFalse(batches[0][1])
                for batch, oversized, compact in batches:
                    if not oversized:
                        sql, _ = read._query(batch, dialect, compact=compact)
                        self.assertLessEqual(read._binding_count(sql, dialect), 900)


class EmptyGraphBatchParityTests(unittest.TestCase):
    """SQLite and the shared four-native-engine batch avoid known-empty reads."""

    def setUp(self):
        self.database = sqlite3.connect(":memory:")
        self.database.row_factory = sqlite3.Row
        self.addCleanup(self.database.close)
        self.database.executescript(
            "CREATE TABLE branes (id,brane_type,source_event_id,created_at);"
            "CREATE TABLE relations (id,relation_type,source_event_id,created_at,weight,schema_version);"
            "CREATE TABLE relation_participants (relation_id,position,role,target_type,target_id);"
            "CREATE TABLE relation_adjacency (anchor_target_type,anchor_target_id,relation_type,"
            "source_event_sequence,relation_id,peer_role,peer_target_type,peer_target_id,"
            "relation_created_at,source_event_id);"
        )

    def batch(self, native, *, expected=()):
        from branespace.data_layer.common.authorization_journal.ceremony.projection import (
            ceremony_graph_reads,
        )
        from branespace.data_layer.sqlite.governance.authorizations import ceremony_graph
        from branespace.data_layer.sqlite.substrate.relations.store import relation_from_rows

        graph = SimpleNamespace(_db=self.database, _branes=None, _relations=None)
        if not native:
            return ceremony_graph._batch(graph, ("owner",), ("owner",), expected)

        def rows(sql, parameters, limit):
            return tuple(
                dict(row)
                for row in self.database.execute(
                    sql + " LIMIT :fixture_limit", parameters | {"fixture_limit": limit}
                )
            )

        return ceremony_graph_reads._GraphReadBatch(
            graph,
            ("owner",),
            ("owner",),
            expected,
            rows,
            relation_from_rows,
            lambda name: ":" + name,
        )

    def test_complete_touching_inventory_crosses_selector_and_row_pages(self):
        from branespace.data_layer.common.authorization_journal.ceremony.projection import (
            ceremony_graph_reads,
        )

        for index in range(7):
            identity = f"foreign{index}"
            self.database.execute(
                "INSERT INTO relations VALUES (?, 'example.foreign', 'event', 'date', 1, 1)",
                (identity,),
            )
            self.database.executemany(
                "INSERT INTO relation_participants VALUES (?,?,?,?,?)",
                (
                    (identity, 1, "subject", "brane", "owner"),
                    (identity, 2, "other", "brane", "neighbor"),
                ),
            )
        for native in (False, True):
            with (
                self.subTest(native=native),
                patch.object(ceremony_graph_reads, "_MAX_GRAPH_ROWS", 2),
                patch.object(ceremony_graph_reads, "_BIND_BATCH", 2),
            ):
                batch = self.batch(native)
                self.assertTrue(batch.load())
                self.assertEqual(
                    tuple(row.id for row in batch.list_relations_for_brane("owner")),
                    tuple(f"foreign{index}" for index in range(7)),
                )
                self.database.execute("UPDATE relations SET weight='invalid' WHERE id='foreign6'")
                batch = self.batch(native)
                self.assertTrue(batch.load())
                with self.assertRaises(ValueError):
                    batch.list_relations_for_brane("owner")
                self.database.execute("UPDATE relations SET weight=1 WHERE id='foreign6'")

    def test_missing_relations_do_not_query_participants_or_hide_expected_absence(self):
        for native in (False, True):
            with self.subTest(native=native):
                statements = []
                self.database.set_trace_callback(statements.append)
                batch = self.batch(native, expected=("missing",))
                self.assertTrue(batch.load())
                self.assertIsNone(batch.get_relation("missing"))
                self.assertEqual(batch.list_relations_for_brane("owner"), ())
                self.assertFalse(
                    any("FROM relation_participants WHERE" in sql for sql in statements)
                )

    def test_bounded_rowset_matches_full_paging_with_orphan_adjacency_and_duplicates(self):
        from branespace.data_layer.common.authorization_journal.ceremony.projection import (
            ceremony_graph_reads,
        )

        self.database.execute("INSERT INTO branes VALUES ('owner','fixture','event','date')")
        self.database.execute(
            "INSERT INTO relations VALUES ('foreign','fixture','event','date',1,1)"
        )
        self.database.executemany(
            "INSERT INTO relation_participants VALUES (?,?,?,?,?)",
            (
                ("foreign", 1, "source", "brane", "owner"),
                ("foreign", 2, "target", "brane", "neighbor"),
            ),
        )
        # Two physical malformed adjacency rows must survive, including when
        # their expected relation is absent. Neither is a UNION payload.
        self.database.executemany(
            "INSERT INTO relation_adjacency(relation_id) VALUES (?)", (("missing",), ("missing",))
        )
        fast = self.batch(False, expected=("missing",))
        statements = []
        self.database.set_trace_callback(statements.append)
        fast.load()
        self.database.set_trace_callback(None)
        self.assertEqual(len(statements), 1)
        with patch.object(ceremony_graph_reads, "_SET_ROWS", 0):
            paged = self.batch(False, expected=("missing",))
            paged.load()
        for name in ("branes", "relation_rows", "participants", "touching", "adjacency"):
            self.assertEqual(getattr(fast, name), getattr(paged, name), name)
        self.assertEqual(len(fast.adjacency["missing"]), 2)

    def test_bounded_rowset_scans_only_its_derived_keys(self):
        self.database.executescript(
            "CREATE UNIQUE INDEX graph_brane_key ON branes(id);"
            "CREATE UNIQUE INDEX graph_relation_key ON relations(id);"
            "CREATE INDEX graph_target ON relation_participants(target_type,target_id,relation_id);"
            "CREATE INDEX graph_participant ON relation_participants(relation_id,position);"
            "CREATE INDEX graph_adjacency ON relation_adjacency(relation_id);"
        )
        statements = []
        self.database.set_trace_callback(statements.append)
        self.batch(False, expected=("missing",)).load()
        self.database.set_trace_callback(None)
        self.assertEqual(len(statements), 1)
        details = tuple(
            row[3] for row in self.database.execute("EXPLAIN QUERY PLAN " + statements[0])
        )
        scans = tuple(detail for detail in details if detail.startswith("SCAN "))
        self.assertTrue(scans)
        self.assertTrue(all(detail in ("SCAN k", "SCAN matched") for detail in scans), details)

    def test_unexpected_touching_relation_still_loads_participants_and_rejects_corruption(self):
        self.database.execute(
            "INSERT INTO relations VALUES ('foreign','example.foreign','event','date',1,1)"
        )
        self.database.execute(
            "INSERT INTO relation_participants VALUES ('foreign',1,'subject','brane','owner')"
        )
        self.database.execute(
            "INSERT INTO relation_participants VALUES ('foreign',2,'other','brane','neighbor')"
        )
        for native in (False, True):
            with self.subTest(native=native):
                statements = []
                self.database.set_trace_callback(statements.append)
                self.database.execute("UPDATE relations SET weight=1")
                batch = self.batch(native)
                self.assertTrue(batch.load())
                self.assertEqual(batch.list_relations_for_brane("owner")[0].id, "foreign")
                self.assertTrue(any("JOIN relation_participants p" in sql for sql in statements))
                self.database.execute("UPDATE relations SET weight='invalid'")
                corrupted = self.batch(native)
                self.assertTrue(corrupted.load())
                with self.assertRaises(ValueError):
                    corrupted.list_relations_for_brane("owner")


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires optional graph fixture driver")
class NativeGraphBatchParityTests(unittest.TestCase):
    def test_each_native_statement_adapter_batches_and_rejects_corrupt_graphs(self):
        # The disposable relational fixture validates batching/decoding, not
        # native server syntax. Native suites exercise the same workflow above it.
        for engine, name in (
            ("postgresql", "PostgreSQL"),
            ("mysql", "MySQL"),
            ("sqlserver", "SQLServer"),
        ):
            with self.subTest(adapter=engine):
                self.check_adapter(engine, name)

    def check_adapter(self, engine, name):
        import re
        from contextlib import ExitStack

        from tests.unit.substrate.storage.authorization import test_graph_reads as fixture_module

        with ExitStack() as patches:
            driver = {"postgresql": "psycopg", "mysql": "pymysql", "sqlserver": "pyodbc"}[engine]
            if importlib.util.find_spec(driver) is None:
                self.skipTest(f"requires optional {driver} driver")
            fixture = fixture_module.OracleAuthorizationReplayGraphTests()
            fixture.setUp()
            patches.callback(fixture.doCleanups)
            fixture.database.execute("CREATE UNIQUE INDEX fixture_relation_id ON relations(id)")
            fixture.database.execute(
                "CREATE INDEX fixture_participant_target ON relation_participants"
                "(target_type,target_id,relation_id)"
            )
            module = importlib.import_module(
                f"branespace.data_layer.{engine}.tools.authorization_graph"
            )
            statements = []

            def rows(database, sql, parameters=None):
                statements.append(sql)
                if sql.startswith("SELECT id, sequence FROM events"):
                    sql = (
                        "SELECT id, sequence FROM events WHERE event_type=:1 AND source=:2 "
                        "AND json_extract(payload_json,'$.connection_id')=:3 ORDER BY sequence LIMIT 2"
                    )
                sql = re.sub(r"%\((\w+)\)s", r":\1", sql)
                if "SELECT TOP (:batch_limit) " in sql:
                    sql = (
                        sql.replace("SELECT TOP (:batch_limit) ", "SELECT ", 1)
                        + " LIMIT :batch_limit"
                    )
                if isinstance(parameters, tuple):
                    parameters = {str(index + 1): value for index, value in enumerate(parameters)}
                if sql.startswith("SELECT r.* FROM (SELECT id FROM relations WHERE"):
                    plan = fixture.database.execute(
                        "EXPLAIN QUERY PLAN " + sql, parameters or {}
                    ).fetchall()
                    self.assertFalse(any(item[3] == "SCAN r" for item in plan))
                    self.assertTrue(any("SEARCH r USING INDEX" in item[3] for item in plan))
                return tuple(dict(row) for row in fixture.database.execute(sql, parameters or {}))

            database = fixture.database
            if engine == "postgresql":

                class Connection:
                    def execute(self, sql, parameters=None):
                        found = rows(self, sql, parameters)
                        return SimpleNamespace(fetchall=lambda: found)

                database = Connection()
            else:
                patches.enter_context(patch.object(module, "native_rows", rows))
            graph_type = getattr(module, name + "AuthorizationCeremonyGraph")

            def replay():
                graph = graph_type(database, fixture.scope).for_replay()
                module.prefetch_graph(graph, **fixture.keys, repair=False)
                for record, event in fixture.operations:
                    graph.operation(record, event, fixture.authorization_event)

            replay()
            self.assertEqual(
                len(statements), 2
            )  # One graph rowset plus canonical connection event.
            fixture.database.execute(
                "UPDATE relation_participants SET target_id=? WHERE relation_id=? AND position=1",
                (fixture.uid(99), fixture.first_relation),
            )
            with self.assertRaises(module.AuthorizationCeremonyUnavailable):
                replay()


class OracleAuthorizationReplayGraphTests(unittest.TestCase):
    def setUp(self):
        import json
        import sqlite3
        from types import SimpleNamespace
        from uuid import UUID, uuid5

        from branespace.data_layer.oracle.database import statements
        from branespace.data_layer.oracle.substrate import branes, relations
        from branespace.data_layer.oracle.tools import authorization_graph as graph
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.operations import (
            OAUTH_AUTHORIZATION_RECORD_SCHEMA_ID,
            OAUTH_AUTHORIZATION_RELATION,
            OAUTH_OPERATION_RECORD_SCHEMA_ID,
            OAUTH_OPERATION_RELATION,
        )

        self.graph = graph
        self.database = sqlite3.connect(":memory:")
        self.database.row_factory = sqlite3.Row
        self.addCleanup(self.database.close)
        self.database.executescript(
            "CREATE TABLE branes (id,brane_type,source_event_id,created_at);"
            "CREATE TABLE relations (id,relation_type,source_event_id,created_at,weight,schema_version);"
            "CREATE TABLE relation_participants (relation_id,position,role,target_type,target_id);"
            "CREATE TABLE events (id,sequence,event_type,source,payload_json);"
        )
        self.uid = lambda value: str(UUID(int=value))
        self.authorization, self.connection = self.uid(1), self.uid(2)
        self.authorization_event = SimpleNamespace(id=self.uid(3), sequence=2)
        self.operations = []
        self.scope = SimpleNamespace(require_readable=self.require_readable)
        self.queries = []
        self.database.execute(
            "INSERT INTO events VALUES (?,?,?,?,?)",
            (
                self.uid(4),
                1,
                graph.CONNECTION_CREATED_EVENT_TYPE,
                graph.CONNECTION_EVENT_SOURCE,
                json.dumps({"connection_id": self.connection}),
            ),
        )
        self.add_brane(
            self.authorization, OAUTH_AUTHORIZATION_RECORD_SCHEMA_ID, self.authorization_event
        )
        self.add_relation(
            self.authorization,
            OAUTH_AUTHORIZATION_RELATION,
            self.authorization_event,
            (("authorization", "brane", self.authorization), ("connection", "event", self.uid(4))),
        )
        for number in range(8):
            identity = self.uid(10 + number)
            event = SimpleNamespace(id=self.uid(30 + number), sequence=3 + number)
            record = SimpleNamespace(
                payload={
                    "authorization_id": self.authorization,
                    "operation_id": identity,
                    "connection_id": self.connection,
                }
            )
            self.operations.append((record, event))
            self.add_brane(identity, OAUTH_OPERATION_RECORD_SCHEMA_ID, event)
            self.add_relation(
                identity,
                OAUTH_OPERATION_RELATION,
                event,
                (("operation", "brane", identity), ("authorization", "brane", self.authorization)),
            )
        self.keys = dict(
            branes=(self.authorization, *(r.payload["operation_id"] for r, _ in self.operations)),
            relations=(
                (self.authorization, OAUTH_AUTHORIZATION_RELATION),
                *(
                    (r.payload["operation_id"], OAUTH_OPERATION_RELATION)
                    for r, _ in self.operations
                ),
            ),
        )
        self.first_relation = str(
            uuid5(UUID(self.operations[0][0].payload["operation_id"]), OAUTH_OPERATION_RELATION)
        )
        self.database.commit()
        self.database.execute("BEGIN")
        for module, name, function in (
            (graph, "native_rows", self.rows),
            (branes, "row", self.row),
            (relations, "rows", self.rows),
            (statements, "rows", self.rows),
        ):
            self.enterContext(patch.object(module, name, function))

    def require_readable(self, database):
        self.assertIs(database, self.database)
        if not self.database.in_transaction:
            raise RuntimeError("read snapshot closed")

    def rows(self, database, statement, parameters=None):
        import re

        self.assertIs(database, self.database)
        self.queries.append(statement)
        statement = statement.replace(
            "(JSON_VALUE(payload_json, '$.connection_id.stringOnly()' RETURNING VARCHAR2(4000)))",
            "json_extract(payload_json, '$.connection_id')",
        )
        statement = re.sub(r" FETCH FIRST (:\w+|\d+) ROWS ONLY", r" LIMIT \1", statement)
        if isinstance(parameters, tuple):
            parameters = {str(index + 1): value for index, value in enumerate(parameters)}
        return tuple(dict(row) for row in database.execute(statement, parameters or {}))

    def row(self, database, statement, parameters=None):
        rows = self.rows(database, statement, parameters)
        return rows[0] if rows else None

    def add_brane(self, identity, schema, event):
        self.database.execute(
            "INSERT INTO branes VALUES (?,?,?,?)",
            (identity, schema, event.id, "2026-10-27T00:00:00Z"),
        )

    def add_relation(self, identity, schema, event, participants):
        from uuid import UUID, uuid5

        relation_id = str(uuid5(UUID(identity), schema))
        self.database.execute(
            "INSERT INTO relations VALUES (?,?,?,?,?,?)",
            (relation_id, schema, event.id, "2026-10-27T00:00:00Z", 1.0, 1),
        )
        self.database.executemany(
            "INSERT INTO relation_participants VALUES (?,?,?,?,?)",
            [(relation_id, i + 1, *p) for i, p in enumerate(participants)],
        )
        return relation_id

    def replay(self, *, batched):
        graph = self.graph.OracleAuthorizationCeremonyGraph(self.database, self.scope)
        if batched:
            graph = graph.for_replay()
            self.graph.prefetch_graph(graph, **self.keys, repair=False)
        for record, event in self.operations:
            graph.operation(record, event, self.authorization_event)
        return graph

    def test_eight_operation_graph_uses_two_queries_without_changing_validation(self):
        self.replay(batched=False)
        ordinary = len(self.queries)
        self.queries.clear()
        self.replay(batched=True)
        self.assertEqual(len(self.queries), 2)
        self.assertGreater(ordinary, 50)

    def test_expected_relation_with_detached_participants_is_still_checked(self):
        self.database.execute(
            "UPDATE relation_participants SET target_id=CASE position WHEN 1 THEN ? ELSE ? END "
            "WHERE relation_id=?",
            (self.uid(99), self.uid(98), self.first_relation),
        )
        with self.assertRaises(self.graph.AuthorizationCeremonyUnavailable):
            self.replay(batched=True)

    def test_malformed_foreign_touching_relation_is_not_filtered_away(self):
        identity = self.operations[0][0].payload["operation_id"]
        foreign = self.add_relation(
            self.uid(80),
            "example.foreign",
            self.authorization_event,
            (("subject", "brane", identity),),
        )
        self.database.execute("UPDATE relations SET weight=? WHERE id=?", ("invalid", foreign))
        with self.assertRaises(ValueError):
            self.replay(batched=True)

    def test_each_new_replay_rechecks_corrupt_branes_and_connection_ancestry(self):
        self.replay(batched=True)
        self.database.execute(
            "UPDATE branes SET source_event_id=? WHERE id=?",
            (self.uid(99), self.operations[0][0].payload["operation_id"]),
        )
        with self.assertRaises(self.graph.AuthorizationCeremonyUnavailable):
            self.replay(batched=True)
        self.database.execute(
            "UPDATE branes SET source_event_id=? WHERE id=?",
            (self.operations[0][1].id, self.operations[0][0].payload["operation_id"]),
        )
        self.database.execute("INSERT INTO events SELECT * FROM events")
        with self.assertRaises(self.graph.AuthorizationCeremonyUnavailable):
            self.replay(batched=True)

    def test_custom_graphs_and_stores_keep_the_ordinary_path(self):
        graph = self.graph.OracleAuthorizationCeremonyGraph(self.database, self.scope)
        graph._brane = Mock()
        self.assertIs(graph.for_replay(), graph)
        graph = self.graph.OracleAuthorizationCeremonyGraph(self.database, self.scope)
        graph._branes = Mock()
        self.assertIs(graph.for_replay(), graph)
        graph = self.graph.OracleAuthorizationCeremonyGraph(self.database, self.scope)
        graph._relations.get_relation = Mock()
        self.assertIs(graph.for_replay(), graph)

    def test_healthy_repair_reads_share_the_complete_batch(self):
        from branespace.data_layer.common.authorization_journal.ceremony.projection.ceremony_graph_reads import (
            _GraphReadBatch,
        )

        graph = self.graph.OracleAuthorizationCeremonyGraph(self.database, self.scope).for_replay()
        self.graph.prefetch_graph(graph, **self.keys, repair=True)
        self.assertEqual(len(self.queries), 1)
        self.assertIsInstance(graph._branes, _GraphReadBatch)
        for record, event in self.operations:
            graph.operation(record, event, self.authorization_event, repair=True)

    def test_large_inventories_cross_pages_and_closed_snapshots_reject(self):
        from branespace.data_layer.common.authorization_journal.ceremony.projection import (
            ceremony_graph_reads,
        )

        with patch.object(ceremony_graph_reads, "_MAX_GRAPH_ROWS", 1):
            graph = self.replay(batched=True)
            self.assertIsInstance(graph._branes, ceremony_graph_reads._GraphReadBatch)
        self.queries.clear()
        with patch.object(ceremony_graph_reads, "_BIND_BATCH", 2):
            graph = self.replay(batched=True)
            self.assertIsInstance(graph._branes, ceremony_graph_reads._GraphReadBatch)
        self.database.rollback()
        with self.assertRaisesRegex(RuntimeError, "read snapshot closed"):
            self.replay(batched=True)


class ContextSourceSetTests(unittest.TestCase):
    def test_source_graph_set_is_one_statement_and_preserves_competing_parents(self):
        self._source_set(2)

    def test_400_sources_keep_one_graph_acquisition(self):
        self._source_set(400)

    def _source_set(self, count):
        import json
        import sqlite3
        from types import SimpleNamespace

        from branespace.data_layer.common.agent_custody.context_currentness.sources import (
            read_source_graphs,
        )
        from branespace.data_layer.common.transactions.observations import (
            graph_reader_implementations,
        )
        from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
        from branespace.data_layer.sqlite.substrate.events.store import (
            SQLiteEventStore,
            event_from_row,
        )
        from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
        from branespace.kernel.domain.model_context.compaction import ContextSourceSpan

        connection = sqlite3.connect(":memory:")
        self.addCleanup(connection.close)
        connection.row_factory = sqlite3.Row
        connection.executescript("""
            CREATE TABLE branes(id TEXT PRIMARY KEY,brane_type TEXT,source_event_id TEXT,created_at TEXT);
            CREATE TABLE events(sequence INTEGER PRIMARY KEY,id TEXT,event_type TEXT,
                actor_id TEXT,source TEXT,payload_json TEXT,created_at TEXT);
            CREATE TABLE relations(id TEXT PRIMARY KEY,relation_type TEXT,source_event_id TEXT,
                created_at TEXT,weight REAL,schema_version INTEGER);
            CREATE TABLE relation_participants(relation_id TEXT,position INTEGER,
                role TEXT,target_type TEXT,target_id TEXT);
            CREATE INDEX target ON relation_participants(target_type,target_id);
            CREATE INDEX member ON relation_participants(relation_id);
        """)
        session = SimpleNamespace(
            _connection=connection,
            require_coherent_read=lambda: None,
            branes=SQLiteBraneStore(connection),
            events=SQLiteEventStore(connection),
            relations=SQLiteRelationStore(connection),
        )
        adapter = SimpleNamespace(
            dialect="sqlite",
            ownership=SimpleNamespace(_event=event_from_row),
            source_readers=graph_reader_implementations(
                SQLiteBraneStore, SQLiteEventStore, SQLiteRelationStore
            ),
        )
        now = "2026-11-14T00:00:00+00:00"
        messages = ("first", "second") + tuple(f"message-{i}" for i in range(2, count))
        for sequence, message in enumerate(messages, 1):
            connection.execute(
                "INSERT INTO events VALUES(?,?,?,?,?,?,?)",
                (
                    sequence,
                    message,
                    "kernel.brane.created",
                    "actor",
                    "kernel.branes",
                    json.dumps({"brane_id": message, "brane_type": "core.message"}),
                    now,
                ),
            )
            connection.execute(
                "INSERT INTO branes VALUES(?,?,?,?)", (message, "core.message", message, now)
            )
            for kind, target_type, parent in (
                ("parent", "brane", "conversation"),
                ("content", "object", "a" * 64),
            ):
                identity = message + kind
                relation_type = (
                    "core.conversation.has_message"
                    if kind == "parent"
                    else "core.message.has_content_object"
                )
                members = (
                    (("conversation", "brane", parent), ("message", "brane", message))
                    if kind == "parent"
                    else (("message", "brane", message), ("content", target_type, parent))
                )
                connection.execute(
                    "INSERT INTO relations VALUES(?,?,?,?,?,?)",
                    (identity, relation_type, message, now, 1.0, 1),
                )
                connection.executemany(
                    "INSERT INTO relation_participants VALUES(?,?,?,?,?)",
                    [(identity, i, *member) for i, member in enumerate(members, 1)],
                )
        sources = tuple(ContextSourceSpan(message, "a" * 64, 0, 1) for message in messages)
        statements = []
        connection.set_trace_callback(statements.append)
        facts = read_source_graphs(
            session, sources, conversation_id="conversation", adapter=adapter
        )
        self.assertEqual(len(statements), 1)
        self.assertEqual([fact.message.id for fact in facts], list(messages))
        self.assertEqual([len(fact.parents) for fact in facts], [1] * count)
        connection.execute(
            "INSERT INTO relations SELECT 'competing',relation_type,source_event_id,created_at,weight,schema_version "
            "FROM relations WHERE id='firstparent'"
        )
        connection.execute(
            "INSERT INTO relation_participants SELECT 'competing',position,role,target_type,"
            "CASE WHEN role='conversation' THEN 'other' ELSE target_id END "
            "FROM relation_participants WHERE relation_id='firstparent'"
        )
        facts = read_source_graphs(
            session, sources, conversation_id="conversation", adapter=adapter
        )
        self.assertEqual(len(facts[0].parents), 2)
        session.branes.get_branes = lambda _ids: ()
        self.assertIs(
            read_source_graphs(session, sources, conversation_id="conversation", adapter=adapter),
            NotImplemented,
        )

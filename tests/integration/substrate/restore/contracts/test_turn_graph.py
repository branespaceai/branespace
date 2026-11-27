"""One native turn-graph read preserves canonical duplicates and full participants."""

import json
from dataclasses import replace
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.agents.runs.function_tools.inspection.turn_facts import (
    require_function_tool_turn,
)
from branespace.data_layer.common.agent_custody.turns.graph import (
    decode_turn_graph,
    read_turn_graph,
)
from branespace.data_layer.sqlite.transactions.native import native_sqlite_connection
from branespace.kernel.domain.agents.sessions.personal_turns import TURN_EVENT_TYPES
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnSelection
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.agents.personal_turns import FunctionToolTurnRows
from branespace.kernel.ports.substrate.relations import RelationMatch, RelationTargetWindow
from tests.contract.tools.agent.test_worker_session_v2 import function_session_binding
from tests.integration.agents.runs.sequential.storage.turn_binding_fixture import create_turn
from tests.integration.extensions.authorization.costs.portable_driver_calls import (
    PortableDriverCalls,
)
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture


class _UndoFixture(Exception):
    pass


class TurnGraphContract:
    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(TemporaryDirectory())) / "home"
        self.storage = self.provider()

    def arrange_graph(self):
        binding = function_session_binding()
        selection = AgentSessionTurnSelection(
            "preset_" + "a" * 32,
            "rev_" + "b" * 32,
            "Turn graph proof",
            **{
                key: binding[key]
                for key in (
                    "agent_provider_id",
                    "agent_provider_plugin_id",
                    "model_provider_id",
                    "model_provider_plugin_id",
                    "model_id",
                )
            },
        )
        fixture = SimpleNamespace(provider=self.storage, home=self.home)
        turn = create_turn(fixture, selection, binding["execution_profile"], ("bounded turn",))
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        self.storage = replace(self.storage, expected_history=history)
        return turn

    def test_relation_and_event_sets_preserve_alignment_order_and_contradictions(self):
        turn = self.arrange_graph()
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            graph = session.function_tool_turns.by_id(turn.turn_id)
            relation = graph.relations[0]
            match = RelationMatch(relation.relation_type, relation.participants)
            missing = RelationMatch("fixture.missing", relation.participants)
            window = RelationTargetWindow(
                "brane", turn.turn_id, tuple(item.relation_type for item in graph.relations), 2
            )
            selectors = (match, missing, match, window) * 5
            expected_window = session.relations.list_relations_for_target_by_types(
                target_type=window.target_type,
                target_id=window.target_id,
                relation_types=window.relation_types,
                limit=window.limit,
            )
            with meter.enabled(), meter.measure("relation_set"):
                found = session.relations.read_matches(selectors)
            self.assertEqual(found, ((relation,), (), (relation,), expected_window) * 5)
            ids = (relation.source_event_id, "fixture.missing", relation.source_event_id) * 90
            expected = session.events.get_event(relation.source_event_id)
            with meter.enabled(), meter.measure("event_set"):
                events = session.events.get_events(ids)
            self.assertEqual(events, (expected, None, expected) * 90)
            self.assertEqual(session.relations.read_matches(()), ())
            self.assertEqual(session.events.get_events(()), ())
            self.assertEqual(
                session.relations.read_matches(
                    (
                        RelationTargetWindow("brane", turn.turn_id, (), 2),
                        match,
                    )
                ),
                ((), (relation,)),
            )
            self.assertEqual(
                session.relations.read_matches(
                    (
                        RelationMatch(relation.relation_type.upper(), relation.participants),
                        RelationTargetWindow(
                            "brane", "missing-" + turn.turn_id, window.relation_types, 2
                        ),
                    )
                ),
                ((), ()),
            )
            with self.assertRaises(ValueError):
                RelationMatch(relation.relation_type + " ", relation.participants)
            with self.assertRaises(ValueError):
                session.events.get_events((relation.source_event_id + " ",))
        report = meter.report()
        self.assertTrue(report["valid"])
        for label in ("relation_set", "event_set"):
            calls = [
                call
                for call in meter.calls
                if call["window"] == label
                and call["method"] == "execute"
                and not call["driver_internal"]
                and call["fixture"] is None
            ]
            payload = [
                call
                for call in calls
                if any(
                    site.replace("\\", "/").startswith(
                        "branespace/data_layer/common/agent_custody/graph_sets/read.py:"
                    )
                    and site.endswith(":_rows")
                    for site in call["sites"]
                )
            ]
            self.assertGreaterEqual(len(payload), 1)
            self.assertLessEqual(len(payload), 2 if label == "relation_set" else 1)
            controls = [call for call in calls if call not in payload]
            for call in controls:
                witness = {"oracle": "_native_witness", "sqlserver": "_native_read_state"}
                self.assertIn(call["engine"], witness)
                self.assertTrue(
                    any(
                        site.replace("\\", "/").startswith(
                            f"branespace/data_layer/{call['engine']}/transactions/unit_of_work.py:"
                        )
                        and site.endswith(":" + witness[call["engine"]])
                        for site in call["sites"]
                    )
                )
            # Generic native snapshot custody remains part of the actual total;
            # Relations use two selector batches; event IDs are deduplicated
            # into one data query before their original alignment is restored.
            self.assertLessEqual(len(controls), 1)
            self.assertEqual(
                report["windows"][label]["product"]["execute"], len(payload) + len(controls)
            )

    def test_relation_set_keeps_full_participants_and_later_writer_changes(self):
        turn = self.arrange_graph()
        with self.storage.session() as session, session.transaction():
            graph = session.function_tool_turns.by_id(turn.turn_id)
            relation = graph.relations[0]
            match = RelationMatch(relation.relation_type, relation.participants)
            target = RelationTargetWindow("brane", turn.turn_id, (relation.relation_type,), 2)
            self.assertEqual(session.relations.read_matches((match,)), ((relation,),))
            competing = session.relations.create_relation(
                relation_id=str(uuid4()),
                relation_type=relation.relation_type,
                participants=relation.participants,
                source_event_id=relation.source_event_id,
            )
            expected = session.relations.list_relations_for_target_by_types(
                target_type="brane",
                target_id=turn.turn_id,
                relation_types=(relation.relation_type,),
                limit=2,
            )
            self.assertEqual(session.relations.read_matches((target,)), (expected,))
            self.assertEqual({item.id for item in expected}, {relation.id, competing.id})
            extra = session.branes.create_brane(
                brane_id=str(uuid4()),
                brane_type="fixture.extra",
                source_event_id=graph.brane_event.id,
            )
            self.insert_participant(session, relation.id, extra.id, len(relation.participants) + 1)
            observed = session.relations.read_matches((match, target))
            self.assertEqual(observed[0], (competing,))
            self.assertEqual(
                observed[1],
                session.relations.list_relations_for_target_by_types(
                    target_type="brane",
                    target_id=turn.turn_id,
                    relation_types=(relation.relation_type,),
                    limit=2,
                ),
            )

    def test_wide_relation_match_uses_exact_candidates_without_an_arity_cap(self):
        turn = self.arrange_graph()
        participants = tuple(
            RelationParticipant(
                "item", RelationTargetType.PLUGIN, f"fixture-wide-{index}", index + 1
            )
            for index in range(230)
        )
        with self.storage.session() as session, session.transaction():
            graph = session.function_tool_turns.by_id(turn.turn_id)
            wrong = (replace(participants[0], target_id="fixture-other"), *participants[1:])
            session.relations.create_relation(
                relation_id=str(uuid4()),
                relation_type="fixture.wide",
                participants=wrong,
                source_event_id=graph.brane_event.id,
            )
            exact = session.relations.create_relation(
                relation_id=str(uuid4()),
                relation_type="fixture.wide",
                participants=participants,
                source_event_id=graph.brane_event.id,
            )
            match = RelationMatch("fixture.wide", participants)
            self.assertEqual(session.relations.read_matches((match, match)), ((exact,), (exact,)))
            ordinary = graph.relations[0]
            point = RelationMatch(ordinary.relation_type, ordinary.participants)
            self.assertEqual(
                session.relations.read_matches((point, match, point)),
                ((ordinary,), (exact,), (ordinary,)),
            )
            self.assertEqual(
                session.relations.read_matches(
                    (
                        RelationTargetWindow(
                            "plugin",
                            participants[-1].target_id,
                            (*("fixture.other" for _ in range(1000)), "fixture.wide"),
                            2,
                        ),
                    )
                )[0],
                session.relations.list_relations_for_target_by_types(
                    target_type="plugin",
                    target_id=participants[-1].target_id,
                    relation_types=("fixture.wide",),
                    limit=2,
                ),
            )

    def test_one_statement_graph_preserves_native_canonical_rows_and_participants(self):
        turn = self.arrange_graph()
        with self.storage.session() as session, session.transaction():
            original = session.function_tool_turns.by_id(turn.turn_id)
            unrelated = session.relations.create_relation(
                relation_id=str(uuid4()),
                relation_type=original.relations[0].relation_type,
                participants=tuple(
                    RelationParticipant(
                        "item", RelationTargetType.PLUGIN, f"unrelated-{position}", position
                    )
                    for position in (1, 2)
                ),
                source_event_id=original.brane_event.id,
            )
            table = (
                "[__core__].[relation_participants]"
                if self.dialect == "sqlserver"
                else "relation_participants"
            )
            bind = ":identity" if self.dialect in ("sqlite", "oracle") else "%(identity)s"
            sql = f"UPDATE {table} SET position=3 WHERE relation_id={bind} AND position=2"
            if self.dialect == "sqlserver":
                # Its projection guard forbids changing this composite key.
                # Removing the first row leaves the same malformed ordinal gap
                # without bypassing that guard or changing schema permissions.
                sql = f"DELETE FROM {table} WHERE relation_id={bind} AND position=1"
            if self.dialect in ("sqlite", "postgresql"):
                session._connection.execute(sql, {"identity": unrelated.id}).close()
            else:
                native = import_module(f"branespace.data_layer.{self.dialect}.database.statements")
                native.execute(session._connection, sql, {"identity": unrelated.id})
            with self.assertRaises(ValueError):
                session.relations.get_relation(unrelated.id)
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            with meter.enabled(), meter.measure("turn_graph"):
                graph = decode_turn_graph(
                    read_turn_graph(
                        session._connection, dialect=self.dialect, turn_id=turn.turn_id
                    ),
                    dialect=self.dialect,
                )
            brane = session.branes.get_brane(turn.turn_id)
            self.assertEqual(graph.brane, brane)
            self.assertEqual(graph.brane_event, session.events.get_event(brane.source_event_id))
            lifecycle = tuple(
                event
                for event in session.events.list_events_by_type(event_types=TURN_EVENT_TYPES)
                if event.payload["turn_id"] == turn.turn_id
            )
            self.assertEqual(graph.lifecycle, lifecycle)
            relations = session.relations.list_relations_for_target_by_types(
                target_type="brane",
                target_id=turn.turn_id,
                relation_types=tuple(relation.relation_type for relation in graph.relations),
                limit=5,
            )
            self.assertEqual(graph.relations, relations)
            self.assertEqual(
                graph.relation_events,
                tuple(session.events.get_event(relation.source_event_id) for relation in relations),
            )
            facts = FunctionToolTurnRows(
                turn,
                graph.brane,
                graph.brane_event,
                graph.lifecycle,
                graph.relations,
                graph.relation_events,
                None,
            )
            self.assertEqual(require_function_tool_turn(facts), turn)
            with meter.enabled(), meter.measure("turn_facts"):
                self.assertEqual(session.function_tool_turns.by_id(turn.turn_id), facts)
        report = meter.report()
        self.assertTrue(report["valid"])
        calls = report["windows"]["turn_graph"]["product"]
        self.assertEqual(calls["execute"], 1)
        self.assertEqual(calls.get("executemany", 0), 0)
        complete = [
            call
            for call in meter.calls
            if call["window"] == "turn_facts"
            and call["method"] == "execute"
            and not call["driver_internal"]
            and call["fixture"] is None
        ]
        payload = [
            call
            for call in complete
            if any(
                site.startswith(
                    "branespace/data_layer/common/agent_custody/currentness/parents.py:"
                )
                and site.endswith(":_read")
                for site in call["sites"]
            )
        ]
        self.assertEqual(len(payload), 1)
        if self.dialect == "sqlite":
            self.assertEqual(len(complete), 1)

    def test_duplicate_creation_and_overflow_participants_cannot_be_hidden(self):
        turn = self.arrange_graph()
        for corruption in (
            "duplicate_brane",
            "duplicate_relation",
            "missing_projection",
            "overflow_participants",
        ):
            with (
                self.subTest(corruption=corruption),
                self.assertRaises(_UndoFixture),
                self.storage.session() as session,
                session.transaction(),
            ):
                graph = session.function_tool_turns.by_id(turn.turn_id)
                if corruption == "missing_projection":
                    table = (
                        "[__core__].[conversation_agent_turns]"
                        if self.dialect == "sqlserver"
                        else "conversation_agent_turns"
                    )
                    bind = ":turn" if self.dialect in ("sqlite", "oracle") else "%(turn)s"
                    sql = f"DELETE FROM {table} WHERE turn_id={bind}"
                    if self.dialect in ("sqlite", "postgresql"):
                        session._connection.execute(sql, {"turn": turn.turn_id}).close()
                    else:
                        native = import_module(
                            f"branespace.data_layer.{self.dialect}.database.statements"
                        )
                        native.execute(session._connection, sql, {"turn": turn.turn_id})
                elif corruption != "overflow_participants":
                    event = (
                        graph.brane_event
                        if corruption == "duplicate_brane"
                        else graph.relation_events[0]
                    )
                    session.events.append(
                        event_type=event.event_type,
                        source=event.source,
                        actor_id=event.actor_id,
                        payload=event.payload,
                    )
                else:
                    relation = graph.relations[0]
                    for position in range(3, 7):
                        extra = session.branes.create_brane(
                            brane_id=str(uuid4()),
                            brane_type="fixture.extra",
                            source_event_id=graph.brane_event.id,
                        )
                        self.insert_participant(session, relation.id, extra.id, position)
                with self.assertRaises(ValueError):
                    require_function_tool_turn(session.function_tool_turns.by_id(turn.turn_id))
                raise _UndoFixture
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                require_function_tool_turn(session.function_tool_turns.by_id(turn.turn_id)), turn
            )

    def insert_participant(self, session, relation_id, target_id, position):
        values = dict(
            relation_id=relation_id,
            target_id=target_id,
            position=position,
            role="overflow" + str(position),
        )
        table = (
            "[__core__].[relation_participants]"
            if self.dialect == "sqlserver"
            else "relation_participants"
        )
        bind = (
            (lambda key: ":" + key)
            if self.dialect in ("sqlite", "oracle")
            else (lambda key: f"%({key})s")
        )
        sql = f"INSERT INTO {table} (relation_id,position,role,target_type,target_id) VALUES "
        sql += (
            f"({bind('relation_id')},{bind('position')},{bind('role')},'brane',{bind('target_id')})"
        )
        if self.dialect in ("sqlite", "postgresql"):
            session._connection.execute(sql, values).close()
        else:
            native = import_module(f"branespace.data_layer.{self.dialect}.database.statements")
            native.execute(session._connection, sql, values)


class SQLiteTurnGraphTests(TurnGraphContract, TestCase):
    dialect = "sqlite"

    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())) / "home"
        initialize_selected_core(self.home)
        self.storage = self.enterContext(select_core_storage(self.home)).conversation_storage()

    def test_shared_content_does_not_expand_exact_message_relation_work(self):
        turn = self.arrange_graph()
        with self.storage.session() as session, session.transaction():
            event = session.function_tool_turns.by_id(turn.turn_id).brane_event
            identity = str(uuid4())
            session._connection.execute(
                "INSERT INTO relations(id,relation_type,source_event_id) VALUES(?,?,?)",
                (identity, "fixture.shared_content", event.id),
            ).close()
            participants = (
                RelationParticipant("message", "brane", turn.turn_id, 1),
                RelationParticipant("content", "object", "shared-body", 2),
            )
            session._connection.executemany(
                "INSERT INTO relation_participants(relation_id,position,role,target_type,target_id) "
                "VALUES(?,?,?,?,?)",
                (
                    (identity, p.position, p.role, p.target_type.value, p.target_id)
                    for p in participants
                ),
            ).close()
            selector = RelationMatch("fixture.shared_content", participants)

            def observed():
                steps = []
                native = native_sqlite_connection(session._connection)
                native.set_progress_handler(lambda: steps.append(1) or 0, 100)
                try:
                    found = session.relations.read_matches((selector, selector))
                finally:
                    native.set_progress_handler(None, 0)
                self.assertEqual([group[0].id for group in found], [identity, identity])
                return len(steps) * 100

            before = observed()
            session._connection.executemany(
                "INSERT INTO branes(id,brane_type,source_event_id) VALUES(?,?,?)",
                ((f"other-message-{i}", "fixture.message", event.id) for i in range(10000)),
            ).close()
            session._connection.executemany(
                "INSERT INTO relations(id,relation_type,source_event_id) VALUES(?,?,?)",
                ((f"shared-noise-{i}", "fixture.shared_content", event.id) for i in range(10000)),
            ).close()
            session._connection.executemany(
                "INSERT INTO relation_participants(relation_id,position,role,target_type,target_id) "
                "VALUES(?,?,?,?,?)",
                (
                    row
                    for i in range(10000)
                    for row in (
                        (f"shared-noise-{i}", 1, "message", "brane", f"other-message-{i}"),
                        (f"shared-noise-{i}", 2, "content", "object", "shared-body"),
                    )
                ),
            ).close()
            self.assertLessEqual(observed(), before + 1000)

    def test_turn_graph_bounds_work_to_selected_relation_participants(self):
        turn = self.arrange_graph()
        with self.storage.session() as session, session.transaction():
            expected = decode_turn_graph(
                read_turn_graph(session._connection, dialect="sqlite", turn_id=turn.turn_id),
                dialect="sqlite",
            )

            def observed():
                steps = []
                # Test instrumentation uses the trusted native handle; invoking
                # a driver escape through the runtime lease deliberately retires it.
                native = native_sqlite_connection(session._connection)
                native.set_progress_handler(lambda: steps.append(1) or 0, 100)
                try:
                    rows = read_turn_graph(
                        session._connection, dialect="sqlite", turn_id=turn.turn_id
                    )
                finally:
                    native.set_progress_handler(None, 0)
                self.assertEqual(decode_turn_graph(rows, dialect="sqlite"), expected)
                return len(steps) * 100

            before = observed()
            session._connection.executemany(
                "INSERT INTO relations(id,relation_type,source_event_id) VALUES(?,?,?)",
                (
                    (
                        f"fixture-noise-{index}",
                        expected.relations[0].relation_type,
                        expected.brane_event.id,
                    )
                    for index in range(10000)
                ),
            ).close()
            session._connection.executemany(
                "INSERT INTO relation_participants(relation_id,position,role,target_type,target_id) "
                "VALUES(?,?,?,'plugin',?)",
                (
                    (f"fixture-noise-{index}", position, "item", f"noise-{index}-{position}")
                    for index in range(10000)
                    for position in (1, 3)
                ),
            ).close()
            self.assertLessEqual(observed(), before + 1000)
            # Creation families grow independently of their selected graph.
            # Correlated TEXT columns must still use the JSON identity index.
            session._connection.executemany(
                "INSERT INTO events(id,event_type,source,payload_json) VALUES(?,?,?,?)",
                (
                    (
                        str(uuid4()),
                        event.event_type,
                        event.source,
                        json.dumps({**to_json_compatible(event.payload), field: str(uuid4())}),
                    )
                    for event, field in (
                        (expected.brane_event, "brane_id"),
                        (expected.relation_events[0], "relation_id"),
                    )
                    for _ in range(5000)
                ),
            ).close()
            self.assertLessEqual(observed(), before + 1000)

    def test_relation_sets_bound_native_bindings_and_unrelated_corpus_work(self):
        from branespace.data_layer.common.agent_custody.graph_sets.read import _batches, _query
        from branespace.data_layer.sqlserver.database.statements import _bind

        wide = RelationMatch(
            "fixture.wide",
            tuple(
                RelationParticipant(
                    "item", RelationTargetType.PLUGIN, f"fixture-{index}", index + 1
                )
                for index in range(32)
            ),
        )
        batches = tuple(_batches((wide,) * 16, "sqlserver"))
        self.assertEqual(len(batches), 1)
        for batch, oversized, compact in batches:
            self.assertFalse(oversized)
            sql, parameters = _query(batch, "sqlserver", compact=compact)
            self.assertLessEqual(len(_bind(sql, parameters)[1]), 900)

        # The SQLite set query transports selectors as two JSON bindings.
        # Wide but bounded sets must not fall back to one query per selector.
        batches = tuple(_batches((wide,) * 64, "sqlite"))
        self.assertEqual(len(batches), 1)
        sql, parameters = _query(batches[0][0], "sqlite")
        self.assertEqual(len(parameters), 2)

        turn = self.arrange_graph()
        with self.storage.session() as session, session.transaction():
            graph = session.function_tool_turns.by_id(turn.turn_id)
            relation = graph.relations[0]
            selectors = (
                RelationMatch(relation.relation_type, relation.participants),
                RelationTargetWindow("brane", turn.turn_id, (relation.relation_type,), 2),
            )

            reads = []
            native = native_sqlite_connection(session._connection)
            native.set_trace_callback(
                lambda sql: reads.append(1) if sql.startswith("WITH rel_set_") else None
            )
            try:
                found = session.relations.read_matches((selectors[0],) * 64)
            finally:
                native.set_trace_callback(None)
            self.assertEqual(found, ((relation,),) * 64)
            self.assertEqual(len(reads), 1)

            def observed():
                steps = []
                native = native_sqlite_connection(session._connection)
                native.set_progress_handler(lambda: steps.append(1) or 0, 100)
                try:
                    found = session.relations.read_matches(selectors)
                finally:
                    native.set_progress_handler(None, 0)
                self.assertEqual(found[0], (relation,))
                return len(steps) * 100

            before = observed()
            session._connection.executemany(
                "INSERT INTO relations(id,relation_type,source_event_id) VALUES(?,?,?)",
                (
                    (f"fixture-noise-{index}", relation.relation_type, graph.brane_event.id)
                    for index in range(10000)
                ),
            )
            session._connection.executemany(
                "INSERT INTO relation_participants(relation_id,position,role,target_type,target_id) "
                "VALUES(?,?,?,'plugin',?)",
                (
                    (f"fixture-noise-{index}", position, "item", f"noise-{index}-{position}")
                    for index in range(10000)
                    for position in (1, 2)
                ),
            )
            self.assertLessEqual(observed(), before + 1000)


class PostgreSQLTurnGraphTests(TurnGraphContract, PostgreSQLRestoreFixture):
    dialect = "postgresql"


class MySQLTurnGraphTests(TurnGraphContract, MySQLRestoreFixture):
    dialect = "mysql"


class OracleTurnGraphTests(TurnGraphContract, OracleRestoreFixture):
    dialect = "oracle"

    def test_relation_set_plan_uses_indexed_complete_participant_joins(self):
        from oracledb import DB_TYPE_CLOB

        from branespace.data_layer.common.agent_custody.graph_sets.read import _query

        turn = self.arrange_graph()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            relation = session.function_tool_turns.by_id(turn.turn_id).relations[0]
            # A 200-turn history has 1,800 mixed selectors. The former nested
            # NOT EXISTS re-expanded their expected JSON rows per candidate
            # and exceeded the ordinary native call deadline at this size.
            selectors = (
                RelationMatch(relation.relation_type, relation.participants),
                RelationTargetWindow("brane", turn.turn_id, (relation.relation_type,), 2),
            ) * 900
            self.assertEqual(session.relations.read_matches(selectors), ((relation,),) * 1800)
            sql, _ = _query(selectors, "oracle")
            # Compare the complete statement as character data while its
            # originating connection still owns the prepared cursor cache.
            with self.native.admin() as connection, connection.cursor() as cursor:
                cursor.setinputsizes(expected_sql=DB_TYPE_CLOB)
                cursor.execute(
                    "SELECT p.operation,p.options,p.object_name FROM v$sql s JOIN v$sql_plan p "
                    "ON p.sql_id=s.sql_id AND p.child_number=s.child_number "
                    "WHERE s.parsing_schema_name=:owner "
                    "AND DBMS_LOB.COMPARE(s.sql_fulltext,:expected_sql)=0",
                    owner=self.operator.namespace,
                    expected_sql=sql,
                )
                plan = cursor.fetchall()
        self.assertTrue(plan)
        self.assertFalse(
            [
                row
                for row in plan
                if row[1] in ("FULL", "FAST FULL SCAN")
                and row[2] in ("RELATIONS", "RELATION_PARTICIPANTS")
            ]
        )


class SQLServerTurnGraphTests(TurnGraphContract, SQLServerRestoreFixture):
    dialect = "sqlserver"

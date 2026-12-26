"""Run-scoped terminal evidence on actual SQLite and PostgreSQL sessions."""

import json
import os
import unittest
from dataclasses import replace
from importlib import import_module
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveIntentEvidence,
    SequentialMoveRecord,
    SequentialMoveRole,
    SequentialMoveTerminalEvidence,
)
from branespace.app.services.agents.runs.sequential.execution.terminal import (
    fact_inventory as facts,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.fact_contracts import (
    SequentialTerminalIntegrityError,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.integrity import (
    _require_outer_fact_cardinality,
)
from branespace.kernel.domain.extensions.runtime import Move, MoveState
from tests.integration.agents.function_tools.storage import test_journal as fixture


class TerminalInventoryContract:
    def arrange(self):
        self.storage = self.enterContext(self.provider.session())
        self.events = self.storage.events

    def append(self, kind, **payload):
        return self.events.append(event_type=kind, source="fixture", actor_id=None, payload=payload)

    def read(self, records=()):
        return facts.terminal_fact_inventory(self.events, records=records, invocation_id="root")

    def model_record(self, *, ordinal=1):
        move_id = f"move-{ordinal}"
        child_id = "child" if ordinal == 1 else f"child-{ordinal}"
        selection = self.append(
            facts.SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE, invocation_id="root", move_id=move_id
        )
        intent = self.append(
            facts.AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
            invocation_id="root",
            child_model_invocation_id=child_id,
            move_id=move_id,
        )
        child = tuple(
            self.append(kind, invocation_id=child_id)
            for kind in (
                facts.MODEL_INVOCATION_STARTED_EVENT_TYPE,
                facts._MODEL_TERMINAL_EVENT_TYPES[0],
                facts.CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
            )
        )
        record = retained(SequentialMoveRole.MODEL_INFERENCE, intent, (selection.id,), child[1:])
        record = replace(
            record,
            callback_ordinal=ordinal,
            move=replace(record.move, id=move_id, sequence=ordinal),
        )
        return record, (selection, intent, *child)

    def test_complete_model_inventory_retains_duplicate_child_witness(self):
        self.arrange()
        with self.storage.transaction():
            record, expected = self.model_record()
        with self.storage.read_snapshot():
            self.assertEqual(self.read((record,)), expected)
        with self.storage.transaction():
            self.append(facts.MODEL_INVOCATION_STARTED_EVENT_TYPE, invocation_id="child")
        with self.storage.read_snapshot(), self.assertRaises(SequentialTerminalIntegrityError):
            self.read((record,))

    def test_unacknowledged_root_fact_blocks_empty_prefix(self):
        self.arrange()
        with self.storage.transaction():
            self.append(facts.SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE, invocation_id="root")
        with self.storage.read_snapshot(), self.assertRaises(SequentialTerminalIntegrityError):
            self.read()

    def test_unacknowledged_recall_survives_the_scope_filter(self):
        self.arrange()
        with self.storage.transaction():
            expected = self.append(
                facts.MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                parent_operation_id="root",
                capability_name=facts.MEMORY_RECALL_CAPABILITY_NAME,
            )
            self.append(
                facts.MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                parent_operation_id="root",
                capability_name="memory.other",
            )
        with self.storage.read_snapshot():
            inventory = self.read()
            self.assertEqual(inventory, (expected,))
            with self.assertRaises(SequentialTerminalIntegrityError):
                _require_outer_fact_cardinality(inventory, evidence=(), invocation_id="root")

    def test_native_trace_uses_move_identity_and_retains_duplicates(self):
        self.arrange()
        with self.storage.transaction():
            intent = self.append(
                facts.SEQUENTIAL_NATIVE_TOOL_INTENT_EVENT_TYPE, invocation_id="root"
            )
            trace = self.append(
                facts.CAPABILITY_INVOCATION_TRACED_EVENT_TYPE, invocation_id="move-1"
            )
            self.append(facts.CAPABILITY_INVOCATION_TRACED_EVENT_TYPE, invocation_id="other")
            record = retained(SequentialMoveRole.WEB_SEARCH, intent, (), (trace,))
        with self.storage.read_snapshot():
            self.assertEqual(self.read((record,)), (intent, trace))
        with self.storage.transaction():
            self.append(facts.CAPABILITY_INVOCATION_TRACED_EVENT_TYPE, invocation_id="move-1")
        with self.storage.read_snapshot(), self.assertRaises(SequentialTerminalIntegrityError):
            self.read((record,))

    def test_cited_foreign_fact_is_not_hidden_by_parent_filter(self):
        self.arrange()
        with self.storage.transaction():
            fact = self.append(
                facts.SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE, invocation_id="foreign"
            )
            record = retained(SequentialMoveRole.COMPUTER_EXECUTION, fact, (), ())
        with self.storage.read_snapshot():
            self.assertEqual(self.read((record,)), (fact,))

    def test_correlated_pages_preserve_order_and_stop_at_one_extra_witness(self):
        self.arrange()
        kind = facts.AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE
        with self.storage.transaction():
            expected = tuple(self.append(kind, invocation_id="root") for _ in range(270))
            for _ in range(30):
                self.append(kind, invocation_id="other")
        module = import_module(type(self.events).__module__)
        read = module.read_stored_event
        with self.storage.read_snapshot():
            with patch.object(module, "read_stored_event", wraps=read) as decode:
                self.assertEqual(
                    facts._correlated_inventory(
                        self.events,
                        event_types=(kind,),
                        maximum=270,
                        invocation_id="root",
                    ),
                    expected,
                )
                self.assertEqual(decode.call_count, 270)
            with (
                patch.object(module, "read_stored_event", wraps=read) as decode,
                self.assertRaises(SequentialTerminalIntegrityError),
            ):
                facts._correlated_inventory(
                    self.events,
                    event_types=(kind,),
                    maximum=256,
                    invocation_id="root",
                )
            self.assertEqual(decode.call_count, 257)

    def memory_filter(self):
        return self.events.list_events_by_type(
            event_types=facts._MEMORY_TYPES,
            parent_operation_id="root",
            capability_name=facts.MEMORY_RECALL_CAPABILITY_NAME,
            after_sequence=0,
            limit=3,
        )

    def test_parent_and_capability_are_exact_conjunctive_filters(self):
        self.arrange()
        kind = facts.MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE
        with self.storage.transaction():
            target = self.append(
                kind,
                parent_operation_id="root",
                capability_name=facts.MEMORY_RECALL_CAPABILITY_NAME,
            )
            for parent, capability in (
                ("Root", facts.MEMORY_RECALL_CAPABILITY_NAME),
                ("root", "MEMORY.RECALL"),
                ("other", "memory.other"),
            ):
                self.append(kind, parent_operation_id=parent, capability_name=capability)
        with self.storage.read_snapshot():
            self.assertEqual(self.memory_filter(), (target,))
            self.assertEqual(
                self.events.list_events_by_type(
                    event_types=facts._MEMORY_TYPES,
                    parent_operation_id="root",
                    capability_name=facts.MEMORY_RECALL_CAPABILITY_NAME,
                    after_sequence=target.sequence,
                    limit=3,
                ),
                (),
            )


def retained(role, intent, supporting, terminal):
    return SequentialMoveRecord(
        callback_ordinal=1,
        role=role,
        move=Move(
            id="move-1",
            run_id="run",
            sequence=1,
            move_type=role.move_type,
            state=MoveState.COMPLETED,
            payload={},
            created_at="now",
            updated_at="now",
        ),
        intent=SequentialMoveIntentEvidence(role, intent.id, supporting),
        terminal=SequentialMoveTerminalEvidence(role, tuple(item.id for item in terminal), None),
    )


class SQLiteTerminalInventoryTests(TerminalInventoryContract, unittest.TestCase):
    setUp = fixture.SQLiteJournalTests.setUp
    reopen = fixture.SQLiteJournalTests.reopen

    def test_role_inspection_reads_move_pages_in_sets(self):
        from branespace.app.services.agents.runs.sequential.inspection.selected_facts import (
            read_move_evidence,
        )
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        self.arrange()
        with self.storage.transaction():
            records = tuple(self.model_record(ordinal=index + 1) for index in range(32))
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
        with self.storage.read_snapshot():
            for size in (1, 8, 32):
                with meter.enabled(), meter.measure(str(size)):
                    actual = read_move_evidence(
                        self.storage,
                        tuple(record.move for record, _ in records[:size]),
                        invocation_id="root",
                    )
                self.assertEqual(
                    tuple(row.events for row in actual),
                    tuple(events for _, events in records[:size]),
                )
                self.assertTrue(all(row.relations == row.runtime == () for row in actual))
        report = meter.report()
        self.assertTrue(report["valid"])
        # Each event pass batches 16 moves. All compact relation selectors fit in one read.
        self.assertEqual(
            [report["windows"][str(size)]["product"]["execute"] for size in (1, 8, 32)], [3, 3, 5]
        )

    def test_parent_query_uses_the_sqlite_index(self):
        self.arrange()
        from branespace.data_layer.common.agent_custody.graph_sets import events as selected

        observed, query = [], selected._query

        def capture(*args, **kwargs):
            result = query(*args, **kwargs)
            observed.append(result)
            return result

        with self.storage.read_snapshot(), patch.object(selected, "_query", capture):
            self.read()
        ((statement, parameters),) = observed
        plan = " ".join(
            str(tuple(row))
            for row in self.storage._connection.execute(
                "EXPLAIN QUERY PLAN " + statement, parameters
            )
        )
        self.assertIn("events_memory_parent_lineage", plan)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLTerminalInventoryTests(TerminalInventoryContract, unittest.TestCase):
    setUp = fixture.PostgreSQLJournalTests.setUp
    reopen = fixture.PostgreSQLJournalTests.reopen

    def test_parent_query_has_an_indexed_native_plan(self):
        self.arrange()
        connection, observed = self.storage._connection, []
        execute = connection.execute

        def record(statement, arguments=None):
            if statement.startswith("SELECT * FROM events WHERE event_type = ANY"):
                observed.append((statement, arguments))
            return execute(statement, arguments)

        with self.storage.read_snapshot():
            with patch.object(connection, "execute", side_effect=record):
                self.memory_filter()
            # Eligibility on a tiny fixture, not a production planner benchmark.
            connection.execute("SET LOCAL enable_seqscan=off")
            ((query, arguments),) = observed
            rows = connection.execute("EXPLAIN (FORMAT JSON) " + query, arguments).fetchall()
            self.assertIn("events_memory_parent_lineage", json.dumps(rows))

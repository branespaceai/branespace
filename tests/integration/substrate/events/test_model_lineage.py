"""Bounded model-fact acknowledgement on both actual storage adapters."""

import json
import os
import unittest
from contextlib import closing, contextmanager
from importlib import import_module
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.callbacks.model.facts import matching_events
from branespace.app.services.agents.runs.sequential.callbacks.model.ledger import (
    SequentialAgentModelFactLedgerAdapter,
)
from tests.integration.agents.function_tools.storage import test_journal as fixture

TYPES = ("fixture.model.started", "fixture.model.completed")
CORRELATIONS = (
    "move_id",
    "invocation_id",
    "job_id",
    "run_id",
    "parent_operation_id",
    "capability_name",
)


class ModelLineageContract:
    def arrange(self):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        self.owner = self.enterContext(closing(RunStorage(self.provider, history)))

    @contextmanager
    def phase(self, *, write=False):
        acquire = self.owner.write if write else self.owner.read
        with acquire("fixture.model_lineage") as phase:
            self.storage, self.events = phase.session, phase.session.events
            self.ledger = SequentialAgentModelFactLedgerAdapter(storage_phase=phase)
            try:
                yield phase
            finally:
                del self.storage, self.events, self.ledger

    def append(self, payload, kind=TYPES[0]):
        return self.ledger.append(event_type=kind, source="fixture", actor_id=None, payload=payload)

    @contextmanager
    def capture_statements(self):
        connection = self.storage._connection
        statements = []
        native_access = getattr(type(connection), "__getattr__", None)

        if native_access is None:
            # The direct native PostgreSQL contract has no lease facade.
            native_execute = type(connection).execute

            def observe_native(owner, statement, parameters=None, **options):
                if owner is connection:
                    statements.append((statement, parameters))
                return native_execute(owner, statement, parameters, **options)

            with patch.object(type(connection), "execute", observe_native):
                yield statements
            return

        def observe(owner, name):
            method = native_access(owner, name)
            if owner is not connection or name != "execute":
                return method

            def execute(statement, parameters=None):
                statements.append((statement, parameters))
                return method(statement) if parameters is None else method(statement, parameters)

            return execute

        with patch.object(type(connection), "__getattr__", observe):
            yield statements

    def test_real_model_fact_seam_never_requests_type_wide_inventory(self):
        self.arrange()
        with self.phase(write=True):
            target = self.append({"move_id": "selected", "invocation_id": "selected-call"})
            self.append({"move_id": "foreign", "invocation_id": "foreign-call"})
        with self.phase():
            read = self.events.list_events_by_type

            def bounded(**arguments):
                self.assertEqual(arguments["limit"], 2)
                self.assertTrue(arguments.get("move_id") or arguments.get("invocation_id"))
                return read(**arguments)

            with patch.object(self.events, "list_events_by_type", bounded):
                self.assertEqual(
                    matching_events(self.ledger, event_types=TYPES, move_id="selected"), (target,)
                )
                self.assertEqual(
                    matching_events(
                        self.ledger, event_types=TYPES, child_invocation_id="selected-call"
                    ),
                    (target,),
                )

    def test_exact_string_correlations_preserve_order_and_duplicate_detection(self):
        self.arrange()
        with self.phase(write=True):
            for value in (None, 1, True, ["1"], {"id": "1"}, "foreign", "1"):
                self.append({field: value for field in CORRELATIONS})
            expected = tuple(
                self.append({field: "picked" for field in CORRELATIONS}, TYPES[i % 2])
                for i in range(4)
            )
            self.append({"move_id": "picked", "invocation_id": "picked"}, "fixture.other")
        with self.phase():
            for field in CORRELATIONS:
                with self.subTest(field=field):
                    self.assertEqual(
                        self.events.list_events_by_type(
                            event_types=TYPES, limit=2, **{field: "picked"}
                        ),
                        expected[:2],
                    )
                    rows = self.events.list_events_by_type(
                        event_types=TYPES, limit=2, **{field: "1"}
                    )
                    self.assertEqual(len(rows), 1)
                    self.assertEqual(rows[0].payload[field], "1")
            self.assertEqual(
                self.events.list_events_by_type(
                    event_types=TYPES, limit=2, move_id="picked", invocation_id="foreign"
                ),
                (),
            )
            self.assertEqual(
                matching_events(self.ledger, event_types=TYPES, move_id="picked"), expected[:2]
            )

    def test_case_distinction_and_missing_identity_do_not_broaden_lookup(self):
        self.arrange()
        with self.phase(write=True):
            first = self.append({"move_id": "AbC", "invocation_id": "AbC"})
            self.append({"move_id": "abc", "invocation_id": "abc"})
            self.append({"nested": {"move_id": "AbC"}})
        with self.phase():
            self.assertEqual(
                self.events.list_events_by_type(event_types=TYPES, limit=2, move_id="AbC"), (first,)
            )
            self.assertEqual(matching_events(self.ledger, event_types=TYPES, move_id="absent"), ())
            with (
                patch.object(self.events, "list_events_by_type") as read,
                self.assertRaises(ValueError),
            ):
                matching_events(self.ledger, event_types=TYPES)
            read.assert_not_called()

    def test_invalid_filter_or_limit_does_not_issue_inventory(self):
        self.arrange()
        with self.phase():
            for field in CORRELATIONS:
                for value in (False, 1, "", " padded "):
                    with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                        self.events.list_events_by_type(
                            event_types=TYPES, limit=2, **{field: value}
                        )
            for limit in (False, 0, -1, 10002):
                with self.subTest(limit=limit), self.assertRaises(ValueError):
                    self.events.list_events_by_type(
                        event_types=TYPES, limit=limit, move_id="picked"
                    )
            for boundary in (False, -1, 2**63, "1"):
                with self.subTest(after_sequence=boundary), self.assertRaises(ValueError):
                    self.events.list_events_by_type(
                        event_types=TYPES, limit=2, after_sequence=boundary
                    )

    def test_legacy_type_inventory_and_its_explicit_limit_are_preserved(self):
        self.arrange()
        with self.phase(write=True):
            expected = tuple(self.append({"move_id": str(i)}) for i in range(4))
        with self.phase():
            self.assertEqual(self.events.list_events_by_type(event_types=TYPES), expected)
            self.assertEqual(
                self.events.list_events_by_type(event_types=TYPES, limit=2), expected[:2]
            )

    def test_bounded_query_decodes_only_the_duplicate_witnesses(self):
        self.arrange()
        with self.phase(write=True):
            for i in range(30):
                self.append({"move_id": "foreign-" + str(i)})
            expected = tuple(self.append({"move_id": "picked"}) for _ in range(4))
        module = import_module(self.decoder_module)
        with (
            self.phase(),
            patch.object(
                module, self.decoder_name, wraps=getattr(module, self.decoder_name)
            ) as decode,
        ):
            self.assertEqual(
                matching_events(self.ledger, event_types=TYPES, move_id="picked"), expected[:2]
            )
            self.assertEqual(decode.call_count, 2)


class SQLiteModelLineageTests(ModelLineageContract, unittest.TestCase):
    setUp = fixture.SQLiteJournalTests.setUp
    reopen = fixture.SQLiteJournalTests.reopen
    decoder_module = "branespace.data_layer.sqlite.substrate.events.store"
    decoder_name = "event_from_row"

    def test_actual_queries_use_the_correlation_indexes(self):
        self.arrange()
        with self.phase(write=True):
            self.append({"move_id": "picked", "invocation_id": "picked"})
        for field in ("move_id", "invocation_id", "job_id", "run_id"):
            with self.phase():
                connection = self.storage._connection
                with self.capture_statements() as observed:
                    self.events.list_events_by_type(event_types=TYPES, limit=2, **{field: "picked"})
                ((query, parameters),) = [
                    row for row in observed if "WHERE event_type IN (" in row[0]
                ]
                plan = " ".join(
                    str(tuple(row))
                    for row in connection.execute("EXPLAIN QUERY PLAN " + query, parameters)
                )
            expected = {
                "move_id": "events_model_move_lineage",
                "invocation_id": "events_model_invocation_lineage",
                "job_id": "events_job_identity_idx",
                "run_id": "events_run_identity_idx",
            }[field]
            self.assertIn(expected, plan)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLModelLineageTests(ModelLineageContract, unittest.TestCase):
    setUp = fixture.PostgreSQLJournalTests.setUp
    reopen = fixture.PostgreSQLJournalTests.reopen
    decoder_module = "branespace.data_layer.postgresql.substrate.events"
    decoder_name = "_event"

    def test_actual_queries_have_indexed_native_plans(self):
        self.arrange()
        with self.phase(write=True):
            self.append({"move_id": "picked", "invocation_id": "picked"})
        for field in ("move_id", "invocation_id", "job_id", "run_id"):
            with self.phase():
                connection = self.storage._connection
                with self.capture_statements() as observed:
                    self.events.list_events_by_type(event_types=TYPES, limit=2, **{field: "picked"})
                # Eligibility proof on a tiny fixture; not a production planner benchmark.
                connection.execute("SET LOCAL enable_seqscan=off")
                ((query, arguments),) = [
                    row for row in observed
                    if row[0].startswith("SELECT * FROM events WHERE event_type = ANY")
                ]
                rows = connection.execute("EXPLAIN (FORMAT JSON) " + query, arguments).fetchall()
                expected = {
                    "move_id": "events_model_move_lineage",
                    "invocation_id": "events_model_invocation_lineage",
                    "job_id": "computer_quarantine_job_event",
                    "run_id": "events_runtime_run_lineage",
                }[field]
                self.assertIn(expected, json.dumps(rows))

    def test_native_query_never_opens_sqlite(self):
        with patch("sqlite3.connect", side_effect=AssertionError("unselected SQLite")):
            self.test_real_model_fact_seam_never_requests_type_wide_inventory()

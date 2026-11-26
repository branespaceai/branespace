"""Real model-Move refusal receipts through all selected persistence adapters."""

import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from importlib import import_module
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.function_tools.execution.rejections import (
    FunctionToolProposalRejections,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.models.model_inference_tools import ModelMalformedProposal
from branespace.kernel.domain.tools.agent.authority.approvals import TOOL_APPROVAL_EVENT_TYPE
from branespace.kernel.domain.tools.agent.execution.operations import (
    TOOL_INVOCATION_RESERVED_EVENT,
    TOOL_PROPOSAL_REJECTED_EVENT,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.kernel.ports.tools.rejections import ToolProposalRejectionPersistenceError
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.storage import test_model as fixture
from tests.integration.agents.function_tools.storage.test_currentness_facts import (
    _NativeFactsFixture,
)
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture


class SelectedRejectionContract(fixture.SelectedModelFixture):
    def arrange_rejection(self):
        self.arrange()
        self.control.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "response_kind": "malformed_proposal",
                    "malformed_reason": "proposal_batch_unsupported",
                }
            )
        )
        self.result = self.invoke()
        self.assertIsInstance(self.result.response.result, ModelMalformedProposal)
        self.custody.reject_malformed(
            source_model_move_id=self.result.move.id,
            model_call_id=str(uuid4()),
            diagnostic_code=self.result.response.result.reason,
        )
        self.journal = FunctionToolProposalRejections(model_moves=self.moves)
        self.addCleanup(self.journal.close)

    def record(self, **changes):
        return self.journal.record(
            **(
                dict(
                    source_model_move_id=self.result.move.id,
                    proposal_ordinal=1,
                    binding_digest=None,
                    diagnostic_code="proposal_batch_unsupported",
                )
                | changes
            )
        )

    def receipts(self):
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            return reader.tool_rejections.list_for_run(self.claim.run.id)

    def foreign_history(self):
        return replace(self.history, identity=replace(self.history.identity, store_id=str(uuid4())))

    def assert_no_tool_effect(self):
        self.assertEqual(self.durable_moves(), (self.result.move,))
        self.assertIs(self.result.move.state, MoveState.COMPLETED)
        self.assertEqual(len(self.requests()), 1)

    def test_actual_malformed_model_proposal_has_one_acknowledged_no_move_receipt(self):
        self.arrange_rejection()
        event = self.record()
        self.assertEqual(self.receipts(), (event,))
        self.assertEqual(event.event_type, TOOL_PROPOSAL_REJECTED_EVENT)
        self.assertEqual(event.actor_id, self.identity.agent_provider_plugin_id)
        self.assertEqual(event.source, "kernel.agent_tools")
        self.assertEqual(
            set(event.payload),
            {
                "schema_version",
                "revision",
                "run_id",
                "source_model_move_id",
                "proposal_ordinal",
                "binding_digest",
                "diagnostic_code",
            },
        )
        self.assert_no_tool_effect()

    def test_duplicate_receipt_is_rejected_after_reopening_without_another_event(self):
        self.arrange_rejection()
        event = self.record()
        with (
            self.reopen().session() as writer,
            writer.transaction() as scope,
            self.assertRaises(ToolProposalRejectionPersistenceError),
        ):
            writer.tool_rejections.append(
                scope=scope,
                payload=event.payload,
                expected_job_id=self.claim.job.id,
                expected_binding_digest=self.claim.binding.digest,
            )
        self.assertEqual(self.receipts(), (event,))
        self.assert_no_tool_effect()

    def test_competing_receipt_writers_publish_exactly_one_canonical_fact(self):
        self.arrange_rejection()
        barrier = Barrier(2)
        job_id, binding_digest = self.claim.job.id, self.claim.binding.digest
        payload = dict(
            schema_version=1,
            revision=1,
            run_id=self.claim.run.id,
            source_model_move_id=self.result.move.id,
            proposal_ordinal=1,
            binding_digest=None,
            diagnostic_code="proposal_batch_unsupported",
        )

        def append():
            with self.reopen().session() as writer:
                barrier.wait(timeout=15)
                try:
                    with writer.transaction() as scope:
                        writer.require_participants(scope)
                        return writer.tool_rejections.append(
                            scope=scope,
                            payload=payload,
                            expected_job_id=job_id,
                            expected_binding_digest=binding_digest,
                        )
                except ToolProposalRejectionPersistenceError:
                    return None

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(append) for _ in range(2)]
            events = tuple(future.result(timeout=30) for future in futures)
        self.assertEqual(sum(event is not None for event in events), 1)
        self.assertEqual(self.receipts(), tuple(event for event in events if event is not None))
        self.assert_no_tool_effect()

    def test_two_rejected_model_rounds_keep_ordered_receipts_after_reopen(self):
        self.arrange_rejection()
        first = self.record()
        second = self.invoke()
        self.custody.reject_malformed(
            source_model_move_id=second.move.id,
            model_call_id=str(uuid4()),
            diagnostic_code=second.response.result.reason,
        )
        last = self.record(source_model_move_id=second.move.id, proposal_ordinal=2)
        self.assertEqual(self.receipts(), (first, last))
        self.assertEqual(self.durable_moves(), (self.result.move, second.move))
        self.assertEqual(len(self.requests()), 2)

    def test_known_rollback_after_append_leaves_no_receipt(self):
        self.arrange_rejection()
        with self.reopen().session(readonly=True) as reader:
            store_type = type(reader.tool_rejections)
        append = store_type.append

        def fail(store, **values):
            append(store, **values)
            raise RuntimeError("synthetic rollback")

        with patch.object(store_type, "append", fail), self.assertRaises(RuntimeError):
            self.record()
        self.assertEqual(self.receipts(), ())
        self.assertTrue(self.journal._closed)
        self.assert_no_tool_effect()

    def test_lost_commit_acknowledgement_keeps_one_receipt_and_closes_retry(self):
        self.arrange_rejection()
        with self.lost_commit_ack(), self.assertRaises(TransactionOutcomeUnknownError):
            self.record()
        self.assertEqual(len(self.receipts()), 1)
        with self.assertRaisesRegex(RuntimeError, "journal_closed"):
            self.record()
        self.assertEqual(len(self.receipts()), 1)
        self.assert_no_tool_effect()

    def test_lost_fresh_readback_keeps_one_receipt_without_acknowledgement_or_retry(self):
        self.arrange_rejection()
        with (
            patch.object(
                self.journal, "_readback", side_effect=RuntimeError("synthetic read loss")
            ),
            self.assertRaises(TransactionOutcomeUnknownError),
        ):
            self.record()
        self.assertEqual(len(self.receipts()), 1)
        with self.assertRaisesRegex(RuntimeError, "journal_closed"):
            self.record()
        self.assert_no_tool_effect()

    def test_changed_history_before_write_cannot_publish_receipt(self):
        self.arrange_rejection()
        with (
            patch.object(self.moves, "_history", self.foreign_history()),
            self.assertRaises(ValueError),
        ):
            self.record()
        self.assertEqual(self.receipts(), ())
        self.assert_no_tool_effect()

    def test_changed_history_at_acknowledgement_cannot_acknowledge_existing_fact(self):
        self.arrange_rejection()
        read = self.journal._readback

        changed = []

        def change(event, phase):
            read(event, phase)
            changed.append(event.id)
            self.moves._history = self.foreign_history()

        with (
            patch.object(self.journal, "_readback", change),
            self.assertRaises(TransactionOutcomeUnknownError),
        ):
            self.record()
        self.assertEqual(len(self.receipts()), 1)
        self.assertEqual(len(changed), 1)
        self.assertTrue(self.journal._closed)
        self.assert_no_tool_effect()

    def test_replaced_rejection_participant_is_rejected_even_for_same_database(self):
        self.arrange_rejection()
        with self.reopen().session(readonly=True) as other:
            foreign = other.tool_rejections
        write, changed = RunStorage.write, []

        @contextmanager
        def replace_store(owner, operation):
            with (
                write(owner, operation) as phase,
                patch.object(phase.session, "tool_rejections", foreign),
            ):
                changed.append(operation)
                yield phase

        with (
            patch.object(RunStorage, "write", replace_store),
            self.assertRaises(TransactionScopeError),
        ):
            self.record()
        self.assertEqual(changed, ["tool_proposal_rejection"])
        self.assertEqual(self.receipts(), ())
        self.assert_no_tool_effect()

    def test_foreign_writer_cannot_append_receipt(self):
        self.arrange_rejection()
        event = self.record()
        with (
            self.reopen().session() as first,
            self.reopen().session() as other,
            other.transaction() as scope,
            self.assertRaises(TransactionScopeError),
        ):
            first.tool_rejections.append(
                scope=scope,
                payload=event.payload,
                expected_job_id=self.claim.job.id,
                expected_binding_digest=self.claim.binding.digest,
            )
        self.assertEqual(self.receipts(), (event,))

    def test_rejection_store_cannot_mix_private_participants_from_another_session(self):
        self.arrange_rejection()
        with self.reopen().session() as first, self.reopen().session() as other:
            store = first.tool_rejections
            for name in ("_events", "_runtime", "_approvals"):
                with (
                    self.subTest(participant=name),
                    patch.object(store, name, getattr(other.tool_rejections, name)),
                    self.assertRaises(ToolProposalRejectionPersistenceError),
                ):
                    store.list_for_run(self.claim.run.id)
        self.assertEqual(self.receipts(), ())
        self.assert_no_tool_effect()

    def test_rejection_cannot_acknowledge_an_unowned_write_before_its_fragment(self):
        self.arrange_rejection()
        with self.reopen().session(readonly=True) as reader:
            store_type = type(reader.tool_rejections)
        require, injected = store_type._require_source, []

        def mutate(store, value, metadata):
            result = require(store, value, metadata)
            if not injected:
                injected.append(
                    store._events.append(
                        event_type="fixture.unowned.rejection",
                        actor_id=None,
                        source="fixture",
                        payload={},
                    )
                )
            return result

        with (
            patch.object(store_type, "_require_source", mutate),
            self.assertRaises(TransactionScopeError),
        ):
            self.record()
        self.assertEqual(len(injected), 1)
        self.assertEqual(self.receipts(), ())
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIsNone(reader.events.get_event(injected[0].id))
        self.assert_no_tool_effect()

    def test_caught_rejection_fragment_failure_cannot_commit_a_receipt(self):
        self.arrange_rejection()
        with self.reopen().session(readonly=True) as reader:
            store_type = type(reader.tool_rejections)
        read, append = store_type._read, store_type.append
        inserted, caught = [], []

        def fail_after_append(store, run_id):
            result = read(store, run_id)
            if result:
                inserted.extend(result)
                raise OSError("synthetic receipt failure")
            return result

        def swallow(store, **values):
            try:
                return append(store, **values)
            except OSError:
                caught.append(True)
                return None

        with (
            patch.object(store_type, "_read", fail_after_append),
            patch.object(store_type, "append", swallow),
            self.assertRaises(TransactionScopeError),
        ):
            self.record()
        self.assertEqual((len(inserted), len(caught)), (1, 1))
        self.assertEqual(self.receipts(), ())
        self.assert_no_tool_effect()

    def test_duplicate_canonical_source_is_not_hidden_by_disposable_projections(self):
        self.arrange_rejection()
        event = self.record()
        with self.reopen().session() as writer, writer.transaction():
            writer.events.append(
                event_type=event.event_type,
                source=event.source,
                actor_id=event.actor_id,
                payload=event.payload,
            )
        with self.assertRaises(ToolProposalRejectionPersistenceError):
            self.receipts()
        self.assert_no_tool_effect()

    def test_foreign_source_receipt_is_integrity_failure(self):
        self.arrange_rejection()
        event = self.record()
        with self.reopen().session() as writer, writer.transaction():
            writer.events.append(
                event_type=event.event_type,
                source="fixture.foreign",
                actor_id=None,
                payload=event.payload,
            )
        with self.assertRaises(ToolProposalRejectionPersistenceError):
            self.receipts()

    def test_canonical_reservation_blocks_rejection_even_with_foreign_event_source(self):
        self.arrange_rejection()
        # Deliberately inject corrupt canonical history below the ordinary
        # resource projection validator; the rejection reader must still
        # see the reservation regardless of its source label.
        with (
            self.reopen().session() as writer,
            writer.transaction(),
            patch.object(import_module(type(writer.events).__module__), "project_resource_event"),
        ):
            writer.events.append(
                event_type=TOOL_INVOCATION_RESERVED_EVENT,
                source="fixture.foreign",
                actor_id=None,
                payload={"source_model_move_id": self.result.move.id},
            )
        with self.assertRaisesRegex(
            ToolProposalRejectionPersistenceError, "tool_rejection_source_invoked"
        ):
            self.record()
        self.assertEqual(self.receipts(), ())
        self.assert_no_tool_effect()

    def test_unresolved_canonical_approval_blocks_rejection(self):
        self.arrange_rejection()
        with self.reopen().session() as writer, writer.transaction():
            writer.events.append(
                event_type=TOOL_APPROVAL_EVENT_TYPE,
                source="fixture.foreign",
                actor_id=None,
                payload={
                    "source_model_move_id": self.result.move.id,
                    "approval_id": str(uuid4()),
                },
            )
        with self.assertRaises(ToolProposalRejectionPersistenceError):
            self.record()
        self.assertEqual(self.receipts(), ())
        self.assert_no_tool_effect()

    def test_old_source_move_cannot_receive_rejection_after_new_model_move(self):
        self.arrange_rejection()
        self.invoke()
        with self.assertRaises(RuntimeError):
            self.record()
        self.assertEqual(self.receipts(), ())
        self.assertEqual(len(self.durable_moves()), 2)


class SQLiteRejectionTests(SelectedRejectionContract, unittest.TestCase):
    def setUp(self):
        self.setup_model(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen

    def test_rejection_and_source_queries_use_correlation_indexes(self):
        self.arrange_rejection()
        self.record()
        statements = []
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            connection = reader._connection
            connection.set_trace_callback(statements.append)
            try:
                reader.tool_rejections.list_for_run(self.claim.run.id)
            finally:
                connection.set_trace_callback(None)
            queries = [
                query
                for query in statements
                if "json_extract(" in query
                and ("$.source_model_move_id" in query or "$.run_id" in query)
            ]
            self.assertEqual(len(queries), 3)
            (ledger,) = (query for query in queries if "$.run_id" in query)
            self.assertIn("LEFT JOIN jobs", ledger)
            self.assertFalse(
                any(
                    query.startswith("SELECT * FROM runs") or query.startswith("SELECT * FROM jobs")
                    for query in statements
                )
            )
            for query in queries:
                plan = repr(
                    [tuple(row) for row in connection.execute("EXPLAIN QUERY PLAN " + query)]
                )
                self.assertIn(
                    "events_source_model_type_sequence"
                    if "$.source_model_move_id" in query
                    else "events_run_identity_idx",
                    plan,
                )


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLRejectionTests(SelectedRejectionContract, unittest.TestCase):
    def setUp(self):
        self.setup_model(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen

    def test_native_rejection_acknowledgement_never_opens_sqlite(self):
        self.arrange_rejection()
        with patch("sqlite3.connect", side_effect=AssertionError("foreign SQLite open")):
            event = self.record()
            self.assertEqual(self.receipts(), (event,))
        self.assert_no_tool_effect()

    def test_native_rejection_and_source_queries_can_use_correlation_indexes(self):
        self.arrange_rejection()
        self.record()
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            connection = reader._connection
            execute, statements = connection.execute, []

            def capture(query, params=None):
                if "payload_json::jsonb" in query:
                    statements.append((query, params))
                return execute(query, params)

            with patch.object(connection, "execute", capture):
                reader.tool_rejections.list_for_run(self.claim.run.id)
            connection.execute("SET LOCAL enable_seqscan=off")
            self.assertEqual(len(statements), 3)
            for query, params in statements:
                plan = json.dumps(
                    connection.execute("EXPLAIN (FORMAT JSON) " + query, params).fetchall()
                )
                expected_indexes = (
                    ("events_source_model_type_sequence",)
                    if "source_model_move_id" in query
                    else ("events_run_type_sequence", "events_runtime_run_lineage")
                )
                self.assertTrue(any(index in plan for index in expected_indexes), plan)


class _NativeRejectionFixture(_NativeFactsFixture):
    def setUp(self):
        self.setup_model(type(self).setup_selected_fixture)


class MySQLRejectionTests(_NativeRejectionFixture, SelectedRejectionContract, MySQLRestoreFixture):
    fixture_type = MySQLRestoreFixture


class OracleRejectionTests(
    _NativeRejectionFixture, SelectedRejectionContract, OracleRestoreFixture
):
    fixture_type = OracleRestoreFixture


class SQLServerRejectionTests(
    _NativeRejectionFixture,
    SelectedRejectionContract,
    SQLServerRestoreFixture,
):
    fixture_type = SQLServerRestoreFixture


if __name__ == "__main__":
    unittest.main()

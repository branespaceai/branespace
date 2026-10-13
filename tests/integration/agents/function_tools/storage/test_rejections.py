"""Real model-Move refusal receipts through both selected persistence adapters."""

import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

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
        store = self.storage.tool_rejections
        append = store.append

        def fail(**values):
            append(**values)
            raise RuntimeError("synthetic rollback")

        with patch.object(store, "append", fail), self.assertRaises(RuntimeError):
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

        def change(event):
            read(event)
            self.moves._history = self.foreign_history()

        with (
            patch.object(self.journal, "_readback", change),
            self.assertRaises(TransactionOutcomeUnknownError),
        ):
            self.record()
        self.assertEqual(len(self.receipts()), 1)
        self.assertTrue(self.journal._closed)
        self.assert_no_tool_effect()

    def test_replaced_rejection_participant_is_rejected_even_for_same_database(self):
        self.arrange_rejection()
        with (
            self.reopen().session() as other,
            patch.object(self.storage, "tool_rejections", other.tool_rejections),
            self.assertRaises((RuntimeError, TransactionScopeError)),
        ):
            self.record()
        self.assertEqual(self.receipts(), ())
        self.assert_no_tool_effect()

    def test_foreign_writer_cannot_append_receipt(self):
        self.arrange_rejection()
        event = self.record()
        with (
            self.reopen().session() as other,
            other.transaction() as scope,
            self.assertRaises(TransactionScopeError),
        ):
            self.storage.tool_rejections.append(
                scope=scope,
                payload=event.payload,
                expected_job_id=self.claim.job.id,
                expected_binding_digest=self.claim.binding.digest,
            )
        self.assertEqual(self.receipts(), (event,))

    def test_rejection_store_cannot_mix_private_participants_from_another_session(self):
        self.arrange_rejection()
        with self.reopen().session() as other:
            for name in ("_events", "_runtime", "_approvals"):
                with (
                    self.subTest(participant=name),
                    patch.object(self.journal._store, name, getattr(other.tool_rejections, name)),
                    self.assertRaises(ToolProposalRejectionPersistenceError),
                ):
                    self.journal._store.list_for_run(self.claim.run.id)
        self.assertEqual(self.receipts(), ())
        self.assert_no_tool_effect()

    def test_duplicate_canonical_source_is_not_hidden_by_disposable_projections(self):
        self.arrange_rejection()
        event = self.record()
        with self.storage.transaction():
            self.events.append(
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
        with self.storage.transaction():
            self.events.append(
                event_type=event.event_type,
                source="fixture.foreign",
                actor_id=None,
                payload=event.payload,
            )
        with self.assertRaises(ToolProposalRejectionPersistenceError):
            self.receipts()

    def test_canonical_reservation_blocks_rejection_even_with_foreign_event_source(self):
        self.arrange_rejection()
        with self.storage.transaction():
            self.events.append(
                event_type=TOOL_INVOCATION_RESERVED_EVENT,
                source="fixture.foreign",
                actor_id=None,
                payload={"source_model_move_id": self.result.move.id},
            )
        with self.assertRaises(ToolProposalRejectionPersistenceError):
            self.record()
        self.assertEqual(self.receipts(), ())
        self.assert_no_tool_effect()

    def test_unresolved_canonical_approval_blocks_rejection(self):
        self.arrange_rejection()
        with self.storage.transaction():
            self.events.append(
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
        connection = self.storage._connection
        statements = []
        with self.storage.read_snapshot():
            connection.set_trace_callback(statements.append)
            try:
                self.storage.tool_rejections.list_for_run(self.claim.run.id)
            finally:
                connection.set_trace_callback(None)
            queries = [query for query in statements if "json_extract(payload_json" in query]
            self.assertEqual(len(queries), 3)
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
        connection = self.storage._connection
        execute, statements = connection.execute, []

        def capture(query, params=None):
            if "payload_json::jsonb" in query:
                statements.append((query, params))
            return execute(query, params)

        with self.storage.read_snapshot():
            with patch.object(connection, "execute", capture):
                self.storage.tool_rejections.list_for_run(self.claim.run.id)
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


if __name__ == "__main__":
    unittest.main()

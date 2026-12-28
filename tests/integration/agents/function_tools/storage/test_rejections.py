"""Real model-Move refusal receipts through all selected persistence adapters."""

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
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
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
from tests.support.substrate.database import (
    assert_postgresql_event_indexes,
    capture_connection_statements,
)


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

    def test_lost_commit_acknowledgement_keeps_one_receipt_and_closes_retry(self):
        self.arrange_rejection()
        with self.lost_commit_ack(), self.assertRaises(TransactionOutcomeUnknownError):
            self.record()
        self.assertEqual(len(self.receipts()), 1)
        with self.assertRaisesRegex(RuntimeError, "journal_closed"):
            self.record()
        self.assertEqual(len(self.receipts()), 1)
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
            with capture_connection_statements(connection) as observed:
                reader.tool_rejections.list_for_run(self.claim.run.id)
            connection.execute("SET LOCAL enable_seqscan=off")
            statements = [item for item in observed if "payload_json::jsonb" in item[0]]
            self.assertEqual(len(statements), 3)
            for (query, params), field in zip(
                statements, ("run_id", "source_model_move_id", "source_model_move_id"), strict=True
            ):
                indexes = (
                    ("events_source_model_type_sequence",)
                    if field == "source_model_move_id"
                    else (
                        "events_run_type_sequence",
                        "events_runtime_run_lineage",
                        "events_correlation_run_id",
                    )
                )
                assert_postgresql_event_indexes(self, connection, query, params, {field: indexes})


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

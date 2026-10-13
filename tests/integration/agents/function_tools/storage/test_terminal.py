"""Selected worker host joined to the actual aggregate terminalization owners."""

import os
import unittest
from contextlib import contextmanager
from dataclasses import replace
from importlib import import_module
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.coordinator import (
    _execute,
    _semantic,
    _terminalizer,
)
from branespace.kernel.domain.extensions.runtime import JobState, RunState
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from tests.integration.agents.function_tool_approval.worker.test_remote_worker import FINAL
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.storage.test_host import SelectedHostFixture


class SelectedTerminalContract(SelectedHostFixture):
    def test_unacknowledged_memory_fact_blocks_terminal_publication(self):
        from branespace.kernel.domain.memory.memory_operation_invocations import (
            MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
        )
        from branespace.kernel.domain.memory.memory_operations import MEMORY_RECALL_CAPABILITY_NAME

        self.arrange_host()
        with self.storage.transaction():
            self.storage.events.append(
                event_type=MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                source="fixture.unacknowledged",
                actor_id=None,
                payload={
                    "parent_operation_id": self.claim.delegation.scope.invocation_id,
                    "capability_name": MEMORY_RECALL_CAPABILITY_NAME,
                },
            )
        result = self.run_terminal()
        self.assertEqual(result.state, "unavailable", result.reason_code)
        self.assert_no_terminal_publication()
        self.assertEqual(len(self.requests()), 1)

    def test_terminal_validation_never_decodes_other_runs_facts(self):
        from branespace.app.services.agents.runs.sequential.execution.terminal.fact_integrity import (
            _FACT_EVENT_TYPES,
        )

        self.arrange_host()
        with self.storage.transaction():
            foreign_ids = {
                self.storage.events.append(
                    event_type=kind,
                    source="fixture.foreign",
                    actor_id=None,
                    payload={"invocation_id": "foreign", "parent_operation_id": "foreign"},
                ).id
                for kind in _FACT_EVENT_TYPES
            }
        module = import_module(type(self.storage.events).__module__)
        name = "event_from_row" if ".sqlite." in module.__name__ else "_event"
        decode = getattr(module, name)
        observed = []

        def selected_only(row):
            observed.append(row["id"])
            if row["id"] in foreign_ids:
                raise RuntimeError("unrelated Run fact decoded")
            return decode(row)

        with patch.object(module, name, selected_only):
            result = self.run_terminal()
        self.assertTrue(observed)
        self.assertFalse(foreign_ids.intersection(observed))
        self.assertEqual(result.state, "succeeded", result.reason_code)

    def run_terminal(self, terminalizer=None):
        terminalizer = terminalizer or _terminalizer(self.outer)
        return _execute(
            self.worker,
            self.host,
            _semantic(
                self.prepared,
                self.claim,
                self.computer_plan,
                self.request,
                self.custody,
                self.session_id,
            ),
            self.callbacks,
            terminalizer,
            self.claim,
            self.outer,
            live_control_ready=None,
        )

    def test_real_worker_run_closes_in_the_selected_store(self):
        self.arrange_host()
        result = self.run_terminal()
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(result.response["move_count"], 1)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(self.claim.run.id).state, RunState.COMPLETED)
            self.assertIs(reader.runtime.get_job(self.claim.job.id).state, JobState.COMPLETED)
            self.assertEqual(
                reader.sequential_delegations.get(self.claim.delegation.delegation_id).state.value,
                "closed",
            )
        self.assertEqual(len(self.requests()), 1)

    def test_real_review_and_tool_receipt_join_terminal_publication(self):
        self.arrange_host()
        with patch.object(self, "execute_host", self.run_terminal):
            result = self.execute_responses([self.tool_proposal(), FINAL])
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(result.response["move_count"], 3)
        self.assertEqual(len(self.displays), 1)
        self.assertEqual(len(self.requests()), 2)

    def test_denied_proposal_receipt_allows_only_model_moves_to_close(self):
        self.arrange_host()
        with patch.object(self, "execute_host", self.run_terminal):
            result = self.execute_responses([self.tool_proposal(), FINAL], decision=False)
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(result.response["move_count"], 2)
        self.assertEqual(self.receipts()[0].payload["diagnostic_code"], "approval_denied")

    def test_unreadable_pending_approval_blocks_terminal_write(self):
        self.arrange_host()
        with patch.object(
            self.storage.sequential_computer_approvals,
            "get_nonterminal_for_run",
            side_effect=RuntimeError("synthetic approval read unavailable"),
        ):
            result = self.run_terminal()
        self.assertEqual(result.state, "unavailable", result.reason_code)
        self.assertIsNone(result.response)
        self.assert_no_terminal_publication()
        self.assertEqual(len(self.requests()), 1)

    def test_lost_terminal_commit_acknowledgement_stays_unknown(self):
        self.arrange_host()
        transaction = self.storage.transaction

        @contextmanager
        def lose_acknowledgement():
            terminal = False
            with transaction() as scope:
                yield scope
                terminal = (
                    self.storage.runtime.get_run(self.claim.run.id).state is RunState.COMPLETED
                )
            if terminal:
                raise TransactionOutcomeUnknownError("synthetic terminal commit loss")

        with patch.object(self.storage, "transaction", lose_acknowledgement):
            result = self.run_terminal()
        self.assert_unknown_after_committed_terminal(result)

    def test_lost_terminal_readback_does_not_release_a_response(self):
        self.arrange_host()
        terminalizer = _terminalizer(self.outer)

        @contextmanager
        def unavailable():
            raise RuntimeError("synthetic terminal readback loss")
            yield

        with patch.object(terminalizer, "_readback_snapshot", unavailable):
            result = self.run_terminal(terminalizer)
        self.assert_unknown_after_committed_terminal(result)

    def test_changed_history_at_terminal_readback_stays_unknown(self):
        self.arrange_host()
        terminalizer = _terminalizer(self.outer)
        snapshot = self.outer._selected.snapshot
        foreign = replace(
            self.history, identity=replace(self.history.identity, store_id=str(uuid4()))
        )

        @contextmanager
        def changed():
            with patch.object(self.outer._selected, "history", foreign), snapshot():
                yield

        with patch.object(terminalizer, "_readback_snapshot", changed):
            result = self.run_terminal(terminalizer)
        self.assert_unknown_after_committed_terminal(result)

    def assert_unknown_after_committed_terminal(self, result):
        self.assertEqual(result.state, "outcome_unknown", result.reason_code)
        self.assertIsNone(result.response)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(self.claim.run.id).state, RunState.COMPLETED)
            self.assertIs(reader.runtime.get_job(self.claim.job.id).state, JobState.COMPLETED)
        self.assertEqual(len(self.requests()), 1)


class SQLiteTerminalTests(SelectedTerminalContract, unittest.TestCase):
    def setUp(self):
        self.setup_worker(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLTerminalTests(SelectedTerminalContract, unittest.TestCase):
    def setUp(self):
        self.setup_worker(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen

    def test_native_pending_approval_blocks_terminal_publication(self):
        from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
            SequentialComputerOperationApproval,
        )
        from tests.integration.agents.runs.sequential.computer import (
            test_operation_approval_sqlite_projection as approval_fixture,
        )

        self.arrange_host()
        _, prepared = approval_fixture._prepared(approval_fixture._delegation(), ordinal=1)
        payload = dict(prepared.payload)
        payload.update(
            job_id=self.claim.job.id,
            run_id=self.claim.run.id,
            invocation_id=self.claim.delegation.scope.invocation_id,
            delegation_id=self.claim.delegation.delegation_id,
        )
        expected = SequentialComputerOperationApproval.from_payload(payload)
        # Inject a valid metadata record as a contradictory durable tail. This
        # does not expose native approval creation or computer dispatch.
        with self.storage.transaction():
            self.storage._connection.execute(
                "INSERT INTO agent_run_sequential_computer_operation_approvals ("
                + ", ".join(payload)
                + ") VALUES ("
                + ", ".join("%s" for _ in payload)
                + ")",
                tuple(payload.values()),
            )
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(
                reader.sequential_computer_approvals.get_by_id(expected.approval_id), expected
            )
            self.assertEqual(
                reader.sequential_computer_approvals.get_nonterminal_for_run(self.claim.run.id),
                expected,
            )
        result = self.run_terminal()
        self.assertEqual(result.state, "unavailable", result.reason_code)
        self.assertIsNone(result.response)
        self.assert_no_terminal_publication()
        self.assertEqual(len(self.requests()), 1)

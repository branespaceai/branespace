"""Public initial Context preparation owns fresh selection facts, not later consent."""

import sys
import threading
import unittest
from contextlib import contextmanager
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.conversations.messages.content import MessageContentReader
from branespace.app.services.agents.sessions.context import function_tool_context as context
from branespace.app.services.agents.sessions.context import selection_owner as owners
from branespace.app.services.agents.sessions.lifecycle.submission import (
    submit_function_tool_cli_turn,
)
from branespace.app.services.agents.sessions.runtime import (
    function_tool_run_binding as turn_binding,
)
from branespace.app.services.agents.tools.preparation.configuration import (
    _PreparedFunctionToolConfiguration,
)
from branespace.app.services.governance.connections.lifecycle.commands import update_connection
from branespace.data_layer.common.transactions.connections import ConnectionOwner
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
)
from tests.integration.agents.function_tools.remote_storage import fixture, test_launch


class ContextSelectionOwnerTests(fixture.RemoteExecutionFixture, unittest.TestCase):
    setup_launch = test_launch.SelectedRemoteLaunchContract.setup_launch
    setUp = test_launch.SQLiteRemoteLaunchTests.setUp
    reopen = test_launch.SQLiteRemoteLaunchTests.reopen
    prepare = test_launch.SelectedRemoteLaunchContract.prepare
    authority = test_launch.SelectedRemoteLaunchContract.authority
    command = test_launch.SelectedRemoteLaunchContract.command
    arrange_intake = test_launch.SelectedRemoteLaunchContract.arrange_intake
    prepare_context = test_launch.SelectedRemoteLaunchContract.prepare_context

    def arrange_selection(self):
        self.arrange_profile()
        self.arrange_intake()
        self.addCleanup(self.sessions.close)
        _, self.turn = submit_function_tool_cli_turn(**self.intake)

    def require_no_selection(self, events):
        self.assertEqual(self.events(), events)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.function_tool_turns.context_events(self.turn.turn_id), ())
            self.assertEqual(reader.runtime.list_jobs(), ())
        self.assertFalse((self.home / "agent-session-workspaces").exists())
        self.assertEqual(self.source.requests(), [])
        self.assertFalse(self.source.computer_calls.exists())

    def test_public_context_uses_one_selection_writer_and_retains_final_turn_check(self):
        self.arrange_selection()
        before = self.events()
        acquire, transaction = ConnectionOwner.lease, owners._ContextSelectionOwner.transaction
        read_turn = turn_binding.require_unbound_function_tool_turn
        lease_gate_states, writers, active, final_reads = [], [], [], []
        callback_gate = threading.RLock()

        @contextmanager
        def counted(owner, *args, **values):
            held_at_checkout = callback_gate.locked()
            try:
                with acquire(owner, *args, **values) as connection:
                    yield connection
            finally:
                lease_gate_states.append((held_at_checkout, callback_gate.locked()))

        @contextmanager
        def written(owner):
            writers.append(owner)
            active.append(True)
            try:
                with patch.object(ConnectionOwner, "lease", counted), transaction(owner) as values:
                    yield values
            finally:
                active.pop()

        def final_check(**values):
            final_reads.append(bool(active))
            return read_turn(**values)

        with (
            patch.object(owners, "plugin_runtime_callback_gate", lambda: callback_gate),
            patch.object(owners._ContextSelectionOwner, "transaction", written),
            patch.object(turn_binding, "require_unbound_function_tool_turn", final_check),
        ):
            prepared = self.prepare_context()
        self.assertEqual(len(writers), 1)
        self.assertEqual(lease_gate_states, [(True, True)], "One lease under the callback gate")
        self.assertEqual(final_reads, [False])
        self.assertEqual(
            tuple(event.event_type for event in self.events()[len(before) :]),
            (AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,),
        )
        plan = prepared.prepare_result.plan.payload
        self.assertEqual(
            tuple(item["text"] for item in plan["request"]["goal"]), self.intake["text_blocks"]
        )
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(len(reader.function_tool_turns.context_events(self.turn.turn_id)), 1)
            self.assertEqual(reader.turns.get(self.turn.turn_id), self.turn)
            self.assertEqual(reader.runtime.list_jobs(), ())
        self.assertEqual(self.source.requests(), [])
        self.assertFalse(self.source.computer_calls.exists())

    def waiting_refusal(self, *, cancellation):
        self.arrange_selection()
        acquire, entered, completed, committed = ConnectionOwner.lease, [], [], []
        read_content = MessageContentReader.get_bounded

        @contextmanager
        def intervene(owner, *args, **values):
            if not entered:
                entered.append(True)
                if cancellation:
                    # The operator's independent cancel response reads its own turn view.
                    with patch.object(MessageContentReader, "get_bounded", read_content):
                        self.sessions.cancel_turn(
                            session_id=self.turn.conversation_id,
                            turn_id=self.turn.turn_id,
                            command_origin="local.cli",
                            authority_scope=f"app_home:{self.home}",
                            idempotency_key=str(uuid4()),
                        )
                    with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
                        self.assertNotEqual(reader.turns.get(self.turn.turn_id), self.turn)
                else:
                    for endpoint in (
                        "https://mcp.example/changed",
                        "https://mcp.example/synthetic",
                    ):
                        update_connection(
                            home=self.home,
                            plugin_source_roots=(self.root,),
                            connection_id=self.connection.connection_id,
                            display_name="Selected remote tool",
                            settings={"endpoint": endpoint},
                            secret_refs={},
                            command_origin="local.cli",
                            storage_provider=self.reopen(),
                        )
                committed.extend(self.events())
                completed.append(True)
            with acquire(owner, *args, **values) as connection:
                yield connection

        with (
            patch.object(ConnectionOwner, "lease", intervene),
            patch.object(
                MessageContentReader, "get_bounded", side_effect=AssertionError("private bytes")
            ) as read,
            self.assertRaises(context.FunctionToolTurnContextUnavailable),
        ):
            self.prepare_context()
        self.assertEqual(entered, [True])
        self.assertEqual(completed, [True])
        read.assert_not_called()
        self.require_no_selection(tuple(committed))

    def test_committed_dependency_change_back_before_acquisition_refuses(self):
        self.waiting_refusal(cancellation=False)

    def test_committed_cancellation_before_acquisition_refuses(self):
        self.waiting_refusal(cancellation=True)

    def test_self_restoring_metadata_keeps_ordinary_callback_path(self):
        self.arrange_selection()
        kind = type(self.catalog_authority._options)
        capture, reached = kind._capture, []

        def custom(receiver, *args, **values):
            reached.append(True)
            kind._capture = capture
            self.assertIsNone(values.get("_storage_session"))
            return capture(receiver, *args, **values)

        with (
            patch.object(kind, "_capture", custom),
            patch.object(
                owners._ContextSelectionOwner,
                "transaction",
                side_effect=AssertionError("custom metadata entered owned selection"),
            ),
        ):
            self.prepare_context()
        self.assertTrue(reached)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(len(reader.function_tool_turns.context_events(self.turn.turn_id)), 1)

    def test_failure_after_context_append_rolls_back_without_publishing_frontier(self):
        self.arrange_selection()
        before, append, reached = self.events(), context.record_context_selection, []
        index = self.profile._configuration.lease._owner
        frontier = index._cursor

        def interrupted(*args, **values):
            append(*args, **values)
            reached.append(True)
            raise OSError("synthetic Context append failure")

        with (
            patch.object(context, "record_context_selection", interrupted),
            self.assertRaises(context.FunctionToolTurnContextUnavailable),
        ):
            self.prepare_context()
        self.assertEqual(reached, [True])
        self.assertIs(index._cursor, frontier)
        self.require_no_selection(before)

    def test_committed_cleanup_loss_withholds_continuation_and_cannot_repeat_selection(self):
        self.arrange_selection()
        ready, reached = owners.require_profile_readiness_after_read, []

        def lose_acknowledgement(*args):
            ready(*args)
            reached.append(True)
            raise OSError("synthetic cleanup acknowledgement loss")

        with (
            patch.object(owners, "require_profile_readiness_after_read", lose_acknowledgement),
            self.assertRaises(context.FunctionToolTurnContextOutcomeUnknown),
        ):
            self.prepare_context()
        self.assertEqual(reached, [True])
        before = self.events()
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(len(reader.function_tool_turns.context_events(self.turn.turn_id)), 1)
            self.assertEqual(reader.runtime.list_jobs(), ())
        self.assertFalse((self.home / "agent-session-workspaces").exists())
        with self.assertRaises(context.FunctionToolTurnContextUnavailable):
            self.prepare_context()
        self.assertEqual(self.events(), before)
        self.assertEqual(self.source.requests(), [])

    def test_metadata_savepoint_rollback_is_not_owned_context_work(self):
        self.arrange_selection()
        before, reached = self.events(), []
        index = self.profile._configuration.lease._owner
        frontier = index._cursor
        code = _PreparedFunctionToolConfiguration._require_profile_matches.__code__

        def observe(frame, event, result):
            if (
                event != "call"
                or frame.f_code is not code
                or reached
                or frame.f_back.f_code
                is not owners._ContextSelectionOwner._require_current.__code__
            ):
                return
            connection = frame.f_back.f_locals["session"]._connection
            connection.execute("SAVEPOINT context_selection_probe").close()
            cursor = connection.execute(
                "DELETE FROM relation_adjacency WHERE relation_id = "
                "(SELECT relation_id FROM relation_adjacency LIMIT 1)"
            )
            try:
                self.assertGreater(cursor.rowcount, 0)
            finally:
                cursor.close()
            connection.execute("ROLLBACK TO context_selection_probe").close()
            connection.execute("RELEASE context_selection_probe").close()
            reached.append(True)

        previous = sys.getprofile()
        sys.setprofile(observe)
        try:
            with self.assertRaises(context.FunctionToolTurnContextUnavailable):
                self.prepare_context()
        finally:
            sys.setprofile(previous)
        self.assertEqual(reached, [True])
        self.assertIs(index._cursor, frontier)
        self.require_no_selection(before)

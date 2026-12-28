"""Public initial Context preparation owns fresh selection facts, not later consent."""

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
from branespace.app.services.governance.connections.lifecycle.commands import update_connection
from branespace.data_layer.common.transactions.connections import ConnectionOwner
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

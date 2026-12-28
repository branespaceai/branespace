"""The initial disclosure refreshes submitted content after local launch custody."""

import os
import unittest
from contextlib import ExitStack
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.agent_worker import session as worker_session
from branespace.app.services.agents.conversations.messages.content import MessageContentReader
from branespace.app.services.agents.runs.function_tools.execution import coordinator
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnState
from branespace.kernel.domain.substrate.message_content import MESSAGE_CONTENT_SCHEMA_ID
from branespace.kernel.domain.substrate.objects import ObjectId, ObjectNotFoundError
from tests.integration.agents.function_tools.storage import test_launch


class InitialInputContract:
    def setup_input(self, case_type):
        self.fixture = case_type()
        self.fixture.addCleanup = self.enterContext(ExitStack()).callback
        self.fixture.setUp()

    def _remove_input(self, *, replacement=False):
        fixture = self.fixture
        with fixture.reopen().session() as storage, storage.transaction() as scope:
            storage.structured_content.remove_references(
                brane_id=fixture.turn.submitted_message_id,
                scope=scope,
            )
            if replacement:
                stored = storage.structured_content.publish(
                    brane_id=fixture.turn.submitted_message_id,
                    schema_id=MESSAGE_CONTENT_SCHEMA_ID,
                    content=b'{"fixture":"different-submission"}',
                    scope=scope,
                )
                self.assertNotEqual(
                    stored.object_id.value, fixture.turn.submitted_content_object_id
                )
        with fixture.reopen().session(readonly=True) as reader, reader.read_snapshot():  # noqa: SIM117 - Admission/cleanup errors cannot satisfy the assertion.
            with self.assertRaises(ObjectNotFoundError):
                MessageContentReader(
                    reader.structured_content, fixture.turn.submitted_message_id
                ).get_bounded(
                    ObjectId(fixture.turn.submitted_content_object_id),
                    max_bytes=65536,
                )

    def _assert_refused(self, custody):
        with patch.object(
            worker_session,
            "_send_semantic_start",
            wraps=worker_session._send_semantic_start,
        ) as semantic:
            result = coordinator.execute_function_tool_cli_launch(custody)
        semantic.assert_not_called()
        self.assertEqual(result.state, "outcome_unknown")
        self.assertIsNone(result.terminalization)
        self.assertEqual(self.fixture.source.requests(), [])
        self.assertTrue(custody._closed)
        with self.fixture.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.list_moves_for_run(result.run_id), ())

    def _launch_after_initialization(self, custody, callback):
        original = coordinator._callbacks
        order = []

        def initialized(*args, **kwargs):
            result = original(*args, **kwargs)
            order.append("initialized")
            return result

        def ready(_control):
            self.assertEqual(order, ["initialized"])
            callback()
            order.append("hook_returned")

        with (
            patch.object(coordinator, "_callbacks", initialized),
            patch.object(
                worker_session,
                "_send_semantic_start",
                wraps=worker_session._send_semantic_start,
            ) as semantic,
        ):
            result = coordinator.execute_function_tool_cli_launch(
                custody,
                live_control_ready=ready,
            )
        self.assertEqual(order, ["initialized", "hook_returned"])
        return result, semantic

    def _assert_no_disclosure(self, custody, result, semantic):
        semantic.assert_not_called()
        self.assertNotEqual(result.state, "succeeded")
        self.assertEqual(self.fixture.source.requests(), [])
        self.assertTrue(custody._closed)
        with self.fixture.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.list_moves_for_run(result.run_id), ())

    def test_input_removed_after_confirmation_stops_before_disclosure(self):
        from branespace.app.services.agents.runs.function_tools.preparation import owner

        initialize = owner._consume_approved_challenge_and_initialize_sequential_agent_session
        confirmed = []

        def remove_after_confirmation(**values):
            result = initialize(**values)
            self.assertEqual(result.state, "initialized")
            confirmed.append(result.custody._function_tool_readback[2])
            self._remove_input()
            return result

        with patch.object(
            owner,
            "_consume_approved_challenge_and_initialize_sequential_agent_session",
            remove_after_confirmation,
        ):
            custody = self.fixture.consume()
        self.assertEqual(len(confirmed), 1)
        self.assertIs(custody._turn, confirmed[0])
        self._assert_refused(custody)

    def test_missing_input_after_consumption_stops_before_disclosure(self):
        custody = self.fixture.consume()
        self._remove_input()
        self._assert_refused(custody)

    def test_late_cancellation_stops_before_initial_disclosure(self):
        fixture = self.fixture
        custody = fixture.consume()

        def cancel():
            result = fixture.sessions.cancel_turn(
                session_id=fixture.turn.conversation_id,
                turn_id=fixture.turn.turn_id,
                command_origin="local.cli",
                authority_scope=f"app_home:{fixture.home}",
                idempotency_key=str(uuid4()),
            )
            self.assertEqual(result.turn.state, AgentSessionTurnState.CANCELLATION_REQUESTED.value)

        result, semantic = self._launch_after_initialization(custody, cancel)
        self._assert_no_disclosure(custody, result, semantic)

    def test_late_input_removal_stops_before_initial_disclosure(self):
        custody = self.fixture.consume()
        result, semantic = self._launch_after_initialization(custody, self._remove_input)
        self._assert_no_disclosure(custody, result, semantic)


class SQLiteInitialInputTests(InitialInputContract, unittest.TestCase):
    def setUp(self):
        self.setup_input(test_launch.SQLiteLaunchTests)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLInitialInputTests(InitialInputContract, unittest.TestCase):
    def setUp(self):
        self.setup_input(test_launch.PostgreSQLLaunchTests)


@unittest.skipUnless(os.environ.get("BRANESPACE_TEST_MYSQL_FIXTURE"), "disposable MySQL required")
class MySQLInitialInputTests(InitialInputContract, unittest.TestCase):
    def setUp(self):
        self.setup_input(test_launch.MySQLLaunchTests)


@unittest.skipUnless(os.environ.get("BRANESPACE_TEST_ORACLE_FIXTURE"), "disposable Oracle required")
class OracleInitialInputTests(InitialInputContract, unittest.TestCase):
    def setUp(self):
        self.setup_input(test_launch.OracleLaunchTests)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_SQLSERVER_FIXTURE"), "disposable SQLServer required"
)
class SQLServerInitialInputTests(InitialInputContract, unittest.TestCase):
    def setUp(self):
        self.setup_input(test_launch.SQLServerLaunchTests)

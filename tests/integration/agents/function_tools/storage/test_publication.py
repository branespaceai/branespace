"""Actual foreground Run through durable private conversation publication."""

import json
import os
import unittest
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.conversations.messages.content import MessageContentReader
from branespace.app.services.agents.runs.function_tools.execution.coordinator import (
    execute_function_tool_cli_launch,
)
from branespace.app.services.agents.runs.function_tools.execution.host_session import (
    FunctionToolWorkerHostSession,
)
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionError,
)
from branespace.app.services.agents.sessions.lifecycle import completion
from branespace.app.services.agents.sessions.projections.activity import AgentSessionActivityHub
from branespace.app.services.agents.sessions.projections.provider_failures import (
    AgentSessionProviderFailureCodeReader,
)
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
    AgentSessionTurnState,
)
from branespace.kernel.domain.substrate.message_content import message_content_payload_from_bytes
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.integration.agents.function_tool_approval.review import test_cli_review as cli_review
from tests.integration.agents.function_tool_approval.worker.test_remote_worker import FINAL
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.storage.test_currentness import SelectedWorkerFixture
from tests.integration.agents.function_tools.storage.test_launch import SelectedLaunchContract


class SelectedPublicationContract(SelectedWorkerFixture):
    consume = SelectedLaunchContract.consume
    setup_worker = SelectedLaunchContract.setup_worker
    terminal = cli_review.FunctionToolCliReviewTests.terminal

    def completed_run(self):
        custody = self.consume()
        claimed, history = custody._turn, custody._prepared.computer._storage_history
        result = execute_function_tool_cli_launch(custody)
        self.assertEqual(result.state, "succeeded", result.reason_code)
        return dict(
            claimed=claimed,
            generation_id=claimed.claimed_generation_id,
            response_payload=result.response,
            agent_run_invocation_id=claimed.agent_run_invocation_id,
            expected_history=history,
        )

    def read_turn(self, turn_id):
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            return storage.function_tool_turns.by_id(turn_id).turn

    def completed_events(self):
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            return storage.events.list_events_by_type(
                event_types=(AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,), limit=2
            )

    def test_public_turn_execution_publishes_one_selected_conversation_answer(self):
        custody = self.consume()
        hub = AgentSessionActivityHub()
        publisher = hub.answer_snapshot_publisher_for(
            session_id=custody._turn.conversation_id, turn_id=custody._turn.turn_id
        )
        terminal = execute_function_tool_cli_turn(custody, answer_snapshot_publisher=publisher)
        self.assertIs(terminal.state, AgentSessionTurnState.COMPLETED)
        self.assertIsNotNone(terminal.output_message_id)
        self.assertIsNotNone(terminal.output_content_object_id)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            rows = storage.function_tool_turns.by_id(terminal.turn_id)
            self.assertEqual(rows.turn, terminal)
            self.assertIsNotNone(storage.branes.get_brane(terminal.output_message_id))
            content = message_content_payload_from_bytes(
                MessageContentReader(storage.structured_content, terminal.output_message_id).get(
                    ObjectId(terminal.output_content_object_id)
                )
            )
        self.assertEqual(len(self.source.requests()), 1)
        self.assertEqual(len(self.completed_events()), 1)
        expected = json.loads(self.source.control.read_text())["assistant_text"]
        self.assertEqual([block["text"] for block in content["blocks"]], [expected])
        (snapshot,) = hub.snapshot(session_id=terminal.conversation_id, after_by_turn={})
        self.assertEqual(snapshot.kind, "output_text_snapshot")
        self.assertEqual(tuple(snapshot.payload["text_blocks"]), (expected,))

    def run_after_one_tool(self, reply):
        custody = self.consume()
        original = FunctionToolWorkerHostSession.invoke_bound_tool_model_inference
        self.displays = []
        calls = []

        def model(host, **values):
            if not calls:
                alias = host._callbacks._custody.worker_definitions()[0].definition.payload[
                    "tool_alias"
                ]
                response = {
                    "schema_version": 1,
                    "response_kind": "tool_proposal",
                    "proposal": {
                        "tool_alias": alias,
                        "arguments_json": '{"document_id":"approved-document"}',
                    },
                }
            else:
                response = reply
            calls.append(response)
            self.source.control.write_text(json.dumps(response))
            return original(host, **values)

        with (
            patch.object(FunctionToolWorkerHostSession, "invoke_bound_tool_model_inference", model),
            self.terminal(True),
        ):
            terminal = execute_function_tool_cli_turn(custody)
        self.assertEqual(len(self.displays), 1)
        self.assertEqual(len(self.source.requests()), 2)
        return terminal

    def test_failed_model_after_completed_tool_reports_only_its_linked_provider_code(self):
        terminal = self.run_after_one_tool("unavailable")
        turn = self.sessions.get_turn(session_id=terminal.conversation_id, turn_id=terminal.turn_id)
        reader = AgentSessionProviderFailureCodeReader(storage_provider=self.reopen())
        self.assertEqual(reader(turn), "provider_unavailable")
        for field in (
            "turn_id",
            "session_id",
            "run_id",
            "agent_run_invocation_id",
            "move_id",
            "execution_profile",
        ):
            with self.subTest(field=field):
                self.assertIsNone(reader(replace(turn, **{field: str(uuid4())})))
        self.assertIsNone(reader(replace(turn, state="outcome_unknown")))
        self.assertIsNone(reader(replace(turn, revision=turn.revision + 1)))
        self.assertIsNone(
            reader(replace(turn, selection=replace(turn.selection, preset_revision="changed")))
        )

    def test_known_model_failure_closes_turn_without_an_answer(self):
        self.source.control.write_text(json.dumps(FINAL | {"unexpected": "invalid result"}))
        terminal = execute_function_tool_cli_turn(self.consume())
        self.assertIs(terminal.state, AgentSessionTurnState.FAILED)
        self.assertEqual(self.read_turn(terminal.turn_id), terminal)
        self.assertIsNone(terminal.output_message_id)
        self.assertEqual(self.completed_events(), ())
        self.assertEqual(len(self.source.requests()), 1)

    def test_lost_publication_acknowledgement_reads_back_once_without_replay(self):
        owner = completion.sequential_turn_session
        lost = []

        @contextmanager
        def lose(**values):
            with owner(**values) as context:
                yield context
                terminal = context.turns.get(values["claimed"].turn_id)
            if not values.get("readonly") and terminal.state is AgentSessionTurnState.COMPLETED:
                lost.append(terminal)
                raise TransactionCommitOutcomeUnknownError(
                    "synthetic publication acknowledgement loss"
                )

        # Keep the real provider, transaction, publication and commit.
        @contextmanager
        def wrapped(provider, **values):
            with lose(provider=provider, **values) as context:
                yield context

        with patch.object(completion, "sequential_turn_session", wrapped):
            terminal = execute_function_tool_cli_turn(self.consume())
        self.assertEqual(lost, [terminal])
        self.assertIs(terminal.state, AgentSessionTurnState.COMPLETED)
        self.assertEqual(len(self.completed_events()), 1)
        self.assertEqual(len(self.source.requests()), 1)

    def assert_refused(self, values):
        with (
            patch(
                "branespace.app.services.agents.sessions.personal.sequential_completion."
                "prepare_text_blocks_content"
            ) as stored,
            self.assertRaises(AgentSessionError),
        ):
            self.sessions.complete_sequential_turn(**values)
        stored.assert_not_called()
        self.assertEqual(self.completed_events(), ())
        self.assertIs(self.read_turn(self.turn.turn_id).state, AgentSessionTurnState.RUNNING)

    def test_late_cancellation_wins_before_answer_storage(self):
        values = self.completed_run()
        claimed = values["claimed"]
        self.sessions.cancel_turn(
            session_id=claimed.conversation_id,
            turn_id=claimed.turn_id,
            command_origin="local.cli",
            authority_scope=f"app_home:{self.home}",
            idempotency_key=str(uuid4()),
        )
        with patch(
            "branespace.app.services.agents.sessions.personal.sequential_completion."
            "prepare_text_blocks_content"
        ) as stored:
            terminal = self.sessions.complete_sequential_turn(**values)
        stored.assert_not_called()
        self.assertIs(terminal.state, AgentSessionTurnState.CANCELLED)
        self.assertEqual(self.completed_events(), ())
        self.assertEqual(len(self.source.requests()), 1)


class SQLitePublicationTests(SelectedPublicationContract, unittest.TestCase):
    def setUp(self):
        self.setup_worker(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLPublicationTests(SelectedPublicationContract, unittest.TestCase):
    def setUp(self):
        self.setup_worker(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen

    def test_public_turn_execution_publishes_one_selected_conversation_answer(self):
        with patch("sqlite3.connect", side_effect=AssertionError("unexpected SQLite")) as opened:
            super().test_public_turn_execution_publishes_one_selected_conversation_answer()
        opened.assert_not_called()

"""Actual computer worker through selected conversation publication and HTTP readback."""

import json
import os
import shutil
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_sessions import AppAgentSessionEndpoint
from branespace.app.services.agents.runs.function_tools.execution.host_session import (
    FunctionToolWorkerHostSession,
)
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.agents.sessions import AgentSessionService
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnState
from branespace.kernel.domain.extensions.runtime import MoveState, RunState
from tests.integration.agents.function_tool_approval.review import test_cli_review as review
from tests.integration.agents.function_tool_approval.worker import test_remote_worker as tools
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.native_storage import (
    test_cancellation as cancellation,
)
from tests.integration.agents.function_tools.native_storage import test_computer as computer
from tests.integration.agents.function_tools.native_storage import test_image as image
from tests.integration.agents.function_tools.storage.test_currentness import SelectedWorkerFixture
from tests.integration.agents.function_tools.storage.test_launch import SelectedLaunchContract
from tests.integration.agents.sessions.http_session_fixtures import AUTHORIZATION, PATH, route_app
from tests.support.plugins.catalog import CORE_PLUGIN_SOURCE_ROOT


class SelectedComputerPublicationContract(SelectedWorkerFixture):
    consume = SelectedLaunchContract.consume
    prepare_context = computer.SelectedComputerWorkerContract.prepare_context
    assert_unsettled = computer.SelectedComputerWorkerContract.assert_unsettled
    terminal = review.FunctionToolCliReviewTests.terminal
    request_turn_cancellation = cancellation.SelectedCancellationContract.request_turn_cancellation
    cancel_once = cancellation.SelectedCancellationContract.cancel_once
    run_cancellation = cancellation.SelectedCancellationContract.run_cancellation

    def setup_computer(self, setup):
        if "cancelled_turn" in self._testMethodName:
            return cancellation.SelectedCancellationContract.setup_cancellation(self, setup)
        if "image_after_computer" in self._testMethodName:
            source = computer.WORKER[: computer.WORKER.index("    return")]
            source += image.WORKER.partition("def handle(request, context):\n")[2]
            with patch.object(image, "WORKER", source):
                image.SelectedImageContract.setup_image(self, setup)
            self.gates = computer.ComputerExecutionProcessGates()
            self.addCleanup(self.gates.finish_shutdown, timeout_seconds=1)
            self.addCleanup(self.gates.begin_shutdown)
            return
        source = computer.WORKER
        typed_tool = "typed_tool_after_computer" in self._testMethodName
        if typed_tool or "model_after_computer" in self._testMethodName:
            from tests.integration.models.context.agent_fixture import (
                with_context_install,
                with_context_profile,
            )

            profile = computer.test_preparation
            self.enterContext(
                patch.object(
                    profile.FunctionToolProfilePreparationTests,
                    "harness",
                    with_context_profile(profile.FunctionToolProfilePreparationTests.harness),
                )
            )
            self.enterContext(
                patch.object(
                    profile.options_fixture,
                    "_install",
                    with_context_install(
                        profile.options_fixture._install, expand_tool_result=False
                    ),
                )
            )
            selection = (
                "    result_handles = context.settled_result_context(\n"
                "        role='computer_execution', operation_ordinal=1)\n"
            )
            if typed_tool:
                imports, _, body = tools.WORKER_SOURCE.partition("def handle(request, context):\n")
                body = body.replace("*base), generation=", "*base, *result_handles), generation=")
                source = imports + source[: source.index("    return")] + selection + body
            else:
                source = source.replace(
                    "    return",
                    selection + "    base = context.seal_base_blocks(tuple(request['goal']))\n"
                    "    context.invoke_bound_tool_model_inference(\n"
                    "        layout=(*context.conversation_history_handles, *base, *result_handles), "
                    "generation={}, transcript=None)\n"
                    "    return",
                    1,
                )
        with patch.object(computer, "WORKER", source):
            computer.SelectedComputerWorkerContract.setup_computer(self, setup)

    def execute(self):
        return execute_function_tool_cli_turn(self.consume(), computer_process_gates=self.gates)

    def reader(self):
        root = self.home / "computer-conversation-read-catalog"
        for name in ("core.conversations", "core.artifacts"):
            shutil.copytree(CORE_PLUGIN_SOURCE_ROOT / name, root / name)
        self.service = AgentSessionService(
            app_home=self.home,
            plugin_source_roots=(self.root, root),
            storage_provider=self.reopen(),
        )

    def assert_published(self, turn, *, model_calls=0, tool=False, output="Computer checked."):
        self.assertIs(turn.state, AgentSessionTurnState.COMPLETED)
        self.assertEqual(self.source.computer_calls.read_text(), "computer.execute called\n")
        self.assertEqual(len(self.source.requests()), model_calls)
        self.reader()
        view = self.service.get_turn(session_id=turn.conversation_id, turn_id=turn.turn_id)
        self.assertEqual(view.output_text_blocks, (output,))
        self.assertEqual(view.output_artifacts, ())
        endpoint = AppAgentSessionEndpoint(service=self.service, worker=None)
        with TestClient(route_app(endpoint)) as client:
            response = client.get(
                f"{PATH}/{turn.conversation_id}/turns/{turn.turn_id}", headers=AUTHORIZATION
            )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn(output, response.text)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(turn.run_id).state, RunState.COMPLETED)
            moves = reader.runtime.list_moves_for_run(turn.run_id)
            self.assertEqual(len(moves), 1 + model_calls + int(tool))
            self.assertTrue(all(move.state is MoveState.COMPLETED for move in moves))
            self.assertEqual(moves[0].move_type, "agent.run.computer_execution.v1")
            self.assertEqual(
                reader.computer_quarantine.list_quarantining_physical_resource_lock_ids(), ()
            )
        proof = self.inspect(turn)
        self.assertEqual(proof["classification"], "completed", proof)
        self.assertEqual(proof["record"]["move_count"], len(moves))

    def inspect(self, turn, **values):
        return inspect_function_tool_run(
            home=self.home, storage_provider=self.reopen(), job_id=turn.job_id, **values
        )

    def test_computer_publication_retains_its_captured_provider(self):
        custody = self.consume()
        write = RunStorage.write
        observed = []

        @contextmanager
        def observe_write(storage, operation):
            observed.append((storage.provider, operation))
            with write(storage, operation) as phase:
                yield phase

        with patch.object(RunStorage, "write", observe_write):
            turn = execute_function_tool_cli_turn(custody, computer_process_gates=self.gates)
        self.assertIn((self.provider, "move.intent"), observed)
        self.assertIn((self.provider, "move.terminal"), observed)
        self.assertTrue(all(provider is self.provider for provider, _ in observed))
        self.assert_published(turn)

    def test_computer_run_publishes_its_answer_through_selected_storage(self):
        self.assert_published(self.execute())

    def test_model_after_computer_preserves_exact_delegation_revision(self):
        self.assert_published(self.execute(), model_calls=1)
        request = self.source.requests()[0]
        self.assertEqual(request["tool_exchange"], [])
        exchange = json.loads(request["input"][-1]["text"])["tool_exchange"]
        proposal, result = exchange
        self.assertEqual(proposal["tool_alias"], "computer_execution")
        self.assertEqual(proposal["model_call_id"], result["settled_move_id"])
        self.assertEqual(result["result"]["response"]["outcome"], "cancelled")

    def test_image_after_computer_uses_advanced_revision_and_publishes_private_bytes(self):
        turn = self.execute()
        self.assertIs(turn.state, AgentSessionTurnState.COMPLETED)
        self.assertEqual(self.source.computer_calls.read_text(), "computer.execute called\n")
        self.assertEqual(self.source.native_calls.read_text(), "image.generate called\n")
        self.reader()
        view = self.service.get_turn(session_id=turn.conversation_id, turn_id=turn.turn_id)
        self.assertEqual(view.output_text_blocks, ("Image ready.",))
        (artifact,) = view.output_artifacts
        endpoint = AppAgentSessionEndpoint(service=self.service, worker=None)
        path = f"{PATH}/{turn.conversation_id}/turns/{turn.turn_id}/artifacts/{artifact.artifact_version_id}/content"
        with TestClient(route_app(endpoint)) as client:
            response = client.get(path, headers=AUTHORIZATION)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.content, self.image)
        proof = self.inspect(turn)
        self.assertEqual(proof["classification"], "completed", proof)
        self.assertEqual(proof["record"]["move_count"], 2)

    def test_cancelled_turn_keeps_known_computer_outcome_without_publishing_answer(self):
        with patch.object(
            cancellation, "execute_function_tool_cli_launch", execute_function_tool_cli_turn
        ):
            turn, result = self.run_cancellation()
        self.assertEqual(result.state, "revoked")
        self.assertEqual(len(self.signals), 1)
        self.assert_unpublished(turn, AgentSessionTurnState.CANCELLED)
        self.assertEqual(self.inspect(turn)["classification"], "cancelled")
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(turn.run_id).state, RunState.CANCELLED)
            (move,) = reader.runtime.list_moves_for_run(turn.run_id)
            self.assertIs(move.state, MoveState.COMPLETED)
            self.assertEqual(
                reader.computer_quarantine.list_quarantining_physical_resource_lock_ids(), ()
            )

    def test_typed_tool_after_computer_retains_its_source_model_proof(self):
        infer = FunctionToolWorkerHostSession.invoke_bound_tool_model_inference
        replies, self.displays = [], []

        def respond(host, **values):
            if not replies:
                definition = host._callbacks._definitions[0].definition
                payload = {
                    "schema_version": 1,
                    "response_kind": "tool_proposal",
                    "proposal": {
                        "tool_alias": definition.payload["tool_alias"],
                        "arguments_json": '{"document_id":"approved-document"}',
                    },
                }
            else:
                payload = tools.FINAL
            replies.append(payload)
            self.source.control.write_text(json.dumps(payload))
            return infer(host, **values)

        with (
            patch.object(
                FunctionToolWorkerHostSession, "invoke_bound_tool_model_inference", respond
            ),
            self.terminal(True),
        ):
            turn = self.execute()
        self.assertEqual(len(replies), 2)
        self.assertEqual(len(self.displays), 1)
        self.assert_published(turn, model_calls=2, tool=True, output=tools.FINAL["assistant_text"])
        first, second = self.source.requests()
        self.assertEqual(first["tool_exchange"], [])
        self.assertTrue(second["tool_exchange"])
        self.assertTrue(
            all(entry["tool_alias"] != "computer_execution" for entry in second["tool_exchange"])
        )
        self.assertEqual(first["input"][-1], second["input"][-1])
        self.assertEqual(
            json.loads(second["input"][-1]["text"])["tool_exchange"][-1]["tool_alias"],
            "computer_execution",
        )
        proof = self.inspect(turn, after_sequence=2, page_limit=1)
        self.assertEqual(proof["record"]["known_attempt_count"], 1)
        self.assertEqual(
            proof["record"]["moves"]["items"][0]["move_type"], "agent.run.tool_invocation.v1"
        )

    def test_operation_approval_is_consumed_before_conversation_publication(self):
        self.operation_approval = True
        with patch.object(
            computer.LocalSequentialComputerOperationApprovalPresenter, "present", return_value=True
        ) as presenter:
            turn = self.execute()
        presenter.assert_called_once()
        self.assert_published(turn)

    def test_run_remains_inspectable_while_computer_approval_is_pending(self):
        self.operation_approval = True
        observed = []

        def review_pending(_presenter, packet):
            observed.append(
                inspect_function_tool_run(
                    home=self.home,
                    storage_provider=self.reopen(),
                    job_id=packet.plan.payload["job_id"],
                )
            )
            return True

        with patch.object(
            computer.LocalSequentialComputerOperationApprovalPresenter, "present", review_pending
        ):
            turn = self.execute()
        self.assertEqual(len(observed), 1)
        self.assertEqual(observed[0]["classification"], "running", observed[0])
        self.assert_published(turn)

    def assert_unpublished(self, turn, state, *, calls=True):
        self.assertIs(turn.state, state)
        if calls:
            self.assertEqual(self.source.computer_calls.read_text(), "computer.execute called\n")
        else:
            self.assertFalse(self.source.computer_calls.exists())
        self.reader()
        view = self.service.get_turn(session_id=turn.conversation_id, turn_id=turn.turn_id)
        self.assertEqual(view.output_text_blocks, ())
        self.assertIsNone(view.output_message_id)

    def test_operation_approval_denial_is_known_without_effect_or_answer(self):
        self.operation_approval = True
        with patch.object(
            computer.LocalSequentialComputerOperationApprovalPresenter,
            "present",
            return_value=False,
        ) as presenter:
            turn = self.execute()
        presenter.assert_called_once()
        self.assert_unpublished(turn, AgentSessionTurnState.FAILED, calls=False)
        self.assertEqual(self.inspect(turn)["classification"], "failed")

    def test_unknown_provider_effect_retains_quarantine_without_answer_or_retry(self):
        turn = self.execute()
        self.assert_unpublished(turn, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assert_unsettled(turn)
        self.assertEqual(self.inspect(turn)["classification"], "outcome_unknown")

    def lose_acknowledgement(self, event_type):
        return computer.SelectedComputerWorkerContract.launch_with_lost_acknowledgement(
            self,
            event_type,
            launch=self.execute,
        )

    def test_lost_intent_acknowledgement_cannot_publish_or_dispatch(self):
        turn = self.lose_acknowledgement(computer.INTENT)
        self.assert_unpublished(turn, AgentSessionTurnState.OUTCOME_UNKNOWN, calls=False)
        self.assert_unsettled(turn)

    def test_lost_terminal_acknowledgement_does_not_replay_completed_effect(self):
        turn = self.lose_acknowledgement(computer.TERMINAL)
        self.assert_unpublished(turn, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assert_unsettled(turn, terminal=True)

    def test_duplicate_computer_terminal_before_visible_page_invalidates_completion(self):
        turn = self.execute()
        self.assertIs(turn.state, AgentSessionTurnState.COMPLETED)
        with self.reopen().session() as writer, writer.transaction():
            (move,) = writer.runtime.list_moves_for_run(turn.run_id)
            event = writer.events.list_events_by_type(
                event_types=(computer.TERMINAL,), move_id=move.id, limit=1
            )[0]
            writer.events.append(
                event_type=event.event_type,
                source=event.source,
                actor_id=event.actor_id,
                payload=event.payload,
            )
        proof = self.inspect(turn, after_sequence=1, page_limit=1)
        self.assertEqual(proof["classification"], "structural_invalid")
        self.assertIsNone(proof["record"])

    def test_missing_operation_or_retained_old_reservation_cannot_prove_completion(self):
        turn = self.execute()
        self.assertIs(turn.state, AgentSessionTurnState.COMPLETED)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            operations = type(reader.sequential_computer_operations)
            (move,) = reader.runtime.list_moves_for_run(turn.run_id)
            intent = reader.events.list_events_by_type(
                event_types=(computer.INTENT,), move_id=move.id, limit=1
            )[0]
            operation = reader.sequential_computer_operations.get_operation(
                intent.payload["operation_id"]
            )
        reservation = SimpleNamespace(
            operation_schema_id=operation.payload["schema_id"],
            operation_id=operation.payload["operation_id"],
        )
        for method, value in (
            ("get_operation", None),
            ("get_physical_resource_reservation", reservation),
        ):
            with self.subTest(method=method), patch.object(operations, method, return_value=value):
                proof = self.inspect(turn)
            self.assertEqual(proof["classification"], "structural_invalid")
            self.assertIsNone(proof["record"])
        reservation.operation_id = str(uuid4())
        with patch.object(
            operations, "get_physical_resource_reservation", return_value=reservation
        ):
            # A later operation on the resource cannot erase the old known result.
            self.assertEqual(self.inspect(turn)["classification"], "completed")
        self.assertEqual(self.source.computer_calls.read_text(), "computer.execute called\n")


class SQLiteComputerPublicationTests(SelectedComputerPublicationContract, unittest.TestCase):
    def setUp(self):
        self.setup_computer(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLComputerPublicationTests(SelectedComputerPublicationContract, unittest.TestCase):
    def setUp(self):
        self.setup_computer(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen

    def test_foreign_pending_approval_cannot_supply_selected_running_proof(self):
        self.operation_approval = True
        observed = []

        def review_pending(_presenter, packet):
            self.assertFalse(self.source.computer_calls.exists())
            with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
                approvals = type(reader.sequential_computer_approvals)
                approval = reader.sequential_computer_approvals.get_by_id(
                    packet.plan.payload["approval_id"]
                )
            for field, value in (
                ("callback_ordinal", approval.payload["callback_ordinal"] + 1),
                (
                    "expected_delegation_revision",
                    approval.payload["expected_delegation_revision"] + 1,
                ),
                (
                    "prospective_allowance_ordinal",
                    approval.payload["prospective_allowance_ordinal"] + 1,
                ),
                ("invocation_id", str(uuid4())),
                ("job_id", str(uuid4())),
            ):
                invalid = type(approval)({**approval.payload, field: value})
                with patch.object(approvals, "get_nonterminal_for_run", return_value=invalid):
                    proof = inspect_function_tool_run(
                        home=self.home,
                        storage_provider=self.reopen(),
                        job_id=packet.plan.payload["job_id"],
                    )
                observed.append((field, proof))
            return True

        with patch.object(
            computer.LocalSequentialComputerOperationApprovalPresenter, "present", review_pending
        ):
            turn = self.execute()
        self.assertEqual(len(observed), 5)
        for field, proof in observed:
            with self.subTest(field=field):
                self.assertEqual(proof["classification"], "structural_invalid", proof)
                self.assertIsNone(proof["record"])
        self.assert_published(turn)


if __name__ == "__main__":
    unittest.main()

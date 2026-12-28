"""Actual computer worker through selected conversation publication and HTTP readback."""

import json
import os
import shutil
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_sessions import AppAgentSessionEndpoint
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

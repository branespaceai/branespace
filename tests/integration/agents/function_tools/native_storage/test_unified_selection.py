"""Selected unified catalogue through a real worker and the existing native owner."""

import os
import unittest
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.execution.host_session import (
    FunctionToolWorkerHostSession,
)
from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from branespace.app.services.agents.tools.unified_execution.custody import RunOperationCustody
from branespace.app.services.computer_executions.custody.gates import ComputerExecutionProcessGates
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnState
from branespace.kernel.domain.extensions.runtime import MoveState, RunState
from branespace.kernel.domain.tools.agent.authority.scopes import UNIFIED_FUNCTION_TOOLS_PROFILE
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.native_storage.test_instruction_profiles import (
    SelectedInstructionContract,
)
from tests.integration.agents.function_tools.native_storage.test_web_search import (
    SelectedWebSearchContract,
)
from tests.integration.agents.function_tools.storage.test_currentness import SelectedWorkerFixture
from tests.integration.agents.function_tools.storage.test_launch import SelectedLaunchContract
from tests.integration.agents.function_tools.unified.test_worker import WORKER


class SelectedUnifiedContract(SelectedWorkerFixture):
    execution_profile = UNIFIED_FUNCTION_TOOLS_PROFILE
    worker_source = (
        "from branespace.plugin_api.runtime.agent_run_provider_context_v2 import ToolObservation\n"
        + WORKER.replace(
            "        if model.result.operation != 'web.search':",
            "        if type(model.result) is ToolObservation:\n"
            "            if model.result.payload['effect_certainty'] != 'no_effect':\n"
            "                raise RuntimeError('unexpected effect evidence')\n"
            "            return {'schema_version': 1, 'output': [{'type': 'text',\n"
            "                'text': 'Native choice rejected without an effect.'}]}\n"
            "        if model.result.operation != 'web.search':",
        )
    )
    consume = SelectedLaunchContract.consume
    setup_instructions = SelectedInstructionContract.setup_instructions
    setup_search = SelectedWebSearchContract.setup_search

    def setup_unified(self, setup):
        self.setup_search(lambda test: test.setup_instructions(setup))
        self.gates = ComputerExecutionProcessGates()
        self.addCleanup(self.gates.finish_shutdown, timeout_seconds=1)
        self.addCleanup(self.gates.begin_shutdown)

    def exercise(self, *, unknown=False, unselected=False):
        custody = self.consume()
        responses = [
            {
                "schema_version": 2,
                "response_kind": "tool_proposal",
                "proposal": {
                    "tool_alias": "operation_0002" if unselected else "operation_0003",
                    "arguments_json": '{"query":"synthetic weather"}',
                },
            },
            {
                "schema_version": 2,
                "response_kind": "assistant",
                "assistant_text": "Synthetic task complete",
                "stop_reason": "complete",
            },
        ]
        model = FunctionToolWorkerHostSession.invoke_bound_instruction_tool_model_inference
        stage = RunOperationCustody.stage_result
        prefixes = []

        def infer(host, **values):
            self.source.set_response(responses.pop(0))
            return model(host, **values)

        def retain(owner, **values):
            prefixes.append(tuple(move.id for move in values["completed_prefix"]))
            return stage(owner, **values)

        with (
            patch.object(
                FunctionToolWorkerHostSession,
                "invoke_bound_instruction_tool_model_inference",
                infer,
            ),
            patch.object(RunOperationCustody, "stage_result", retain),
        ):
            turn = execute_function_tool_cli_turn(custody, computer_process_gates=self.gates)
        requests = self.source.requests()
        self.assertEqual(len(requests), 1 if unknown or unselected else 2)
        aliases = [definition["tool_alias"] for definition in requests[0]["tool_definitions"]]
        self.assertIn("operation_0003", aliases)
        self.assertIn("tool_0001", aliases)
        self.assertNotIn("operation_0002", aliases)
        self.assertEqual(requests[0]["tool_exchange"], [])
        self.assertFalse(self.source.computer_calls.exists())
        if unselected:
            self.assertIs(turn.state, AgentSessionTurnState.COMPLETED, turn.reason)
            self.assertFalse(self.source.native_calls.exists())
            self.assertEqual(prefixes, [])
        else:
            self.assertEqual(self.source.native_calls.read_text(), "web.search called\n")
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.turns.get(turn.turn_id), turn)
            run = reader.runtime.get_run(turn.run_id)
            moves = reader.runtime.list_moves_for_run(turn.run_id)
            if unselected:
                self.assertIs(run.state, RunState.COMPLETED)
                self.assertEqual(len(moves), 1)
                self.assertIs(moves[0].state, MoveState.COMPLETED)
            elif unknown:
                self.assertIs(turn.state, AgentSessionTurnState.OUTCOME_UNKNOWN, turn.reason)
                self.assertIs(run.state, RunState.RUNNING)
                self.assertEqual(len(moves), 2)
                self.assertIs(moves[0].state, MoveState.COMPLETED)
                self.assertIs(moves[1].state, MoveState.RUNNING)
                self.assertEqual(prefixes, [])
            elif not unselected:
                self.assertIs(turn.state, AgentSessionTurnState.COMPLETED, turn.reason)
                self.assertIs(run.state, RunState.COMPLETED)
                self.assertEqual(
                    [move.move_type for move in moves],
                    [
                        "agent.run.model_inference.v1",
                        "agent.run.web_search.v1",
                        "agent.run.model_inference.v1",
                    ],
                )
                self.assertTrue(all(move.state is MoveState.COMPLETED for move in moves))
                self.assertEqual(prefixes, [tuple(move.id for move in moves[:2])])
        if not unknown and not unselected:
            self.assertEqual(requests[0]["tool_definitions"], requests[1]["tool_definitions"])
            exchange = requests[1]["tool_exchange"]
            self.assertEqual([entry["kind"] for entry in exchange], ["proposal", "success"])
            self.assertEqual(exchange[0]["model_call_id"], exchange[1]["model_call_id"])
            self.assertIn("Synthetic native answer", exchange[1]["canonical_json_content"])
            self.assertNotIn("Synthetic native answer", requests[1]["instructions"])
            inspected = inspect_function_tool_run(
                home=self.home, job_id=turn.job_id, storage_provider=self.reopen()
            )
            self.assertEqual(inspected["classification"], "completed", inspected)
            view = self.sessions.get_turn(session_id=turn.conversation_id, turn_id=turn.turn_id)
            self.assertEqual(view.output_text_blocks, ("Synthetic task complete",))
        self.assertNotIn("Synthetic native answer", repr(self.events()))
        if unselected:
            view = self.sessions.get_turn(session_id=turn.conversation_id, turn_id=turn.turn_id)
            self.assertEqual(
                view.output_text_blocks, ("Native choice rejected without an effect.",)
            )
        with self.assertRaises(RuntimeError):
            execute_function_tool_cli_turn(custody, computer_process_gates=self.gates)
        self.assertEqual(len(self.source.requests()), len(requests))

    def test_model_proposal_uses_selected_native_owner_and_correlated_result(self):
        self.exercise()

    def test_unknown_provider_does_not_disclose_success_or_repeat_effect(self):
        self.exercise(unknown=True)

    def test_unselected_native_alias_grants_no_effect_authority(self):
        self.exercise(unselected=True)


class SQLiteUnifiedSelectionTests(SelectedUnifiedContract, unittest.TestCase):
    def setUp(self):
        self.setup_unified(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLUnifiedSelectionTests(SelectedUnifiedContract, unittest.TestCase):
    def setUp(self):
        self.setup_unified(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen

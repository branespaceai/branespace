"""Actual worker, saved Profile and native owners; model/provider replies are synthetic."""

import unittest
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.execution.host_session import (
    FunctionToolWorkerHostSession,
)
from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.agents.runs.function_tools.inspection.turn_receipts import (
    read_function_tool_turn_receipts,
)
from branespace.app.services.agents.tools.unified_execution.custody import RunOperationCustody
from branespace.app.services.computer_executions.custody.gates import ComputerExecutionProcessGates
from branespace.kernel.domain.tools.agent.authority.scopes import UNIFIED_FUNCTION_TOOLS_PROFILE
from tests.integration.agents.function_tool_approval.worker import test_remote_worker as worker
from tests.integration.agents.function_tool_preparation.coordinators import (
    test_coordinator as coordinator,
)
from tests.integration.agents.function_tool_preparation.coordinators import (
    test_native as native,
)
from tests.integration.agents.function_tool_preparation.profiles import test_preparation as profile
from tests.integration.models.context.agent_fixture import setup_context_worker
from tests.support.substrate.home import sqlite_storage_provider

WORKER = """
from branespace.plugin_api.contracts.model_infer_tools_v1 import ModelAssistantOutput

def handle(request, context):
    base = context.seal_base_blocks(tuple(request['goal']))
    instructions = context.seal_transient_blocks(({
        'type':'text', 'text':'Use the selected native search for this synthetic weather question.'},))
    transcript = None
    for _ in range(3):
        model = context.invoke_bound_instruction_tool_model_inference(
            instructions=instructions, layout=(*context.conversation_history_handles, *base),
            generation={}, transcript=transcript)
        transcript = model.transcript
        if type(model.result) is ModelAssistantOutput:
            return {'schema_version':1,'output':[{'type':'text','text':model.result.text}]}
        if model.result.operation != 'web.search':
            raise RuntimeError('unexpected bound operation')
        result = context.search_bound_web(**dict(model.result.arguments))
        if result['answer'] != 'Synthetic native answer':
            raise RuntimeError('native owner did not settle')
    raise RuntimeError('synthetic model did not finish')
"""


class UnifiedWorkerTests(unittest.TestCase):
    def test_model_selects_generic_bound_web_and_receives_only_settled_correlated_result(self):
        self.exercise(unknown=False)

    def test_unknown_native_provider_does_not_release_success_or_continue_model(self):
        self.exercise(unknown=True)

    def exercise(self, *, unknown):
        harness = profile.FunctionToolProfilePreparationTests.harness
        install = profile.FunctionToolProfilePreparationTests.install_native
        fixture = coordinator.FunctionToolCoordinatorTests()
        self.addCleanup(fixture.doCleanups)
        with (
            patch.object(
                profile.FunctionToolProfilePreparationTests,
                "harness",
                lambda obj, **kw: harness(
                    obj, **(kw | {"native": True, "profile": UNIFIED_FUNCTION_TOOLS_PROFILE})
                ),
            ),
            patch.object(
                profile.FunctionToolProfilePreparationTests,
                "install_native",
                lambda obj, h: install(
                    obj,
                    h,
                    handler_source=(
                        "def handler(request, context):\n    raise RuntimeError('synthetic unknown')\n"
                        if unknown
                        else native.HANDLER
                    ),
                ),
            ),
            patch.object(worker, "WORKER_SOURCE", WORKER),
        ):
            setup_context_worker(
                fixture,
                lambda case: case.setUp(public_submission=True),
                expand_tool_result=False,
                context_limit=65_536,
            )
        responses = [
            {
                "schema_version": 2,
                "response_kind": "tool_proposal",
                "proposal": {
                    "tool_alias": "operation_0003",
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
        original = FunctionToolWorkerHostSession.invoke_bound_instruction_tool_model_inference

        def model(host, **values):
            fixture.f.owner.harness.set_response(responses.pop(0))
            return original(host, **values)

        staged_prefixes = []
        stage_result = RunOperationCustody.stage_result

        def stage(custody, **values):
            staged_prefixes.append(
                tuple((move.id, move.move_type) for move in values["completed_prefix"])
            )
            return stage_result(custody, **values)

        gates = ComputerExecutionProcessGates()
        self.addCleanup(gates.finish_shutdown, timeout_seconds=1)
        self.addCleanup(gates.begin_shutdown)
        with (
            patch.object(
                FunctionToolWorkerHostSession,
                "invoke_bound_instruction_tool_model_inference",
                model,
            ),
            patch.object(RunOperationCustody, "stage_result", stage),
        ):
            result, remote_calls = fixture.execute(
                runner=lambda custody: coordinator.execute_function_tool_cli_launch(
                    custody, computer_process_gates=gates
                )
            )
        # The public conversation activity read must retain this native search
        # after custody closes, even though there is no saved-tool receipt.
        for after_sequence in (0, 999999):
            page = read_function_tool_turn_receipts(
                storage_provider=sqlite_storage_provider(fixture.f.owner.harness.home),
                home=fixture.f.owner.harness.home,
                session_id=fixture.f.turn.conversation_id,
                turn_id=fixture.f.turn.turn_id,
                after_sequence=after_sequence,
                page_limit=1,
            )
            self.assertEqual(page["known_attempt_count"], 0)
            self.assertEqual(list(page["items"]), [])
            self.assertEqual(
                [dict(item) for item in page["native_tool_activity"]],
                [
                    {
                        "kind": "web_search",
                        "succeeded": 0 if unknown else 1,
                        "unsuccessful": 0,
                        "unresolved": 1 if unknown else 0,
                    }
                ],
            )
            self.assertNotIn("Synthetic native answer", repr(page))
        if unknown:
            self.assertEqual(result.state, "outcome_unknown", result.reason_code)
            self.assertEqual(len(fixture.f.owner.harness.requests()), 1)
            self.assertEqual(remote_calls, [])
            self.assertEqual(staged_prefixes, [])
            inspected = inspect_function_tool_run(
                storage_provider=sqlite_storage_provider(fixture.f.owner.harness.home),
                home=fixture.f.owner.harness.home,
                job_id=result.job_id,
            )
            self.assertEqual(inspected["record"]["run_state"], "running")
            return
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(remote_calls, [])
        h = fixture.f.owner.harness
        requests = h.requests()
        self.assertEqual(len(requests), 2)
        aliases = [d["tool_alias"] for d in requests[0]["tool_definitions"]]
        self.assertIn("operation_0001", aliases)
        self.assertIn("operation_0002", aliases)
        self.assertIn("operation_0003", aliases)
        self.assertIn("tool_0001", aliases)
        self.assertEqual(requests[0]["tool_definitions"], requests[1]["tool_definitions"])
        self.assertEqual(requests[0]["tool_exchange"], [])
        exchange = requests[1]["tool_exchange"]
        self.assertEqual([item["kind"] for item in exchange], ["proposal", "success"])
        self.assertEqual(exchange[0]["model_call_id"], exchange[1]["model_call_id"])
        self.assertEqual(exchange[0]["tool_alias"], "operation_0003")
        self.assertIn("Synthetic native answer", exchange[1]["canonical_json_content"])
        self.assertNotIn("Synthetic native answer", requests[1]["instructions"])
        self.assertFalse(h.computer_calls.exists())
        observed = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(h.home), home=h.home, job_id=result.job_id
        )
        self.assertEqual(observed["record"]["move_count"], 3)
        self.assertEqual(observed["record"]["run_state"], "completed")
        moves = h.store.list_moves_for_run(observed["record"]["run_id"])
        self.assertEqual(
            [move.move_type for move in moves],
            [
                "agent.run.model_inference.v1",
                "agent.run.web_search.v1",
                "agent.run.model_inference.v1",
            ],
        )
        self.assertEqual(staged_prefixes, [tuple((move.id, move.move_type) for move in moves[:2])])
        self.assertNotIn("Synthetic native answer", repr(h.events.list_events()))

"""Real unified worker and computer custody; all provider effects are synthetic."""

import json
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from branespace.app.runtime.agent_worker import session as worker_session
from branespace.app.services.agents.runs.function_tools.execution.host_session import (
    FunctionToolWorkerHostSession,
)
from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.callback import (
    SequentialComputerDeferredResult,
)
from branespace.app.services.agents.runs.sequential.execution.host.session_contracts import (
    SequentialAgentWorkerHostSessionUnavailable,
)
from branespace.app.services.agents.tools.unified_execution.custody import RunOperationCustody
from branespace.app.services.computer_executions.custody.gates import ComputerExecutionProcessGates
from branespace.kernel.domain.tools.agent.authority.scopes import UNIFIED_FUNCTION_TOOLS_PROFILE
from tests.integration.agents.function_tool_approval.worker import test_remote_worker as worker
from tests.integration.agents.function_tool_preparation.coordinators import (
    test_coordinator as coordinator,
)
from tests.integration.agents.function_tool_preparation.profiles import test_preparation as profile
from tests.support.substrate.home import sqlite_storage_provider

WORKER = """
from branespace.plugin_api.contracts.model_infer_tools_v1 import ModelAssistantOutput

def handle(request, context):
    base = context.seal_base_blocks(tuple(request['goal']))
    instructions = context.seal_transient_blocks(({
        'type':'text', 'text':'Use the admitted synthetic computer operation.'},))
    first = context.invoke_bound_instruction_tool_model_inference(
        instructions=instructions, layout=base, generation={})
    if first.result.operation != 'computer.execute':
        raise RuntimeError('unexpected operation')
    arguments = dict(first.result.arguments)
    arguments['arguments'] = list(arguments['arguments'])
    result = context.execute_bound_computer(request=arguments)
    if result['response']['outcome'] != 'cancelled':
        raise RuntimeError('unexpected synthetic result')
    final = context.invoke_bound_instruction_tool_model_inference(
        instructions=instructions, layout=base, generation={}, transcript=first.transcript)
    if type(final.result) is not ModelAssistantOutput:
        raise RuntimeError('unexpected final')
    return {'schema_version':1,'output':[{'type':'text','text':final.result.text}]}
"""


class UnifiedComputerWorkerTests(unittest.TestCase):
    def test_computer_result_is_released_in_delivery_window_before_model_continuation(self):
        self.exercise()

    def test_revoked_delivery_never_materializes_computer_result_or_continues_model(self):
        self.exercise(revoke_delivery=True)

    def test_owner_currentness_failure_does_not_stage_result_or_replay_effect(self):
        self.exercise(fail_currentness=True)

    def test_failed_enqueue_does_not_acknowledge_result_or_continue_model(self):
        self.exercise(fail_enqueue=True)

    def test_unknown_computer_effect_is_not_materialized_or_replayed(self):
        self.exercise(unknown_provider=True)

    def exercise(
        self,
        *,
        revoke_delivery=False,
        fail_currentness=False,
        fail_enqueue=False,
        unknown_provider=False,
    ):
        harness = profile.FunctionToolProfilePreparationTests.harness
        write_computer = profile._write_computer_plugin

        def computer_provider(root, **kwargs):
            write_computer(root, **kwargs)
            if unknown_provider:
                path = root / "sequential_computer" / "runtime.py"
                path.write_text(
                    path.read_text().replace(
                        "    return ComputerExecutionResponse.from_payload(",
                        "    raise RuntimeError('synthetic unknown after dispatch')\n"
                        "    return ComputerExecutionResponse.from_payload(",
                    )
                )

        fixture = coordinator.FunctionToolCoordinatorTests()
        self.addCleanup(fixture.doCleanups)
        with (
            patch.object(
                profile.FunctionToolProfilePreparationTests,
                "harness",
                lambda obj, **kw: harness(
                    obj, **(kw | {"profile": UNIFIED_FUNCTION_TOOLS_PROFILE})
                ),
            ),
            patch.object(profile, "_write_computer_plugin", computer_provider),
            patch.object(worker, "WORKER_SOURCE", WORKER),
        ):
            fixture.setUp(public_submission=False)
        responses = [
            {
                "schema_version": 2,
                "response_kind": "tool_proposal",
                "proposal": {
                    "tool_alias": "operation_0001",
                    "arguments_json": json.dumps(
                        {
                            "schema_version": 1,
                            "executable": "/bin/printf",
                            "arguments": ["%s", "synthetic computer result"],
                            "cwd": fixture.f.prepared.computer_plan.payload["approved_cwd"],
                        }
                    ),
                },
            },
            {
                "schema_version": 2,
                "response_kind": "assistant",
                "assistant_text": "Synthetic computer task complete",
                "stop_reason": "complete",
            },
        ]
        original = FunctionToolWorkerHostSession.invoke_bound_instruction_tool_model_inference
        hosts = []

        def model(host, **values):
            hosts.append(host)
            fixture.f.owner.harness.set_response(responses.pop(0))
            return original(host, **values)

        staged = []
        stage_result = RunOperationCustody.stage_result
        computer_frames = []
        materializations = []
        invoke_computer = FunctionToolWorkerHostSession.execute_bound_computer
        materialize_computer = SequentialComputerDeferredResult.materialize_for_callback_delivery
        delivery = FunctionToolWorkerHostSession.callback_delivery_window
        send_result = worker_session._send_operation_result
        acknowledge = RunOperationCustody.acknowledge
        acknowledgments = []

        def send(*args, **kwargs):
            if fail_enqueue and args[3].operation == "computer_execution":
                raise OSError("synthetic callback enqueue failure")
            return send_result(*args, **kwargs)

        def ack(custody):
            acknowledgments.append(custody)
            return acknowledge(custody)

        def computer(host, **values):
            result = invoke_computer(host, **values)
            computer_frames.append(result)
            # An early/second release must not consume the owner's one-use custody.
            with self.assertRaises(SequentialAgentWorkerHostSessionUnavailable):
                result.materialize_for_callback_delivery()
            self.assertEqual(materializations, [])
            return result

        def materialize(custody):
            materializations.append(hosts[0]._delivery_active)
            self.assertEqual(hosts[0]._delivery_active[0], "computer_execution")
            if fail_currentness:
                raise RuntimeError("synthetic final owner currentness failure")
            return materialize_computer(custody)

        @contextmanager
        def window(host, **values):
            with delivery(host, **values) as current:
                yield current and not (
                    revoke_delivery and values["operation"] == "computer_execution"
                )

        def stage(custody, **values):
            staged.append((hosts[0]._delivery_active, type(values["result"]).__name__))
            with self.assertRaises(SequentialAgentWorkerHostSessionUnavailable):
                computer_frames[0].materialize_for_callback_delivery()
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
            patch.object(FunctionToolWorkerHostSession, "execute_bound_computer", computer),
            patch.object(FunctionToolWorkerHostSession, "callback_delivery_window", window),
            patch.object(
                SequentialComputerDeferredResult, "materialize_for_callback_delivery", materialize
            ),
            patch.object(RunOperationCustody, "stage_result", stage),
            patch.object(RunOperationCustody, "acknowledge", ack),
            patch.object(worker_session, "_send_operation_result", send),
        ):
            result, calls = fixture.execute(
                runner=lambda custody: coordinator.execute_function_tool_cli_launch(
                    custody, computer_process_gates=gates
                )
            )
        self.assertEqual(calls, [])
        h = fixture.f.owner.harness
        self.assertEqual(h.computer_calls.read_text(), "computer.execute called\n")
        requests = h.requests()
        if revoke_delivery or fail_currentness or fail_enqueue or unknown_provider:
            self.assertNotEqual(result.state, "succeeded")
            self.assertEqual(len(requests), 1)
            self.assertEqual(len(materializations), 0 if revoke_delivery or unknown_provider else 1)
            self.assertEqual(len(staged), 1 if fail_enqueue else 0)
            self.assertEqual(acknowledgments, [])
            observed = inspect_function_tool_run(
                storage_provider=sqlite_storage_provider(h.home), home=h.home, job_id=result.job_id
            )
            self.assertEqual(observed["record"]["move_count"], 2)
            if unknown_provider:
                self.assertEqual(result.state, "outcome_unknown")
                self.assertEqual(observed["record"]["run_state"], "running")
            return
        self.assertEqual(result.state, "succeeded", (result.reason_code, staged))
        self.assertEqual(len(materializations), 1)
        self.assertEqual(len(acknowledgments), 1)
        self.assertEqual(len(requests), 2)
        exchange = requests[1]["tool_exchange"]
        self.assertEqual([item["kind"] for item in exchange], ["proposal", "success"])
        self.assertEqual(exchange[0]["model_call_id"], exchange[1]["model_call_id"])
        self.assertEqual(
            json.loads(exchange[1]["canonical_json_content"])["response"]["outcome"], "cancelled"
        )
        self.assertEqual(len(staged), 1)
        self.assertEqual(staged[0][0][0], "computer_execution")
        self.assertEqual(staged[0][1], "mappingproxy")
        observed = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(h.home), home=h.home, job_id=result.job_id
        )
        self.assertEqual(observed["record"]["run_state"], "completed")
        self.assertEqual(observed["record"]["move_count"], 3)

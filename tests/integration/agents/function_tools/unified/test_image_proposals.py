"""Invalid image suggestions recover before an image Move or provider effect."""

import json
import unittest
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.execution.host_session import (
    FunctionToolWorkerHostSession,
)
from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.computer_executions.custody.gates import ComputerExecutionProcessGates
from branespace.kernel.domain.tools.agent.authority.scopes import UNIFIED_FUNCTION_TOOLS_PROFILE
from branespace.kernel.domain.tools.agent.values.primitives import MAX_ARGUMENT_BYTES
from tests.integration.agents.function_tool_approval.worker import test_remote_worker as worker
from tests.integration.agents.function_tool_preparation.coordinators import (
    test_coordinator as coordinator,
)
from tests.integration.agents.function_tool_preparation.coordinators import test_native as native
from tests.integration.agents.function_tool_preparation.profiles import test_preparation as profile
from tests.integration.models.context.agent_fixture import setup_context_worker
from tests.support.substrate.home import sqlite_storage_provider

WORKER = """
from branespace.plugin_api.contracts.model_infer_tools_v1 import ModelAssistantOutput
from branespace.plugin_api.runtime.agent_run_provider_context_v2 import ToolObservation
from branespace.plugin_api.runtime.agent_tool_execution_context_v1.unified import ValidatedOperationProposal

def handle(request, context):
    base = context.seal_base_blocks(tuple(request['goal']))
    instructions = context.seal_transient_blocks(({
        'type': 'text', 'text': 'Generate the requested synthetic image.'},))
    def infer(transcript=None):
        return context.invoke_bound_instruction_tool_model_inference(
            instructions=instructions, layout=(*context.conversation_history_handles, *base),
            generation={}, transcript=transcript)
    first = infer()
    if type(first.result) is not ToolObservation:
        raise RuntimeError('invalid image arguments escaped as a validated proposal')
    observation = first.result.payload
    if (observation['effect_certainty'] != 'no_effect'
            or observation['recovery'] != 'repair_arguments'
            or observation['diagnostic_code'] != 'proposal_malformed'):
        raise RuntimeError('invalid image rejection changed recovery')
    repaired = infer(first.transcript)
    if type(repaired.result) is not ValidatedOperationProposal:
        raise RuntimeError('repaired image was not admitted')
    image = context.generate_bound_image(**dict(repaired.result.arguments))
    if image['artifact']['display_name'] != 'synthetic.png':
        raise RuntimeError('image name was rewritten')
    final = infer(repaired.transcript)
    if type(final.result) is not ModelAssistantOutput:
        raise RuntimeError('completion unavailable')
    return {'schema_version': 1, 'output': [{'type': 'text', 'text': final.result.text}]}
"""


class UnifiedImageProposalTests(unittest.TestCase):
    def test_malformed_image_name_repairs_through_model_and_actual_native_owner(self):
        self._repair_then_generate()

    def test_provider_malformed_response_repairs_without_changing_the_exchange(self):
        self._repair_then_generate(rejection_stage="provider_response")

    def test_large_selected_function_proposal_keeps_rejection_and_private_content_out_of_logs(self):
        self._repair_then_generate(rejection_stage="function_proposal_conversion")

    def _repair_then_generate(self, *, rejection_stage="image_owner"):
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
                lambda obj, h: install(obj, h, handler_source=native.HANDLER),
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
                    "tool_alias": "operation_0002",
                    "arguments_json": json.dumps(
                        {"prompt": "Synthetic private prompt", "display_name": name}
                    ),
                },
            }
            for name in ("synthetic.svg", "synthetic.png")
        ] + [
            {
                "schema_version": 2,
                "response_kind": "assistant",
                "assistant_text": "Synthetic task complete",
                "stop_reason": "complete",
            }
        ]
        if rejection_stage == "provider_response":
            responses[0] = {
                "schema_version": 2,
                "response_kind": "malformed_proposal",
                "malformed_reason": "proposal_malformed",
            }
        elif rejection_stage == "function_proposal_conversion":
            responses[0]["proposal"] = {
                "tool_alias": "tool_0001",
                "arguments_json": json.dumps(
                    {"text": "Synthetic private prompt" + "x" * MAX_ARGUMENT_BYTES}
                ),
            }
        original = FunctionToolWorkerHostSession.invoke_bound_instruction_tool_model_inference

        def model(host, **values):
            fixture.f.owner.harness.set_response(responses.pop(0))
            return original(host, **values)

        gates = ComputerExecutionProcessGates()
        self.addCleanup(gates.finish_shutdown, timeout_seconds=1)
        self.addCleanup(gates.begin_shutdown)
        with (
            patch.object(
                FunctionToolWorkerHostSession,
                "invoke_bound_instruction_tool_model_inference",
                model,
            ),
            self.assertLogs(
                "branespace.app.services.agents.tools.unified_execution.diagnostics"
            ) as diagnostics,
        ):
            result, remote_calls = fixture.execute(
                runner=lambda custody: coordinator.execute_function_tool_cli_launch(
                    custody, computer_process_gates=gates
                )
            )
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(len(diagnostics.records), 1)
        self.assertIn(" stage=" + rejection_stage, diagnostics.records[0].getMessage())
        if rejection_stage == "image_owner":
            self.assertIn(" reason=filename_raster_suffix", diagnostics.records[0].getMessage())
        self.assertNotIn("Synthetic private prompt", str(diagnostics.output))
        self.assertNotIn("synthetic.svg", str(diagnostics.output))
        self.assertEqual(remote_calls, [])
        h = fixture.f.owner.harness
        requests = h.requests()
        self.assertEqual(len(requests), 3)
        # The initial model and its no-effect repair continuation receive the
        # same owner guidance, not merely a UI/catalogue description.
        for request in requests[:2]:
            image_definition = next(
                item
                for item in request["tool_definitions"]
                if item["tool_alias"] == "operation_0002"
            )
            guidance = image_definition["public_description"]
            for text in (
                "forecast.png",
                "filename only",
                "Unicode NFC",
                "255 UTF-8 bytes",
                "no leading/trailing whitespace",
                "repairing the arguments",
            ):
                self.assertIn(text, guidance)
        rejection = requests[1]["tool_exchange"]
        self.assertEqual(len(rejection), 1)
        self.assertEqual(rejection[0]["diagnostic_code"], "proposal_malformed")
        self.assertNotIn("synthetic.svg", repr(rejection))
        exchange = requests[2]["tool_exchange"]
        self.assertEqual([item["kind"] for item in exchange], ["failure", "proposal", "success"])
        self.assertEqual(
            json.loads(exchange[1]["arguments_canonical_json"])["display_name"], "synthetic.png"
        )
        observed = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(h.home), home=h.home, job_id=result.job_id
        )
        moves = h.store.list_moves_for_run(observed["record"]["run_id"])
        self.assertEqual(
            [move.move_type for move in moves],
            [
                "agent.run.model_inference.v1",
                "agent.run.model_inference.v1",
                "agent.run.image_generation.v1",
                "agent.run.model_inference.v1",
            ],
        )
        self.assertNotIn("Synthetic private prompt", repr(h.events.list_events()))
        self.assertNotIn("synthetic.svg", repr(h.events.list_events()))
        self.assertFalse(h.computer_calls.exists())

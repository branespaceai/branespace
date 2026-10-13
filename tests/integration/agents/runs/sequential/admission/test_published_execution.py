"""A catalog edit must not replace a still-authorized mounted Run generation."""

from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.execution.coordinator.results import (
    SequentialAgentRunExecutionResult,
)
from branespace.app.services.agents.runs.sequential.preparation.initial import preparation
from branespace.app.services.computer_executions.custody.gates import ComputerExecutionProcessGates
from branespace.app.services.models.inference import bound_invocations
from tests.integration.agents.runs.sequential.admission.test_public_preparation import (
    _DecisionTerminal,
    _invoke_disabled,
)
from tests.support.agents.sequential.public_preparation import prepare_disabled_fixture
from tests.support.agents.sequential.runtime import sequential_runtime_fixture


class PublishedSequentialExecutionTests(unittest.TestCase):
    def test_catalog_edit_preserves_preparation_launch_and_model_callback(self):
        source = (
            "def handle(request, context):\n"
            "    base = context.seal_base_blocks(tuple(request['goal']))\n"
            "    model = context.invoke_bound_model_inference(layout=base, generation={})\n"
            "    return {'schema_version': 1, 'output': list(model['output'])}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary), handler_source=source, model_echo_last_input=True
            ) as fixture,
        ):
            manifest = fixture.source_root / "sequential_agent/plugin.json"
            original = json.loads(manifest.read_text(encoding="utf-8"))
            manifest.write_text(json.dumps(original | {"version": "999.0.0"}), encoding="utf-8")
            children = []

            def capture_child(**arguments):
                child = bound_invocations._preseal_model_inference_child(**arguments)
                children.append(child)
                return child

            with patch.object(preparation, "_preseal_model_inference_child", capture_child):
                prepared = prepare_disabled_fixture(fixture, goal_text="mounted release survives")
            self.assertIsNotNone(prepared.prepared, prepared.reason)
            self.assertEqual(len(children), 1)
            with self.assertRaises(ValueError):
                replace(children[0], caller_activation=children[0].provider_activation)
            with self.assertRaises(ValueError):
                replace(children[0], _publication=None)
            with self.assertRaises(ValueError):
                replace(children[0], _storage_provider=None)
            gates = ComputerExecutionProcessGates()
            try:
                with (
                    patch(
                        "branespace.app.services.agents.runs.sequential.preparation.initial.presenter.open_local_computer_execution_controlling_terminal",
                        return_value=_DecisionTerminal(approved=True),
                    ),
                    patch.object(
                        bound_invocations,
                        "load_plugin_runtime_providers",
                        side_effect=AssertionError(
                            "bound callback reloaded an unpublished catalog"
                        ),
                    ),
                ):
                    result = _invoke_disabled(
                        fixture,
                        prepared=prepared.prepared,
                        computer_process_gates=gates,
                    )
                self.assertIsInstance(result, SequentialAgentRunExecutionResult)
                self.assertEqual(result.state, "succeeded", result.reason_code)
                self.assertEqual(result.response["move_count"], 1)
                self.assertEqual(
                    result.response["output"],
                    [{"type": "text", "text": "mounted release survives"}],
                )
                self.assertEqual(
                    fixture.model_call_log.read_text(encoding="utf-8").splitlines(),
                    ["model.infer called"],
                )
            finally:
                gates.finish_shutdown(timeout_seconds=0.0)

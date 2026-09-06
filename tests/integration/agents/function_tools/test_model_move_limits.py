"""Exact contextual input and bounded lifetime through the mounted model fixture."""

from __future__ import annotations

import base64
import hashlib
import unittest
from dataclasses import replace
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agent_runs.sequential.model_callback_contracts import (
    SequentialAgentModelCallbackUnavailable,
)
from branespace.app.services.agent_tools.function_tool_custody import ToolCustodyError
from branespace.app.services.agent_tools.function_tool_model_execution import (
    _BoundFunctionToolModel,
)
from branespace.kernel.domain.agent_tools.authority import CONTEXTUAL_FUNCTION_TOOLS_PROFILE
from branespace.kernel.domain.agents.agent_run_primitives import (
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from tests.integration.agents.function_tools import test_model_moves as fixture


class FunctionToolModelMoveLimitTests(unittest.TestCase):
    def harness(self, **values):
        harness = fixture.FunctionToolModelMoveTests()
        self.addCleanup(harness.doCleanups)
        harness.setUp(**values)
        return harness

    def test_contextual_model_requires_private_exact_artifacts_and_its_own_contract(self):
        content = b"private artifact content"
        artifact = dict(
            type="artifact",
            artifact_id=str(uuid4()),
            artifact_version_id=str(uuid4()),
            content_object_id=hashlib.sha256(content).hexdigest(),
            display_name="fixture.txt",
            media_type="text/plain",
            size_bytes=len(content),
            encoding="base64",
            data=base64.b64encode(content).decode(),
        )
        harness = self.harness(profile=CONTEXTUAL_FUNCTION_TOOLS_PROFILE, artifacts=(artifact,))
        with self.assertRaises(ValueError):
            _BoundFunctionToolModel(**(harness.bound_arguments() | {"artifact_inputs": ()}))
        result = harness.invoke()
        self.assertIs(result.move.state, MoveState.COMPLETED)
        self.assertEqual(harness.requests()[0]["input"][1], artifact)
        intent = harness.events.list_events_by_type(
            event_types=(AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,)
        )
        self.assertEqual(len(intent), 1)
        self.assertEqual(
            intent[0].payload["request_schema_id"], "model.infer.request.contextual_tools.v1"
        )
        self.assertNotIn(artifact["data"], repr(harness.events.list_events()))

    def test_elapsed_deadline_prevents_a_model_move_and_erases_custody(self):
        harness = self.harness()
        harness.now += timedelta(minutes=3)
        with self.assertRaises(SequentialAgentModelCallbackUnavailable):
            harness.invoke()
        self.assertEqual(harness.requests(), [])
        self.assertEqual(harness.store.list_moves_for_run(harness.run.id), ())
        with self.assertRaises(ToolCustodyError):
            harness.custody.transcript_handle()

    def test_replacing_only_the_prepared_handler_cannot_bypass_mounted_evidence(self):
        harness = self.harness()

        def substituted(request, context):
            self.fail("A substituted model handler must never execute.")

        harness.bound.prepared = replace(
            harness.prepared_model,
            handler=replace(harness.prepared_model.handler, handler=substituted),
        )
        with self.assertRaises(SequentialAgentModelCallbackUnavailable):
            harness.invoke()
        self.assertEqual(harness.requests(), [])
        self.assertEqual(harness.store.list_moves_for_run(harness.run.id), ())

    def test_uncertain_membrane_return_cannot_be_recorded_as_known_failure(self):
        from branespace.app.services.agent_runs.sequential.lifecycle_types import (
            SequentialMoveOutcomeUnknown,
        )
        from branespace.app.services.agent_tools import function_tool_model_execution

        harness = self.harness()
        invoke = function_tool_model_execution._invoke_provider_handler_membrane

        def lost_return(**values):
            invoke(**values)
            raise RuntimeError("lost private response")

        with (
            patch.object(
                function_tool_model_execution,
                "_invoke_provider_handler_membrane",
                side_effect=lost_return,
            ),
            self.assertRaises(SequentialMoveOutcomeUnknown),
        ):
            harness.invoke()
        self.assertEqual(len(harness.requests()), 1)
        self.assertIs(harness.store.list_moves_for_run(harness.run.id)[0].state, MoveState.RUNNING)

    def test_a_copied_tool_move_cannot_borrow_another_moves_settlement(self):
        harness = self.harness()
        harness.execute_proposed_tool()
        settled = harness.store.list_moves_for_run(harness.run.id)[-1]
        duplicate = harness.runtime.create_move(
            run_id=harness.run.id,
            move_type=settled.move_type,
            payload=settled.payload,
            actor_id="local.node.operator",
        )
        for state in (MoveState.RUNNING, MoveState.COMPLETED):
            harness.runtime.transition_move(
                move_id=duplicate.id, state=state, actor_id="local.node.operator"
            )
        with self.assertRaises(SequentialAgentModelCallbackUnavailable):
            harness.invoke()
        self.assertEqual(len(harness.requests()), 1)
        self.assertEqual(len(harness.store.list_moves_for_run(harness.run.id)), 3)

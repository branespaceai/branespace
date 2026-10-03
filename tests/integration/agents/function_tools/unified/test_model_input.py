"""Mounted v4 model and real SQLite Moves with host-correlated native observations.

The native owner/worker round trip is tested separately. Here the outer session
is the existing explicit fixture; no real native provider or external API runs.
"""

import json
import unittest
from types import SimpleNamespace
from uuid import uuid4

from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SequentialAgentModelCallbackUnavailable,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveOutcomeUnknown,
)
from branespace.app.services.agents.tools.unified_execution.catalogue import (
    bound_operation_definitions,
)
from branespace.app.services.agents.tools.unified_execution.custody import RunOperationCustody
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.tools.agent.authority.scopes import UNIFIED_FUNCTION_TOOLS_PROFILE
from tests.integration.agents.function_tools.execution import test_model_moves as fixture
from tests.integration.agents.function_tools.instructions.test_model_input import selected_layout


class UnifiedModelInputTests(unittest.TestCase):
    def harness(self):
        harness = fixture.FunctionToolModelMoveTests()
        self.addCleanup(harness.doCleanups)
        harness.setUp(profile=UNIFIED_FUNCTION_TOOLS_PROFILE)
        harness.set_response(
            {
                "schema_version": 2,
                "response_kind": "assistant",
                "assistant_text": "Fixture complete",
                "stop_reason": "complete",
            }
        )
        native = RunOperationCustody(
            saved_bindings=harness.bindings,
            run_binding_digest=harness.binding.digest,
            operations=bound_operation_definitions(
                computer=False, image=False, web=True, acquisition=False, skills=False
            ),
        )
        self.addCleanup(native.close)
        harness.bound.unified_custody = native
        return harness, native

    def test_one_catalogue_and_correlated_native_continuation_use_actual_model_moves(self):
        h, native = self.harness()
        h.set_response(
            {
                "schema_version": 2,
                "response_kind": "tool_proposal",
                "proposal": {
                    "tool_alias": "operation_0003",
                    "arguments_json": '{"query":"synthetic weather"}',
                },
            }
        )
        first = h.invoke(layout=selected_layout())
        self.assertIs(first.move.state, MoveState.COMPLETED)
        frame = native.admit(
            proposal=first.response.result,
            source_model_move_id=first.move.id,
            selected_entry_count=0,
        )
        # This focused model-boundary test supplies a completed owner Move;
        # the full worker test exercises creation/settlement by the native owner.
        native.stage_result(
            operation="web_search",
            payload={"query": "synthetic weather"},
            result={"answer": "synthetic answer", "sources": []},
            completed_prefix=(
                first.move,
                SimpleNamespace(id=str(uuid4()), move_type="agent.run.web_search.v1"),
            ),
        )
        native.acknowledge()
        h.set_response(
            {
                "schema_version": 2,
                "response_kind": "assistant",
                "assistant_text": "Fixture complete",
                "stop_reason": "complete",
            }
        )
        h.invoke(layout=selected_layout())
        requests = h.requests()
        self.assertEqual(len(requests), 2)
        self.assertEqual(requests[0]["schema_version"], 4)
        self.assertEqual(requests[0]["tool_definitions"], requests[1]["tool_definitions"])
        self.assertEqual(
            [d["tool_alias"] for d in requests[0]["tool_definitions"]],
            ["operation_0003", "tool_0001"],
        )
        self.assertEqual(requests[0]["tool_exchange"], [])
        exchange = requests[1]["tool_exchange"]
        self.assertEqual([e["kind"] for e in exchange], ["proposal", "success"])
        self.assertEqual({e["model_call_id"] for e in exchange}, {frame["model_call_id"]})
        self.assertEqual(
            json.loads(exchange[1]["canonical_json_content"])["answer"], "synthetic answer"
        )
        self.assertNotIn("synthetic answer", requests[1]["instructions"])
        self.assertNotIn("synthetic answer", repr(h.events.list_events()))

    def test_missing_host_catalogue_never_dispatches_to_model(self):
        h, _ = self.harness()
        h.bound.unified_custody = None
        with self.assertRaises(SequentialAgentModelCallbackUnavailable):
            h.invoke(layout=selected_layout())
        self.assertEqual(h.requests(), [])

    def test_revocation_and_unknown_provider_outcome_keep_existing_fences(self):
        h, _ = self.harness()
        h.revoke_model()
        with self.assertRaises(SequentialAgentModelCallbackUnavailable):
            h.invoke(layout=selected_layout())
        self.assertEqual(h.requests(), [])
        self.assertEqual(h.store.list_moves_for_run(h.run.id), ())
        h2, _ = self.harness()
        h2.set_response("raise")
        with self.assertRaises(SequentialMoveOutcomeUnknown):
            h2.invoke(layout=selected_layout())
        self.assertEqual(len(h2.requests()), 1)
        self.assertIs(h2.store.list_moves_for_run(h2.run.id)[0].state, MoveState.RUNNING)

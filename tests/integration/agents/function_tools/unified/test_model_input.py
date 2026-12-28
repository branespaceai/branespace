"""Mounted v4 model and real SQLite Moves with host-correlated native observations.

The native owner/worker round trip is tested separately. Here the outer session
is the existing explicit fixture; no real native provider or external API runs.
"""

import unittest
from contextlib import ExitStack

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


def _set_assistant_response(harness):
    harness.set_response(
        {
            "schema_version": 2,
            "response_kind": "assistant",
            "assistant_text": "Fixture complete",
            "stop_reason": "complete",
        }
    )


class UnifiedModelInputTests(unittest.TestCase):
    def harness(self):
        harness = fixture.FunctionToolModelMoveTests()
        harness.addCleanup = self.enterContext(ExitStack()).callback
        harness.setUp(profile=UNIFIED_FUNCTION_TOOLS_PROFILE)
        _set_assistant_response(harness)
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

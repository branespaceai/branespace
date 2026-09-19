from __future__ import annotations

import unittest
from uuid import uuid4

from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolAuthorityUnavailable,
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.tools.preparation.profile import (
    prepare_function_tool_profile,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.tools.agent.authority.scopes import CONTEXTUAL_FUNCTION_TOOLS_PROFILE
from branespace.kernel.domain.tools.agent.declarations.bindings import SavedToolBindingSet
from tests.integration.agents.function_tool_preparation.profiles import (
    test_preparation as profile_fixture,
)
from tests.integration.agents.function_tools.execution import test_remote as execution_fixture
from tests.support.extensions.mcp_gateway import fault_server, reply


class FunctionToolProfileGrantExecutionTests(unittest.TestCase):
    def test_explicit_empty_contextual_profile_requires_only_its_two_exact_disclosure_grants(self):
        harness = profile_fixture.FunctionToolProfilePreparationTests.harness(
            self, profile=CONTEXTUAL_FUNCTION_TOOLS_PROFILE
        )
        profile_fixture.FunctionToolProfilePreparationTests.replace_profile(
            self, harness, function_tool_bindings=SavedToolBindingSet(())
        )
        profile = prepare_function_tool_profile(
            **profile_fixture.FunctionToolProfilePreparationTests.arguments(self, harness)
        )
        computer = profile_fixture.FunctionToolProfilePreparationTests.computer(self, harness)
        grants = FunctionToolProfileAuthority(profile=profile, computer=computer)
        self.addCleanup(grants.close)
        before = harness.events.list_events()
        inspection = grants.inspect()
        self.assertEqual(
            [item.grant.authority_scope_schema_id for item in inspection.requirements],
            [
                "model.infer.contextual_tools.authority_scope.v1",
                "agent.run.conversation_context_egress_authority_scope.v4",
            ],
        )
        self.assertEqual(harness.events.list_events(), before)
        grants.authorize_all(
            grant_requirements_snapshot_id=inspection.grant_requirements_snapshot_id,
            expected_preset_revision=inspection.preset_revision,
            idempotency_key=str(uuid4()),
            command_origin="local.http",
        )
        self.assertEqual(
            [event.event_type for event in harness.events.list_events()[len(before) :]],
            ["kernel.permission.scoped_granted"] * 2,
        )

    def test_exact_profile_grants_are_consumed_by_model_mcp_and_model_moves(self):
        fixture = execution_fixture.RemoteFunctionToolExecutionTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp(remote_only=True)
        harness = fixture.harness
        command = fixture.proposal(index=0)
        with fault_server(
            fixture.base.http,
            lambda body, _: reply(
                body, {"content": [{"type": "text", "text": "Exact grant result"}]}
            ),
        ) as seen:
            result = fixture.executor.invoke(**command)
        self.assertEqual(len(seen), 1)
        self.assertEqual(result.observation.payload["settlement"], "succeeded")
        harness.set_response(
            {
                "schema_version": 1,
                "response_kind": "assistant",
                "assistant_text": "Finished",
                "stop_reason": "complete",
            }
        )
        harness.invoke()
        moves = harness.store.list_moves_for_run(harness.run.id)
        self.assertEqual(len(moves), 3)
        self.assertTrue(all(item.state is MoveState.COMPLETED for item in moves))
        self.assertEqual(
            harness.requests()[-1]["tool_exchange"][-1]["text_content"], "Exact grant result"
        )
        self.assertNotIn("Exact grant result", repr(harness.events.list_events()))

    def test_typed_profile_without_capability_specific_scope_preparation_cannot_authorize(self):
        harness = profile_fixture.FunctionToolProfilePreparationTests.harness(self)
        profile = prepare_function_tool_profile(
            **profile_fixture.FunctionToolProfilePreparationTests.arguments(self, harness)
        )
        computer = profile_fixture.FunctionToolProfilePreparationTests.computer(self, harness)
        before = harness.events.list_events()
        with self.assertRaisesRegex(
            FunctionToolAuthorityUnavailable, "tool_profile_leaf_scope_unavailable"
        ):
            FunctionToolProfileAuthority(profile=profile, computer=computer)
        self.assertEqual(harness.events.list_events(), before)


if __name__ == "__main__":
    unittest.main()

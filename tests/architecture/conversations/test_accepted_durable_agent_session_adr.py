from __future__ import annotations

import unittest


class AcceptedDurableAgentSessionAdrTests(unittest.TestCase):
    def test_pending_inputs_amendment_preserves_turn_and_instruction_boundaries(self) -> None:
        from branespace.kernel.domain.agents.sessions.pending_inputs import TRANSITIONS

        self.assertEqual(TRANSITIONS["held"], {"removed"})
        self.assertNotIn("pending", TRANSITIONS["dispatching"])
        self.assertNotIn("pending", TRANSITIONS["applied"])

    def test_terminal_request_context_amendment_preserves_historical_authority(self) -> None:
        from branespace.kernel.domain.agents.sessions import history_contracts as policy

        self.assertEqual(
            policy.CONVERSATION_HISTORY_SELECTION_CONTRACT["submitted_text_states"],
            ["completed", "failed", "cancelled"],
        )
        self.assertEqual(
            policy.CONVERSATION_HISTORY_SELECTION_CONTRACT["generated_text_states"],
            ["completed"],
        )
        self.assertEqual(
            policy.CONVERSATION_HISTORY_SELECTION_CONTRACT["capacity"],
            "exact_native_request_effective_model_budget",
        )

    def test_ordinary_construction_roles_do_not_reuse_tool_roles(self) -> None:
        from branespace.kernel.domain.agents.sessions import response_construction as ordinary
        from branespace.kernel.domain.tools.agent.authority import response_construction as tools

        display = ordinary.construction_display(
            selection={
                "schema_id": "agent.run.sequential.response_construction_selection.v1",
                "schema_version": 1,
                "operator_provider_ids": [],
            },
            stages=[],
        )
        ordinary.validate_construction_display(display)
        for field in (
            "source_adapter_id",
            "construction_port_id",
            "gate_id",
            "sink_adapter_id",
            "disclosure_schema_id",
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                ordinary.validate_construction_display({**display, field: "substituted.v1"})
        with self.assertRaises(ValueError):
            tools.validate_construction_display(display)


if __name__ == "__main__":
    unittest.main()

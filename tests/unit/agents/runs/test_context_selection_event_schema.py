from __future__ import annotations

import unittest

from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.sessions.context_selection import (
    context_selection_event_payload,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_ID,
    AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_VERSION,
    AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
    CONVERSATION_HISTORY_SELECTION_DIGEST,
    AgentSessionTurnValidationError,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
)


class ContextSelectionEventSchemaTests(unittest.TestCase):
    def test_accepts_and_normalizes_the_exact_metadata_only_shape(self) -> None:
        value = valid_context_selection_payload(pair_count=2)
        value["schema_id"] = AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_ID
        value["schema_version"] = AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_VERSION

        payload = context_selection_event_payload(value)

        self.assertEqual(
            set(payload),
            {
                "schema_id",
                "schema_version",
                "turn_id",
                "conversation_id",
                "execution_profile",
                "agent_provider_id",
                "agent_provider_plugin_id",
                "candidate_watermark",
                "selection_contract_digest",
                "truncated",
                "selected_turns",
            },
        )
        self.assertEqual(
            set(payload["selected_turns"][0]),
            {
                "position",
                "state",
                "turn_id",
                "accepted_event_sequence",
                "submitted_message_id",
                "submitted_content_object_id",
                "output_message_id",
                "output_content_object_id",
                "turn_object_bytes",
                "turn_text_characters",
            },
        )
        self.assertEqual(
            [pair["position"] for pair in payload["selected_turns"]],
            [1, 2],
        )

    def test_accepts_the_explicit_empty_first_turn_selection(self) -> None:
        value = valid_context_selection_payload(pair_count=0)

        payload = context_selection_event_payload(value)

        self.assertEqual(payload["selected_turns"], [])
        self.assertFalse(payload["truncated"])

    def test_preserves_closed_selection_for_retired_artifact_and_function_tool_profiles(
        self,
    ) -> None:
        for profile in (
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE,
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_CONTEXTUAL_EXECUTION_PROFILE,
            FUNCTION_TOOLS_PROFILE,
            CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
        ):
            with self.subTest(profile=profile):
                value = valid_context_selection_payload()
                value["execution_profile"] = profile
                result = context_selection_event_payload(value)
                self.assertEqual(result["execution_profile"], profile)
                self.assertEqual(result["schema_id"], AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_ID)
                self.assertEqual(
                    result["selection_contract_digest"], CONVERSATION_HISTORY_SELECTION_DIGEST
                )
                self.assertEqual(result["selected_turns"], value["selected_turns"])
                value["private_history"] = "must never be durable"
                with self.assertRaises(AgentSessionTurnValidationError):
                    context_selection_event_payload(value)

    def test_rejects_unknown_or_content_bearing_fields_at_every_level(self) -> None:
        for level, field, content in (
            ("event", "prompt", "private conversation text"),
            ("event", "agent_provider_id", "sk-private-marker"),
            ("turn", "text", "private conversation text"),
            ("turn", "api_key", "sk-private-marker"),
        ):
            with self.subTest(level=level, field=field):
                value = valid_context_selection_payload()
                target = value if level == "event" else value["selected_turns"][0]
                target[field] = content
                with self.assertRaises(AgentSessionTurnValidationError):
                    context_selection_event_payload(value)

    def test_rejects_wrong_schema_literals_and_exact_json_types(self) -> None:
        mutations = (
            ("schema_id", "conversation.turn.context_selection.v2"),
            ("schema_version", True),
            ("candidate_watermark", True),
            ("candidate_watermark", 1 << 63),
            ("truncated", 0),
            ("selected_turns", tuple(valid_context_selection_payload()["selected_turns"])),
        )
        for field_name, replacement in mutations:
            with self.subTest(field_name=field_name):
                value = valid_context_selection_payload()
                value[field_name] = replacement
                with self.assertRaises(AgentSessionTurnValidationError):
                    context_selection_event_payload(value)

    def test_rejects_noncontiguous_duplicate_or_out_of_order_pair_metadata(self) -> None:
        single = valid_context_selection_payload()
        first = single["selected_turns"][0]
        for case, count, field, replacement in (
            ("position gap", 2, "position", 3),
            ("duplicate turn", 2, "turn_id", first["turn_id"]),
            ("duplicate message", 2, "submitted_message_id", first["output_message_id"]),
            ("out of order", 2, "accepted_event_sequence", 1),
            ("at watermark", 1, "accepted_event_sequence", single["candidate_watermark"]),
        ):
            with self.subTest(case=case):
                value = valid_context_selection_payload(pair_count=count)
                value["selected_turns"][-1][field] = replacement
                with self.assertRaises(AgentSessionTurnValidationError):
                    context_selection_event_payload(value)

    def test_complete_coverage_has_no_turn_character_or_object_budget(self):
        value = valid_context_selection_payload(pair_count=205)
        value["selected_turns"][0]["turn_text_characters"] = 1_000_000
        value["selected_turns"][0]["turn_object_bytes"] = 16_000_000
        self.assertEqual(len(context_selection_event_payload(value)["selected_turns"]), 205)
        value["truncated"] = True
        with self.assertRaises(AgentSessionTurnValidationError):
            context_selection_event_payload(value)

    def test_copies_nested_pair_mappings_before_returning(self) -> None:
        value = valid_context_selection_payload()
        payload = context_selection_event_payload(value)

        value["selected_turns"][0]["turn_text_characters"] = 9_999

        self.assertEqual(payload["selected_turns"][0]["turn_text_characters"], 40)


class TerminalRequestContextSelectionTests(unittest.TestCase):
    def test_only_terminal_requests_and_completed_outputs_are_eligible(self):
        for state in ("completed", "failed", "cancelled", "queued", "running", "outcome_unknown"):
            with self.subTest(state=state):
                value = valid_context_selection_payload()
                turn = value["selected_turns"][0]
                turn["state"] = state
                if state != "completed":
                    turn["output_message_id"] = turn["output_content_object_id"] = None
                if state in {"completed", "failed", "cancelled"}:
                    self.assertEqual(context_selection_event_payload(value)["schema_version"], 3)
                    if state != "completed":
                        turn["output_message_id"] = "20000000-0000-4000-8000-000000000001"
                        with self.assertRaises(AgentSessionTurnValidationError):
                            context_selection_event_payload(value)
                else:
                    with self.assertRaises(AgentSessionTurnValidationError):
                        context_selection_event_payload(value)

    def test_old_selection_cannot_authorize_model_aware_disclosure(self):
        value = valid_context_selection_payload()
        for version in (1, 2):
            value.update(
                schema_id=f"conversation.turn.context_selection.v{version}", schema_version=version
            )
            with self.assertRaises(AgentSessionTurnValidationError):
                context_selection_event_payload(value)


def valid_context_selection_payload(*, pair_count: int = 1) -> dict[str, object]:
    pairs = []
    for position in range(1, pair_count + 1):
        pairs.append(
            {
                "position": position,
                "state": "completed",
                "turn_id": f"00000000-0000-4000-8000-{position:012d}",
                "accepted_event_sequence": position,
                "submitted_message_id": (f"10000000-0000-4000-8000-{position:012d}"),
                "submitted_content_object_id": f"{position:064x}",
                "output_message_id": f"20000000-0000-4000-8000-{position:012d}",
                "output_content_object_id": f"{position + 100:064x}",
                "turn_object_bytes": 80,
                "turn_text_characters": 40,
            }
        )
    return {
        "turn_id": "ffffffff-ffff-4fff-8fff-ffffffffffff",
        "conversation_id": "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
        "execution_profile": AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
        "agent_provider_id": "ai.example.agent.default",
        "agent_provider_plugin_id": "ai.example.agent",
        "candidate_watermark": pair_count + 10,
        "selection_contract_digest": CONVERSATION_HISTORY_SELECTION_DIGEST,
        "truncated": False,
        "selected_turns": pairs,
    }


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import copy
import unittest

from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_ID,
    AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_VERSION,
    AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
    AGENT_SESSION_HISTORY_AGGREGATE_OBJECT_BYTE_LIMIT,
    AGENT_SESSION_HISTORY_LIMIT_CONTRACT_DIGEST,
    AGENT_SESSION_HISTORY_SELECTED_TURN_LIMIT,
    AGENT_SESSION_HISTORY_TEXT_CHARACTER_LIMIT,
    AgentSessionTurnValidationError,
    context_selection_event_payload,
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
                "hard_limit_digest",
                "truncated",
                "selected_pairs",
            },
        )
        self.assertEqual(
            set(payload["selected_pairs"][0]),
            {
                "position",
                "turn_id",
                "accepted_event_sequence",
                "submitted_message_id",
                "submitted_content_object_id",
                "output_message_id",
                "output_content_object_id",
                "pair_object_bytes",
                "pair_text_characters",
            },
        )
        self.assertEqual(
            [pair["position"] for pair in payload["selected_pairs"]],
            [1, 2],
        )

    def test_accepts_the_explicit_empty_first_turn_selection(self) -> None:
        value = valid_context_selection_payload(pair_count=0)

        payload = context_selection_event_payload(value)

        self.assertEqual(payload["selected_pairs"], [])
        self.assertFalse(payload["truncated"])

    def test_accepts_retired_artifact_profiles_for_historical_event_readback(self) -> None:
        for profile in (
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE,
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_CONTEXTUAL_EXECUTION_PROFILE,
        ):
            with self.subTest(profile=profile):
                value = valid_context_selection_payload()
                value["execution_profile"] = profile

                payload = context_selection_event_payload(value)

                self.assertEqual(payload["execution_profile"], profile)

    def test_function_tool_profiles_preserve_the_exact_closed_selection_contract(self):
        for profile in (FUNCTION_TOOLS_PROFILE, CONTEXTUAL_FUNCTION_TOOLS_PROFILE):
            with self.subTest(profile=profile):
                value = valid_context_selection_payload()
                value["execution_profile"] = profile
                result = context_selection_event_payload(value)
                self.assertEqual(result["schema_id"], AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_ID)
                self.assertEqual(
                    result["hard_limit_digest"], AGENT_SESSION_HISTORY_LIMIT_CONTRACT_DIGEST
                )
                self.assertEqual(result["selected_pairs"], value["selected_pairs"])
                value["private_history"] = "must never be durable"
                with self.assertRaises(AgentSessionTurnValidationError):
                    context_selection_event_payload(value)

    def test_rejects_unknown_or_content_bearing_fields_at_every_level(self) -> None:
        invalid_values = []
        top_prompt = valid_context_selection_payload()
        top_prompt["prompt"] = "private conversation text"
        invalid_values.append(top_prompt)
        top_secret = valid_context_selection_payload()
        top_secret["agent_provider_id"] = "sk-private-marker"
        invalid_values.append(top_secret)
        pair_text = valid_context_selection_payload()
        pair_text["selected_pairs"][0]["text"] = "private conversation text"
        invalid_values.append(pair_text)
        pair_secret = valid_context_selection_payload()
        pair_secret["selected_pairs"][0]["api_key"] = "sk-private-marker"
        invalid_values.append(pair_secret)

        for value in invalid_values:
            with self.subTest(value=value), self.assertRaises(AgentSessionTurnValidationError):
                context_selection_event_payload(value)

    def test_rejects_wrong_schema_literals_and_exact_json_types(self) -> None:
        mutations = (
            ("schema_id", "conversation.turn.context_selection.v2"),
            ("schema_version", True),
            ("candidate_watermark", True),
            ("candidate_watermark", 1 << 63),
            ("truncated", 0),
            ("selected_pairs", tuple(valid_context_selection_payload()["selected_pairs"])),
        )
        for field_name, replacement in mutations:
            with self.subTest(field_name=field_name):
                value = valid_context_selection_payload()
                value[field_name] = replacement
                with self.assertRaises(AgentSessionTurnValidationError):
                    context_selection_event_payload(value)

    def test_rejects_noncontiguous_duplicate_or_out_of_order_pair_metadata(self) -> None:
        invalid_values = []
        position_gap = valid_context_selection_payload(pair_count=2)
        position_gap["selected_pairs"][1]["position"] = 3
        invalid_values.append(position_gap)
        duplicate_turn = valid_context_selection_payload(pair_count=2)
        duplicate_turn["selected_pairs"][1]["turn_id"] = duplicate_turn["selected_pairs"][0][
            "turn_id"
        ]
        invalid_values.append(duplicate_turn)
        duplicate_message = valid_context_selection_payload(pair_count=2)
        duplicate_message["selected_pairs"][1]["submitted_message_id"] = duplicate_message[
            "selected_pairs"
        ][0]["output_message_id"]
        invalid_values.append(duplicate_message)
        out_of_order = valid_context_selection_payload(pair_count=2)
        out_of_order["selected_pairs"][1]["accepted_event_sequence"] = 1
        invalid_values.append(out_of_order)
        at_watermark = valid_context_selection_payload()
        at_watermark["selected_pairs"][0]["accepted_event_sequence"] = at_watermark[
            "candidate_watermark"
        ]
        invalid_values.append(at_watermark)

        for value in invalid_values:
            with self.subTest(value=value), self.assertRaises(AgentSessionTurnValidationError):
                context_selection_event_payload(value)

    def test_rejects_pair_count_and_aggregate_hard_limit_overflow(self) -> None:
        too_many = valid_context_selection_payload(
            pair_count=AGENT_SESSION_HISTORY_SELECTED_TURN_LIMIT + 1
        )
        object_overflow = valid_context_selection_payload(pair_count=2)
        object_overflow["selected_pairs"][0]["pair_object_bytes"] = (
            AGENT_SESSION_HISTORY_AGGREGATE_OBJECT_BYTE_LIMIT // 2 + 1
        )
        object_overflow["selected_pairs"][1]["pair_object_bytes"] = (
            AGENT_SESSION_HISTORY_AGGREGATE_OBJECT_BYTE_LIMIT // 2 + 1
        )
        text_overflow = valid_context_selection_payload(pair_count=2)
        text_overflow["selected_pairs"][0]["pair_text_characters"] = (
            AGENT_SESSION_HISTORY_TEXT_CHARACTER_LIMIT // 2 + 1
        )
        text_overflow["selected_pairs"][1]["pair_text_characters"] = (
            AGENT_SESSION_HISTORY_TEXT_CHARACTER_LIMIT // 2 + 1
        )

        for value in (too_many, object_overflow, text_overflow):
            with self.subTest(value=value), self.assertRaises(AgentSessionTurnValidationError):
                context_selection_event_payload(value)

    def test_copies_nested_pair_mappings_before_returning(self) -> None:
        value = valid_context_selection_payload()
        payload = context_selection_event_payload(value)

        value["selected_pairs"][0]["pair_text_characters"] = 9_999

        self.assertEqual(payload["selected_pairs"][0]["pair_text_characters"], 40)


class TerminalRequestContextSelectionTests(unittest.TestCase):
    def test_v2_rejects_content_injection_ordering_and_limit_violations(self):
        from branespace.kernel.domain.agents.sessions.context_selection import (
            context_selection_event_payload as current,
        )
        from branespace.kernel.domain.agents.sessions.history_contracts import (
            AGENT_SESSION_HISTORY_LIMIT_CONTRACT_DIGEST as digest,
        )

        value = valid_context_selection_payload(pair_count=2)
        value["hard_limit_digest"] = digest
        value["selected_turns"] = value.pop("selected_pairs")
        for turn in value["selected_turns"]:
            turn["state"] = "failed"
            turn["output_message_id"] = None
            turn["output_content_object_id"] = None
            turn["turn_object_bytes"] = turn.pop("pair_object_bytes")
            turn["turn_text_characters"] = turn.pop("pair_text_characters")
        self.assertEqual(len(current(value)["selected_turns"]), 2)
        mutations = (
            lambda x: x.update({"content": "must not be persisted here"}),
            lambda x: x.update({"hard_limit_digest": "sha256:" + "0" * 64}),
            lambda x: x.update({"schema_version": True}),
            lambda x: x["selected_turns"][0].update({"text": "injected"}),
            lambda x: x["selected_turns"][0].update({"position": True}),
            lambda x: x["selected_turns"][1].update({"accepted_event_sequence": 1}),
            lambda x: x["selected_turns"][1].update(
                {
                    "accepted_event_sequence": x["candidate_watermark"],
                }
            ),
            lambda x: x["selected_turns"][1].update(
                {
                    "submitted_message_id": x["selected_turns"][0]["submitted_message_id"],
                }
            ),
            lambda x: x["selected_turns"][0].update(
                {
                    "turn_text_characters": AGENT_SESSION_HISTORY_TEXT_CHARACTER_LIMIT,
                }
            ),
            lambda x: x["selected_turns"][0].update(
                {
                    "turn_object_bytes": AGENT_SESSION_HISTORY_AGGREGATE_OBJECT_BYTE_LIMIT,
                }
            ),
            lambda x: x["selected_turns"][0].update(
                {
                    "output_content_object_id": "a" * 64,
                }
            ),
        )
        for index, mutate in enumerate(mutations):
            invalid = copy.deepcopy(value)
            mutate(invalid)
            with self.subTest(index=index), self.assertRaises(AgentSessionTurnValidationError):
                current(invalid)

    def test_v2_selects_only_terminal_requests_and_completed_outputs(self):
        from branespace.kernel.domain.agents.sessions.context_selection import (
            context_selection_event_payload as current,
        )
        from branespace.kernel.domain.agents.sessions.history_contracts import (
            AGENT_SESSION_HISTORY_LIMIT_CONTRACT_DIGEST as digest,
        )

        for state in (
            "completed",
            "failed",
            "cancelled",
            "queued",
            "running",
            "cancellation_requested",
            "outcome_unknown",
        ):
            with self.subTest(state=state):
                value = valid_context_selection_payload()
                value["hard_limit_digest"] = digest
                turns = value.pop("selected_pairs")
                for turn in turns:
                    turn["state"] = state
                    turn["turn_object_bytes"] = turn.pop("pair_object_bytes")
                    turn["turn_text_characters"] = turn.pop("pair_text_characters")
                    if state != "completed":
                        turn["output_message_id"] = None
                        turn["output_content_object_id"] = None
                value["selected_turns"] = turns
                if state in {"completed", "failed", "cancelled"}:
                    result = current(value)
                    self.assertEqual(result["schema_version"], 2)
                    self.assertEqual(current(result), result)
                    if state != "completed":
                        turns[0]["output_message_id"] = valid_context_selection_payload()[
                            "selected_pairs"
                        ][0]["output_message_id"]
                        with self.assertRaises(AgentSessionTurnValidationError):
                            current(value)
                else:
                    with self.assertRaises(AgentSessionTurnValidationError):
                        current(value)

    def test_v1_events_keep_their_exact_historical_readback(self):
        from branespace.kernel.domain.agents.sessions.context_selection import (
            context_selection_event_payload as current,
        )

        old = context_selection_event_payload(valid_context_selection_payload())
        self.assertEqual(current(old), old)
        tampered = copy.deepcopy(old)
        tampered["selected_pairs"][0]["state"] = "failed"
        with self.assertRaises(AgentSessionTurnValidationError):
            current(tampered)


def valid_context_selection_payload(*, pair_count: int = 1) -> dict[str, object]:
    pairs = []
    for position in range(1, pair_count + 1):
        pairs.append(
            {
                "position": position,
                "turn_id": f"00000000-0000-4000-8000-{position:012d}",
                "accepted_event_sequence": position,
                "submitted_message_id": (f"10000000-0000-4000-8000-{position:012d}"),
                "submitted_content_object_id": f"{position:064x}",
                "output_message_id": f"20000000-0000-4000-8000-{position:012d}",
                "output_content_object_id": f"{position + 100:064x}",
                "pair_object_bytes": 80,
                "pair_text_characters": 40,
            }
        )
    return copy.deepcopy(
        {
            "turn_id": "ffffffff-ffff-4fff-8fff-ffffffffffff",
            "conversation_id": "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
            "execution_profile": AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
            "agent_provider_id": "ai.example.agent.default",
            "agent_provider_plugin_id": "ai.example.agent",
            "candidate_watermark": pair_count + 10,
            "hard_limit_digest": AGENT_SESSION_HISTORY_LIMIT_CONTRACT_DIGEST,
            "truncated": False,
            "selected_pairs": pairs,
        }
    )


if __name__ == "__main__":
    unittest.main()

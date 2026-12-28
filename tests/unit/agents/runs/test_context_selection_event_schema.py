from __future__ import annotations

import unittest

from branespace.kernel.domain.agents.sessions.context_selection import (
    context_selection_event_payload,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
    CONVERSATION_HISTORY_SELECTION_DIGEST,
)


class ContextSelectionEventSchemaTests(unittest.TestCase):
    def test_accepts_the_explicit_empty_first_turn_selection(self) -> None:
        value = valid_context_selection_payload(pair_count=0)

        payload = context_selection_event_payload(value)

        self.assertEqual(payload["selected_turns"], [])
        self.assertFalse(payload["truncated"])


class TerminalRequestContextSelectionTests(unittest.TestCase):
    pass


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

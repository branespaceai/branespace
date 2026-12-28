from __future__ import annotations

import unittest

from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
)


class AgentSessionTurnRecordTests(unittest.TestCase):
    def test_live_conversation_aliases_use_generic_history_profiles(self) -> None:
        self.assertEqual(
            AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
        )
        self.assertEqual(
            AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
        )


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.agents.runs.core.profile_inspection import (
    AgentRunInspectionProfileKind,
)
from branespace.app.services.agents.sessions.contracts.errors import AgentSessionConflict
from branespace.app.services.agents.sessions.lifecycle.completion import (
    _require_proven_sequential_completion,
    _require_sequential_completion_execution_profile,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_lifecycle_contracts import (
    AgentRunSequentialResponse,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
)


class ProvenSequentialCompletionTests(unittest.TestCase):
    def test_completion_rejects_missing_storage_before_selecting_a_profile(self):
        with self.assertRaisesRegex(TypeError, "requires selected storage"):
            _require_proven_sequential_completion(
                app_home=Path("/unused"),
                response=None,
                invocation_id="unused",
                execution_profile="unused",
                storage_provider=None,
            )

    def test_publication_admits_both_v1_and_additive_v2_sequential_profiles(self) -> None:
        for execution_profile in (
            AGENT_SESSION_SEQUENTIAL_EXECUTION_PROFILE,
            AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_EXECUTION_PROFILE,
            AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
            AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
        ):
            with self.subTest(execution_profile=execution_profile):
                _require_sequential_completion_execution_profile(execution_profile)

    def test_publication_rejects_nonsequential_profiles(self) -> None:
        with self.assertRaises(AgentSessionConflict):
            _require_sequential_completion_execution_profile("conversation.agent_run.model.v1")

    def test_accepts_the_canonical_closed_delegation_terminal_state(self) -> None:
        invocation_id = "00000000-0000-4000-8000-000000000001"
        job_id = "00000000-0000-4000-8000-000000000002"
        run_id = "00000000-0000-4000-8000-000000000003"
        move_id = "00000000-0000-4000-8000-000000000004"
        response = AgentRunSequentialResponse(
            {
                "schema_id": "agent.run.sequential.response.v1",
                "schema_version": 1,
                "job_id": job_id,
                "run_id": run_id,
                "move_count": 1,
                "final_move_id": move_id,
                "output": [{"type": "text", "text": "Hello."}],
            }
        )
        inspection = SimpleNamespace(
            profile_kind=AgentRunInspectionProfileKind.SEQUENTIAL,
            sequential_inspection=SimpleNamespace(
                classification="completed",
                reason_code=None,
                record={
                    "invocation_id": invocation_id,
                    "job_id": job_id,
                    "run_id": run_id,
                    "execution_profile": "agent.run.sequential.trusted_host.v1",
                    "move_count": 1,
                    "job_state": "completed",
                    "run_state": "completed",
                    "delegation_state": "closed",
                    "move_page": {
                        "observed_total": 1,
                        "next_after_sequence": None,
                        "items": [
                            {
                                "move_id": move_id,
                                "sequence": 1,
                                "state": "completed",
                            }
                        ],
                    },
                },
            ),
        )

        with patch(
            "branespace.app.services.agents.sessions.lifecycle.sequential_completion.SequentialAgentRunInspector.inspect",
            return_value=inspection.sequential_inspection,
        ):
            _require_proven_sequential_completion(
                app_home=Path("/unused"),
                storage_provider=object(),
                response=response,
                invocation_id=invocation_id,
                execution_profile="agent.run.sequential.trusted_host.v1",
            )


if __name__ == "__main__":
    unittest.main()

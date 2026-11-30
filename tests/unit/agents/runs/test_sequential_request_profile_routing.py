from __future__ import annotations

import unittest

from branespace.app.services.agents.runs.core.context import AgentRunConversationHistorySource
from branespace.app.services.agents.runs.sequential.preparation.initial.preparation import (
    _CONVERSATION_SEQUENTIAL_REQUEST_PROFILE_FAMILY,
    _GENERIC_SEQUENTIAL_REQUEST_PROFILE_FAMILY,
    _request_and_execution_profile,
)
from branespace.app.services.agents.sessions.context.turn_context import conversation_context
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunContractValidationError,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
)


class SequentialRequestProfileRoutingTests(unittest.TestCase):
    def test_generic_route_retains_generic_profiles_and_rejects_conversation_metadata(
        self,
    ) -> None:
        request = _request()
        _, profile = _request_and_execution_profile(
            request,
            profile_family=_GENERIC_SEQUENTIAL_REQUEST_PROFILE_FAMILY,
            native_tools_profile=False,
        )
        self.assertEqual(profile, AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE)

        contextual = {**request, "attachments": [_attachment()], "metadata": {}}
        _, contextual_profile = _request_and_execution_profile(
            contextual,
            profile_family=_GENERIC_SEQUENTIAL_REQUEST_PROFILE_FAMILY,
            native_tools_profile=False,
        )
        self.assertEqual(
            contextual_profile,
            AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
        )

        with self.assertRaisesRegex(AgentRunContractValidationError, "metadata must be an empty"):
            _request_and_execution_profile(
                {**request, "metadata": _conversation_metadata()},
                profile_family=_GENERIC_SEQUENTIAL_REQUEST_PROFILE_FAMILY,
                native_tools_profile=False,
            )

    def test_explicit_process_local_conversation_route_selects_only_conversation_profiles(
        self,
    ) -> None:
        request = {**_request(), "metadata": _conversation_metadata()}
        _, profile = _request_and_execution_profile(
            request,
            profile_family=_CONVERSATION_SEQUENTIAL_REQUEST_PROFILE_FAMILY,
            native_tools_profile=False,
        )
        self.assertEqual(
            profile,
            AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
        )

        _, contextual_profile = _request_and_execution_profile(
            request,
            profile_family=_CONVERSATION_SEQUENTIAL_REQUEST_PROFILE_FAMILY,
            native_tools_profile=False,
            contextual_artifact_inputs=True,
        )
        self.assertEqual(
            contextual_profile,
            AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
        )
        with self.assertRaisesRegex(ValueError, "Core custody"):
            _request_and_execution_profile(
                {**request, "attachments": [_attachment()]},
                profile_family=_CONVERSATION_SEQUENTIAL_REQUEST_PROFILE_FAMILY,
                native_tools_profile=False,
            )
        with self.assertRaises(TypeError):
            _request_and_execution_profile(
                request,
                profile_family="conversation",  # type: ignore[arg-type]
                native_tools_profile=False,
            )


def _request() -> dict[str, object]:
    return {"schema_version": 1, "goal": [{"type": "text", "text": "current turn"}]}


def _attachment() -> dict[str, object]:
    return {
        "type": "artifact",
        "artifact_id": "00000000-0000-4000-8000-000000000001",
        "artifact_version_id": "00000000-0000-4000-8000-000000000002",
        "content_object_id": ("2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"),
        "display_name": "input.txt",
        "media_type": "text/plain",
        "size_bytes": 5,
        "encoding": "base64",
        "data": "aGVsbG8=",
    }


def _conversation_metadata() -> dict[str, object]:
    return {
        "branespace.conversation_turn.v1": {
            "schema_version": 1,
            "turn_id": "00000000-0000-4000-8000-000000000011",
            "conversation_id": "00000000-0000-4000-8000-000000000012",
            "preset_id": "preset_" + ("1" * 32),
            "preset_revision": "rev_" + ("2" * 32),
            "conversation_authority_agent_provider_id": "agent.example",
            "conversation_authority_agent_provider_plugin_id": "plugin.agent.example",
            "accepted_event_id": "00000000-0000-4000-8000-000000000013",
            "claimed_generation_id": "00000000-0000-4000-8000-000000000014",
        },
        "branespace.conversation_context.v2": conversation_context(
            AgentRunConversationHistorySource(messages=(), truncated=False)
        ),
        "branespace.operation_workspace.v1": {
            "schema_version": 1,
            "working_directory": "/tmp/conversation/work",
            "input_directory": "/tmp/conversation/inputs",
            "output_directory": "/tmp/conversation/outputs",
            "input_files": [],
            "output_limits": {
                "max_files": 4,
                "max_file_bytes": 786_432,
                "max_aggregate_bytes": 2_097_152,
            },
        },
    }


if __name__ == "__main__":
    unittest.main()

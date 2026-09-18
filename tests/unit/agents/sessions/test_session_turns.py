from __future__ import annotations

import unittest
from dataclasses import replace

from branespace.kernel.domain.agent_tools.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.agents.runs.agent_run_artifacts import (
    AGENT_RUN_ARTIFACT_PUBLICATION_MAX_CONTENT_BYTES,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
    agent_run_execution_profile_authors_artifacts,
    agent_run_execution_profile_is_contextual,
    agent_run_execution_profile_is_live_sequential,
    agent_run_execution_profile_is_sequential,
    agent_run_execution_profile_uses_conversation_history,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_EXECUTION_PROFILE,
    AgentSessionTurnOutputArtifact,
    AgentSessionTurnRecord,
    AgentSessionTurnSelection,
    AgentSessionTurnState,
    AgentSessionTurnValidationError,
)

WEB_PRESENTER_SESSION_ID = "00000000-0000-4000-8000-000000000148"


class AgentSessionTurnRecordTests(unittest.TestCase):
    def test_function_tool_turns_have_durable_profile_identity_without_legacy_live_admission(self):
        for profile in (FUNCTION_TOOLS_PROFILE, CONTEXTUAL_FUNCTION_TOOLS_PROFILE):
            with self.subTest(profile=profile):
                record = replace(
                    _queued_turn(web_presenter_session_id=WEB_PRESENTER_SESSION_ID),
                    execution_profile=profile,
                )
                self.assertEqual(record.execution_profile, profile)
                self.assertTrue(agent_run_execution_profile_is_sequential(profile))
                self.assertTrue(agent_run_execution_profile_uses_conversation_history(profile))
                self.assertTrue(agent_run_execution_profile_authors_artifacts(profile))
                self.assertEqual(
                    agent_run_execution_profile_is_contextual(profile),
                    profile == CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
                )
                self.assertFalse(agent_run_execution_profile_is_live_sequential(profile))

    def test_live_conversation_aliases_use_generic_history_profiles(self) -> None:
        self.assertEqual(
            AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
        )
        self.assertEqual(
            AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
        )

    def test_retired_artifact_profile_remains_valid_for_historical_turn_readback(self) -> None:
        historical = replace(
            _queued_turn(),
            execution_profile=(
                AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE
            ),
        )

        self.assertEqual(
            historical.execution_profile,
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE,
        )

    def test_optional_web_presenter_binding_has_a_closed_cross_product(self) -> None:
        sequential_http = _queued_turn(web_presenter_session_id=WEB_PRESENTER_SESSION_ID)

        self.assertEqual(
            sequential_http.web_presenter_session_id,
            WEB_PRESENTER_SESSION_ID,
        )
        self.assertIsNone(_queued_turn().web_presenter_session_id)
        with self.assertRaisesRegex(AgentSessionTurnValidationError, "canonical UUID"):
            replace(
                sequential_http,
                web_presenter_session_id="AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA",
            )
        with self.assertRaisesRegex(
            AgentSessionTurnValidationError,
            "only for local HTTP sequential turns",
        ):
            replace(
                sequential_http,
                execution_profile=AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
            )
        with self.assertRaisesRegex(
            AgentSessionTurnValidationError,
            "only for local HTTP sequential turns",
        ):
            replace(sequential_http, command_origin="local.cli")

    def test_output_artifact_metadata_accepts_eight_mebibytes_and_rejects_plus_one(
        self,
    ) -> None:
        exact = _output_artifact(size_bytes=AGENT_RUN_ARTIFACT_PUBLICATION_MAX_CONTENT_BYTES)

        self.assertEqual(
            exact.size_bytes,
            AGENT_RUN_ARTIFACT_PUBLICATION_MAX_CONTENT_BYTES,
        )
        with self.assertRaises(AgentSessionTurnValidationError):
            _output_artifact(size_bytes=AGENT_RUN_ARTIFACT_PUBLICATION_MAX_CONTENT_BYTES + 1)


def _queued_turn(*, web_presenter_session_id: str | None = None) -> AgentSessionTurnRecord:
    return AgentSessionTurnRecord(
        turn_id="00000000-0000-4000-8000-000000000001",
        conversation_id="00000000-0000-4000-8000-000000000002",
        submitted_message_id="00000000-0000-4000-8000-000000000003",
        submitted_content_object_id="0" * 64,
        selection=AgentSessionTurnSelection(
            preset_id="preset_11111111111111111111111111111111",
            preset_revision="rev_" + "1" * 32,
            preset_display_name="Standard agent",
            agent_provider_id="ai.example.agent.default",
            agent_provider_plugin_id="ai.example.agent",
            model_provider_id="ai.example.model.default",
            model_provider_plugin_id="ai.example.model",
            model_id="example-model",
        ),
        state=AgentSessionTurnState.QUEUED,
        revision=1,
        command_origin="local.http",
        accepted_event_id="00000000-0000-4000-8000-000000000004",
        accepted_event_sequence=1,
        latest_event_id="00000000-0000-4000-8000-000000000004",
        latest_event_sequence=1,
        reason_code="accepted",
        reason="Core durably accepted the turn for execution.",
        created_at="2026-08-28T08:00:00.000Z",
        updated_at="2026-08-28T08:00:00.000Z",
        execution_profile=AGENT_SESSION_SEQUENTIAL_EXECUTION_PROFILE,
        web_presenter_session_id=web_presenter_session_id,
    )


def _output_artifact(*, size_bytes: int) -> AgentSessionTurnOutputArtifact:
    return AgentSessionTurnOutputArtifact(
        position=1,
        artifact_id="00000000-0000-4000-8000-000000000101",
        artifact_version_id="00000000-0000-4000-8000-000000000102",
        content_object_id="1" * 64,
        display_name="generated.png",
        media_type="image/png",
        size_bytes=size_bytes,
    )


if __name__ == "__main__":
    unittest.main()

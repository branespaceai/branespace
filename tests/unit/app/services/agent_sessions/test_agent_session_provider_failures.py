from __future__ import annotations

import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agent_sessions.dtos import (
    AgentSessionTurnSelectionView,
    AgentSessionTurnView,
)
from branespace.app.services.agent_sessions.provider_failures import (
    provider_failure_code_from_validated_agent_run_facts,
    read_agent_session_turn_provider_failure_code,
)
from branespace.kernel.domain.extensions.runtime import Job, Move, Run
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    model_invocation_terminal_payload,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.services.agent_runs import AgentRunFactValidationResult

_SESSION_ID = "11111111-1111-4111-8111-111111111111"
_TURN_ID = "22222222-2222-4222-8222-222222222222"
_AGENT_INVOCATION_ID = "33333333-3333-4333-8333-333333333333"
_JOB_ID = "44444444-4444-4444-8444-444444444444"
_RUN_ID = "55555555-5555-4555-8555-555555555555"
_MOVE_ID = "66666666-6666-4666-8666-666666666666"
_MODEL_INVOCATION_ID = "77777777-7777-4777-8777-777777777777"
_MODEL_PROVIDER_ID = "ai.branespace.provider.test.default"
_MODEL_PROVIDER_PLUGIN_ID = "ai.branespace.provider.test"
_MODEL_ID = "model.test"
_TIMESTAMP = "2026-08-24T10:00:00.000Z"


class AgentSessionProviderFailureProjectionTests(unittest.TestCase):
    def test_exact_linked_terminal_projects_specific_code(self) -> None:
        self.assertEqual(
            provider_failure_code_from_validated_agent_run_facts(
                turn=_turn(),
                facts=_facts(provider_failure_code="timeout"),
            ),
            "timeout",
        )

    def test_exact_linked_legacy_terminal_normalizes_to_generic_code(self) -> None:
        facts = _facts(provider_failure_code="timeout")
        assert facts.terminal_event is not None
        legacy_payload = dict(facts.terminal_event.payload)
        legacy_payload["provider_error_reason"] = "model_provider_failed"
        legacy = replace(
            facts,
            terminal_event=replace(facts.terminal_event, payload=legacy_payload),
        )

        self.assertEqual(
            provider_failure_code_from_validated_agent_run_facts(
                turn=_turn(),
                facts=legacy,
            ),
            "provider_failed",
        )

    def test_unvalidated_foreign_or_malformed_facts_do_not_project_a_code(self) -> None:
        turn = _turn()
        exact = _facts(provider_failure_code="timeout")
        assert exact.terminal_event is not None
        malformed_payload = dict(exact.terminal_event.payload)
        malformed_payload["provider_error_reason"] = "request req_secret_123 failed"
        contradictory_payload = dict(exact.terminal_event.payload)
        contradictory_payload["selected_provider_id"] = "ai.branespace.provider.foreign.default"
        cases = (
            replace(exact, validation_state="invalid"),
            replace(exact, errors=("child model terminal payload is malformed.",)),
            replace(exact, agent_run_invocation_id=_TURN_ID),
            replace(exact, child_model_invocation_id=_TURN_ID),
            replace(
                exact,
                terminal_event=replace(
                    exact.terminal_event,
                    source="foreign.model.invocation",
                ),
            ),
            replace(
                exact,
                terminal_event=replace(
                    exact.terminal_event,
                    payload=contradictory_payload,
                ),
            ),
            replace(
                exact,
                terminal_event=replace(exact.terminal_event, payload=malformed_payload),
            ),
        )
        for facts in cases:
            with self.subTest(facts=facts):
                self.assertIsNone(
                    provider_failure_code_from_validated_agent_run_facts(
                        turn=turn,
                        facts=facts,
                    )
                )

    def test_missing_turn_provenance_and_failed_reads_remain_generic(self) -> None:
        with patch(
            "branespace.app.services.agent_sessions.provider_failures.read_agent_run_facts",
            side_effect=RuntimeError("database unavailable"),
        ):
            self.assertIsNone(
                read_agent_session_turn_provider_failure_code(
                    app_home=Path("/unused"),
                    turn=_turn(),
                )
            )

        without_job = replace(_turn(), job_id=None)
        with patch(
            "branespace.app.services.agent_sessions.provider_failures.read_agent_run_facts"
        ) as reader:
            self.assertIsNone(
                read_agent_session_turn_provider_failure_code(
                    app_home=Path("/unused"),
                    turn=without_job,
                )
            )
            reader.assert_not_called()


def _turn() -> AgentSessionTurnView:
    return AgentSessionTurnView(
        turn_id=_TURN_ID,
        session_id=_SESSION_ID,
        state="failed",
        revision=3,
        selection=AgentSessionTurnSelectionView(
            preset_id="preset_11111111111111111111111111111111",
            preset_revision="rev_11111111111111111111111111111111",
            preset_display_name="Test inference",
            agent_provider_id="ai.branespace.agent.test",
            agent_provider_plugin_id="ai.branespace.agent",
            model_provider_id=_MODEL_PROVIDER_ID,
            model_provider_plugin_id=_MODEL_PROVIDER_PLUGIN_ID,
            model_id=_MODEL_ID,
        ),
        submitted_message_id="88888888-8888-4888-8888-888888888888",
        submitted_text_blocks=("Hello",),
        submitted_content_error=None,
        attachments=(),
        attachment_egress_confirmed=False,
        output_message_id=None,
        output_text_blocks=(),
        output_content_error=None,
        agent_run_invocation_id=_AGENT_INVOCATION_ID,
        job_id=_JOB_ID,
        run_id=_RUN_ID,
        move_id=_MOVE_ID,
        reason_code="bound_model_failed",
        reason="The Agent Run did not complete successfully.",
        accepted_event_sequence=1,
        latest_event_sequence=3,
        created_at=_TIMESTAMP,
        updated_at=_TIMESTAMP,
        started_at=_TIMESTAMP,
        terminal_at=_TIMESTAMP,
    )


def _facts(*, provider_failure_code: str) -> AgentRunFactValidationResult:
    terminal = Event(
        sequence=2,
        id="99999999-9999-4999-8999-999999999999",
        event_type=MODEL_INVOCATION_FAILED_EVENT_TYPE,
        actor_id=_MODEL_PROVIDER_PLUGIN_ID,
        source=MODEL_INVOCATION_EVENT_SOURCE,
        payload=model_invocation_terminal_payload(
            invocation_id=_MODEL_INVOCATION_ID,
            caller_plugin_id="ai.branespace.agent",
            capability_name="model.infer",
            selected_provider_id=_MODEL_PROVIDER_ID,
            selected_provider_plugin_id=_MODEL_PROVIDER_PLUGIN_ID,
            selected_model_id=_MODEL_ID,
            request_schema_id="model.infer.request.v1",
            response_schema_id="model.infer.response.v1",
            provider_class="test",
            data_egress_class="none",
            connection_type_id=None,
            authority_scope_schema_id="model.infer.authority_scope.v1",
            authority_scope_digest="sha256:" + ("a" * 64),
            terminal_state="failed",
            terminal_reason="model_provider_failed",
            provider_error_type="provider_error",
            provider_error_reason=provider_failure_code,
            response_error=None,
            usage_summary={},
            provider_trace_summary={},
            payload_persisted=False,
            response_data_persisted=False,
        ),
        created_at=_TIMESTAMP,
    )
    return AgentRunFactValidationResult(
        validation_state="failed",
        reason_code="bound_model_failed",
        errors=(),
        job=Job(
            id=_JOB_ID,
            job_type="agent.run.model_only.v1",
            state="failed",
            payload={},
            created_at=_TIMESTAMP,
            updated_at=_TIMESTAMP,
        ),
        run=Run(
            id=_RUN_ID,
            job_id=_JOB_ID,
            state="failed",
            created_at=_TIMESTAMP,
            updated_at=_TIMESTAMP,
        ),
        move=Move(
            id=_MOVE_ID,
            run_id=_RUN_ID,
            sequence=1,
            move_type="agent.run.model_inference.v1",
            state="failed",
            payload={},
            created_at=_TIMESTAMP,
            updated_at=_TIMESTAMP,
        ),
        agent_run_invocation_id=_AGENT_INVOCATION_ID,
        child_model_invocation_id=_MODEL_INVOCATION_ID,
        terminal_event=terminal,
    )


if __name__ == "__main__":
    unittest.main()

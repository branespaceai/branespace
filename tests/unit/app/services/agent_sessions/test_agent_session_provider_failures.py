from __future__ import annotations

import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from branespace.app.services.agents.runs.sequential.inspection.inspection import (
    SequentialAgentRunInspection,
    SequentialInspectionSnapshot,
    SequentialMovePrefixSummary,
)
from branespace.app.services.agents.sessions.contracts.dtos import (
    AgentSessionTurnSelectionView,
    AgentSessionTurnView,
)
from branespace.app.services.agents.sessions.projections.provider_failures import (
    AgentSessionProviderFailureCodeReader,
    provider_failure_code_from_validated_agent_run_facts,
    provider_failure_code_from_validated_sequential_inspection,
    read_agent_session_turn_provider_failure_code,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_PROVIDER_ERROR_TYPE,
    CAPABILITY_INVOCATION_PROVIDER_FAILED_REASON,
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    capability_invocation_trace_payload,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contracts import (
    AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
    AGENT_RUN_SEQUENTIAL_MOVE_INSPECTION_ITEM_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_MOVE_PAGE_SCHEMA_ID,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.extensions.runtime import Job, Move, Run
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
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
_SELECTION_EVENT_ID = "88888888-8888-4888-8888-888888888881"
_INTENT_EVENT_ID = "88888888-8888-4888-8888-888888888882"
_STARTED_EVENT_ID = "88888888-8888-4888-8888-888888888883"
_TERMINAL_EVENT_ID = "88888888-8888-4888-8888-888888888884"
_TRACE_EVENT_ID = "88888888-8888-4888-8888-888888888885"
_CLOSURE_EVENT_ID = "88888888-8888-4888-8888-888888888886"
_DELEGATION_ID = "88888888-8888-4888-8888-888888888887"
_MODEL_PROVIDER_ID = "ai.branespace.provider.test.default"
_MODEL_PROVIDER_PLUGIN_ID = "ai.branespace.provider.test"
_MODEL_ID = "model.test"
_TIMESTAMP = "2026-08-24T10:00:00.000Z"
_DIGEST = "sha256:" + ("a" * 64)
_OTHER_DIGEST = "sha256:" + ("b" * 64)


class AgentSessionProviderFailureProjectionTests(unittest.TestCase):
    def test_bound_model_reads_the_same_selected_snapshot_and_reuses_its_head(self):
        provider, storage = _provider()
        with patch(
            "branespace.app.services.agents.sessions.projections.provider_failures.validate_agent_run_facts",
            return_value=_facts(provider_failure_code="timeout"),
        ) as validator:
            reader = AgentSessionProviderFailureCodeReader(storage_provider=provider)
            self.assertEqual(reader(_turn()), "timeout")
            self.assertEqual(reader(_turn()), "timeout")
            validator.assert_called_once_with(
                runtime=storage.runtime,
                events=storage.events,
                relations=storage.relations,
                job_id=_JOB_ID,
            )
            storage.events.head_sequence.return_value = 1
            self.assertEqual(reader(_turn()), "timeout")
            self.assertEqual(validator.call_count, 2)
            storage.sequential_diagnostics.read_failed_model_tail.assert_not_called()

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
        provider, storage = _provider()
        with patch(
            "branespace.app.services.agents.sessions.projections.provider_failures.validate_agent_run_facts",
            side_effect=RuntimeError("database unavailable"),
        ):
            reader = AgentSessionProviderFailureCodeReader(storage_provider=provider)
            self.assertIsNone(reader(_turn()))

        without_job = replace(_turn(), job_id=None)
        with patch(
            "branespace.app.services.agents.sessions.projections.provider_failures.validate_agent_run_facts"
        ) as reader:
            self.assertIsNone(
                read_agent_session_turn_provider_failure_code(
                    storage_session=storage, turn=without_job
                )
            )
            reader.assert_not_called()

    def test_current_sequential_failure_with_null_turn_move_id_projects_exact_code(
        self,
    ) -> None:
        turn = _sequential_turn()
        _, storage = _provider()
        inspection = _sequential_inspection()
        terminal = _sequential_terminal(provider_failure_code="transport_failed")
        trace = _sequential_trace(provider_failure_code="transport_failed")

        self.assertEqual(
            provider_failure_code_from_validated_sequential_inspection(
                turn=turn,
                inspection=inspection,
                terminal_event=terminal,
                trace_event=trace,
            ),
            "transport_failed",
        )
        self.assertEqual(
            provider_failure_code_from_validated_sequential_inspection(
                turn=turn,
                inspection=_sequential_inspection(
                    move_count=257,
                    after_sequence=256,
                    page_limit=1,
                ),
                terminal_event=terminal,
                trace_event=trace,
            ),
            "transport_failed",
        )
        with patch(
            "branespace.app.services.agents.sessions.projections.provider_failures."
            "_read_sequential_turn_provider_failure_code",
            return_value="transport_failed",
        ) as sequential_reader:
            self.assertEqual(
                read_agent_session_turn_provider_failure_code(
                    storage_session=storage,
                    turn=turn,
                ),
                "transport_failed",
            )
        sequential_reader.assert_called_once_with(storage_session=storage, turn=turn)

    def test_sequential_failure_read_uses_one_bounded_tail_snapshot(self) -> None:
        turn = _sequential_turn()
        terminal = _sequential_terminal(provider_failure_code="transport_failed")
        trace = _sequential_trace(provider_failure_code="transport_failed")
        rows = SimpleNamespace(tail=SimpleNamespace(events=(terminal, trace)))
        tail = SimpleNamespace(move=SimpleNamespace(sequence=1_000))
        snapshot = SequentialInspectionSnapshot(
            job=object(),  # type: ignore[arg-type]
            run=object(),  # type: ignore[arg-type]
            delegation=object(),  # type: ignore[arg-type]
            moves=SequentialMovePrefixSummary(
                observed_total=1_000,
                completed_prefix_count=999,
                failed_tail=tail,  # type: ignore[arg-type]
                active_move=None,
                items=(),
                next_after_sequence=None,
            ),
            success_trace=None,
            terminal_closure=None,
            success_trace_count=0,
            terminal_closure_count=1,
            worker_custody_state="terminated_proven",
            observation_lane_state="disabled",
            observation_fact_count=0,
            resource_quarantined=False,
        )
        provider, storage = _provider()
        storage.sequential_diagnostics.read_failed_model_tail.return_value = rows
        inspector = MagicMock()
        inspector.inspect.return_value = _sequential_inspection(
            move_count=1_000,
            after_sequence=999,
            page_limit=1,
        )

        with (
            patch(
                "branespace.app.services.agents.sessions.projections.provider_failures."
                "sequential_inspection_snapshot_from_rows",
                return_value=snapshot,
            ) as snapshot_from_rows,
            patch(
                "branespace.app.services.agents.sessions.projections.provider_failures."
                "SequentialAgentRunInspector",
                return_value=inspector,
            ),
        ):
            code_reader = AgentSessionProviderFailureCodeReader(storage_provider=provider)
            self.assertEqual(
                code_reader(turn),
                "transport_failed",
            )
            self.assertEqual(
                code_reader(turn),
                "transport_failed",
            )

        storage.sequential_diagnostics.read_failed_model_tail.assert_called_once()
        call = storage.sequential_diagnostics.read_failed_model_tail.call_args.kwargs
        self.assertEqual(call["job_id"], _JOB_ID)
        self.assertEqual(
            call["vocabulary"].model_move_type, AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE
        )
        snapshot_from_rows.assert_called_once_with(rows)
        inspector.inspect.assert_called_once_with(
            job_id=_JOB_ID,
            after_sequence=999,
            page_limit=1,
        )

    def test_provider_failure_cache_reuses_none_and_invalidates_changed_turn(
        self,
    ) -> None:
        provider, storage = _provider()
        turn = _sequential_turn()
        changed_turn = replace(
            turn,
            revision=turn.revision + 1,
            latest_event_sequence=turn.latest_event_sequence + 1,
        )
        with patch(
            "branespace.app.services.agents.sessions.projections.provider_failures."
            "read_agent_session_turn_provider_failure_code",
            side_effect=(None, "timeout"),
        ) as uncached_reader:
            code_reader = AgentSessionProviderFailureCodeReader(storage_provider=provider)
            self.assertIsNone(code_reader(turn))
            self.assertIsNone(code_reader(turn))
            self.assertEqual(code_reader(changed_turn), "timeout")
            self.assertEqual(code_reader(changed_turn), "timeout")

        self.assertEqual(uncached_reader.call_count, 2)
        uncached_reader.assert_any_call(storage_session=storage, turn=turn)
        uncached_reader.assert_any_call(storage_session=storage, turn=changed_turn)

    def test_provider_failure_cache_evicts_least_recently_used_entry(self) -> None:
        provider, storage = _provider()
        turn = _sequential_turn()
        first_turn = replace(
            turn,
            turn_id="turn-0",
            revision=0,
            latest_event_sequence=0,
        )
        with patch(
            "branespace.app.services.agents.sessions.projections.provider_failures."
            "read_agent_session_turn_provider_failure_code",
            return_value="timeout",
        ) as uncached_reader:
            code_reader = AgentSessionProviderFailureCodeReader(storage_provider=provider)
            for index in range(513):
                self.assertEqual(
                    code_reader(
                        replace(
                            turn,
                            turn_id=f"turn-{index}",
                            revision=index,
                            latest_event_sequence=index,
                        )
                    ),
                    "timeout",
                )
            self.assertEqual(code_reader(first_turn), "timeout")

        self.assertEqual(uncached_reader.call_count, 514)

    def test_sequential_projection_rejects_malformed_or_foreign_lineage(self) -> None:
        turn = _sequential_turn()
        inspection = _sequential_inspection()
        terminal = _sequential_terminal(provider_failure_code="transport_failed")
        trace = _sequential_trace(provider_failure_code="transport_failed")

        malformed_payload = dict(terminal.payload)
        malformed_payload["provider_error_reason"] = "request req_secret_123 failed"
        foreign_terminal_payload = dict(terminal.payload)
        foreign_terminal_payload["selected_provider_id"] = "ai.branespace.provider.foreign.default"
        contradictory_trace_payload = dict(trace.payload)
        contradictory_trace_payload["provider_error_reason"] = "timeout"
        cases = (
            (
                _sequential_inspection(invocation_id=_TURN_ID),
                terminal,
                trace,
            ),
            (
                inspection,
                replace(terminal, payload=malformed_payload),
                trace,
            ),
            (
                inspection,
                replace(terminal, payload=foreign_terminal_payload),
                trace,
            ),
            (
                inspection,
                terminal,
                replace(trace, payload=contradictory_trace_payload),
            ),
            (
                inspection,
                terminal,
                replace(trace, source="foreign.capability.invocation"),
            ),
        )
        for candidate_inspection, candidate_terminal, candidate_trace in cases:
            with self.subTest(
                inspection=candidate_inspection,
                terminal=candidate_terminal,
                trace=candidate_trace,
            ):
                self.assertIsNone(
                    provider_failure_code_from_validated_sequential_inspection(
                        turn=turn,
                        inspection=candidate_inspection,
                        terminal_event=candidate_terminal,
                        trace_event=candidate_trace,
                    )
                )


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
        output_artifacts=(),
        output_artifacts_error=None,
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


def _sequential_turn() -> AgentSessionTurnView:
    return replace(
        _turn(),
        move_id=None,
        reason_code="model_inference_failed",
        reason="The sequential Agent Run did not complete this turn.",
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


def _sequential_inspection(
    *,
    invocation_id: str = _AGENT_INVOCATION_ID,
    move_count: int = 1,
    after_sequence: int = 0,
    page_limit: int = 256,
) -> SequentialAgentRunInspection:
    move_item = {
        "schema_id": AGENT_RUN_SEQUENTIAL_MOVE_INSPECTION_ITEM_SCHEMA_ID,
        "schema_version": 1,
        "move_id": _MOVE_ID,
        "sequence": move_count,
        "move_type": AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
        "state": "failed",
        "selection_event_id": _SELECTION_EVENT_ID,
        "intent_event_id": _INTENT_EVENT_ID,
        "started_event_id": _STARTED_EVENT_ID,
        "terminal_event_id": _TERMINAL_EVENT_ID,
        "trace_event_id": _TRACE_EVENT_ID,
        "relation_id": None,
        "validation_state": "valid",
        "reason_code": "failed_tail",
    }
    move_page = {
        "schema_id": AGENT_RUN_SEQUENTIAL_MOVE_PAGE_SCHEMA_ID,
        "schema_version": 1,
        "job_id": _JOB_ID,
        "run_id": _RUN_ID,
        "after_sequence": after_sequence,
        "page_limit": page_limit,
        "observed_total": move_count,
        "items": [move_item],
        "next_after_sequence": None,
    }
    return SequentialAgentRunInspection(
        classification="failed",
        reason_code="model_inference_failed",
        record={
            "invocation_id": invocation_id,
            "job_id": _JOB_ID,
            "run_id": _RUN_ID,
            "execution_profile": AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
            "memory_mode": "disabled",
            "job_state": "failed",
            "run_state": "failed",
            "binding_digest": _DIGEST,
            "authority_scope_digest": _OTHER_DIGEST,
            "delegation_id": _DELEGATION_ID,
            "delegation_scope_digest": _DIGEST,
            "delegation_state": "closed",
            "delegation_revision": 2,
            "delegation_terminal_reason": "run_failed",
            "worker_custody_state": "terminated_proven",
            "agent_worker_trust_class": "trusted_local_plugin",
            "plugin_code_containment": "none",
            "move_count": move_count,
            "active_move_id": None,
            "active_move_sequence": None,
            "pending_computer_approval_id": None,
            "pending_computer_approval_state": None,
            "success_trace_event_id": None,
            "terminal_closure_event_id": _CLOSURE_EVENT_ID,
            "observation_lane_state": "disabled",
            "resource_quarantined": False,
            "move_page": move_page,
        },
    )


def _sequential_terminal(*, provider_failure_code: str) -> Event:
    return Event(
        sequence=4,
        id=_TERMINAL_EVENT_ID,
        event_type=MODEL_INVOCATION_FAILED_EVENT_TYPE,
        actor_id="ai.branespace.agent",
        source=MODEL_INVOCATION_EVENT_SOURCE,
        payload=model_invocation_terminal_payload(
            invocation_id=_MODEL_INVOCATION_ID,
            caller_plugin_id="ai.branespace.agent",
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            selected_provider_id=_MODEL_PROVIDER_ID,
            selected_provider_plugin_id=_MODEL_PROVIDER_PLUGIN_ID,
            selected_model_id=_MODEL_ID,
            request_schema_id="model.infer.request.v1",
            response_schema_id="model.infer.response.v1",
            provider_class="test",
            data_egress_class="none",
            connection_type_id=None,
            authority_scope_schema_id="model.infer.authority_scope.v1",
            authority_scope_digest=_DIGEST,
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


def _sequential_trace(*, provider_failure_code: str) -> Event:
    return Event(
        sequence=5,
        id=_TRACE_EVENT_ID,
        event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
        actor_id="ai.branespace.agent",
        source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
        payload=capability_invocation_trace_payload(
            invocation_id=_MODEL_INVOCATION_ID,
            command_name="capability.invoke",
            command_origin="local.http",
            caller_plugin_id="ai.branespace.agent",
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            requested_provider_id=_MODEL_PROVIDER_ID,
            selected_provider_id=_MODEL_PROVIDER_ID,
            selected_provider_plugin_id=_MODEL_PROVIDER_PLUGIN_ID,
            selected_capability_name=MODEL_INFER_CAPABILITY_NAME,
            selected_risk_class="high",
            invocation_state="provider_failed",
            invocation_reason=CAPABILITY_INVOCATION_PROVIDER_FAILED_REASON,
            provider_error_type=CAPABILITY_INVOCATION_PROVIDER_ERROR_TYPE,
            provider_error_reason=provider_failure_code,
            response_error=None,
            payload_persisted=False,
            response_data_persisted=False,
        ),
        created_at=_TIMESTAMP,
    )


if __name__ == "__main__":
    unittest.main()


def _provider():
    provider, storage = MagicMock(), MagicMock()
    provider.session.return_value.__enter__.return_value = storage
    storage.history.require_current.return_value = "fixture-history"
    storage.events.head_sequence.return_value = 0
    return provider, storage

from __future__ import annotations

import unittest

from branespace.kernel.domain.agents.runs.agent_run_facts import (
    agent_run_model_inference_relation,
    validate_agent_run_model_inference_relation,
    validate_agent_run_model_inference_relation_participants,
)
from branespace.kernel.domain.agents.runs.agent_run_outcomes import (
    AgentRunTerminalWriteStage,
    agent_run_failure_terminal_shapes,
    agent_run_failure_terminal_stage_allows_degraded_retry,
    classify_agent_run_handler_outcome,
    classify_agent_run_success_terminal_write_failure,
    select_agent_run_failure_reason,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_FAILURE_REASON_PRECEDENCE,
    AGENT_RUN_OUTCOME_UNKNOWN,
    CORE_MOVE_ATTEMPTED_MODEL_INFERENCE_RELATION_TYPE,
    AgentRunContractValidationError,
)
from branespace.kernel.domain.substrate.branes import (
    Relation,
    RelationParticipant,
    RelationTargetType,
)
from tests.support.agents.runs.contracts import (
    valid_relation_participants,
)


class AgentRunRelationAndFailurePrecedenceTests(unittest.TestCase):
    def test_relation_builder_emits_exact_five_participant_contract(self) -> None:
        participants = valid_relation_participants()
        relation = agent_run_model_inference_relation(
            relation_id="relation-1",
            source_event_id="relation-created-event-1",
            created_at="2026-07-10T12:00:00Z",
            move_id="move-1",
            model_inference_intent_event_id="intent-event-1",
            model_invocation_started_event_id="started-event-1",
            model_invocation_terminal_event_id="terminal-event-1",
            model_inference_trace_event_id="trace-event-1",
        )

        self.assertEqual(relation.participants, participants)
        self.assertEqual(relation.relation_type, CORE_MOVE_ATTEMPTED_MODEL_INFERENCE_RELATION_TYPE)
        self.assertEqual(relation.schema_version, 1)
        self.assertIs(validate_agent_run_model_inference_relation(relation), relation)
        self.assertEqual(
            tuple(
                (participant.position, participant.role, participant.target_type.value)
                for participant in participants
            ),
            (
                (1, "move", "move"),
                (2, "model_inference_intent_event", "event"),
                (3, "model_invocation_started_event", "event"),
                (4, "model_invocation_terminal_event", "event"),
                (5, "model_inference_trace_event", "event"),
            ),
        )

    def test_relation_validator_rejects_wrong_count_role_type_position_and_reuse(self) -> None:
        participants = valid_relation_participants()
        invalid = (
            participants[:-1],
            (
                RelationParticipant(
                    role="wrong",
                    target_type=RelationTargetType.MOVE,
                    target_id="move-1",
                    position=1,
                ),
                *participants[1:],
            ),
            (
                RelationParticipant(
                    role="move",
                    target_type=RelationTargetType.EVENT,
                    target_id="move-1",
                    position=1,
                ),
                *participants[1:],
            ),
            (
                participants[0],
                RelationParticipant(
                    role="model_inference_intent_event",
                    target_type=RelationTargetType.EVENT,
                    target_id="intent-event-1",
                    position=3,
                ),
                *participants[2:],
            ),
            (
                *participants[:-1],
                RelationParticipant(
                    role="model_inference_trace_event",
                    target_type=RelationTargetType.EVENT,
                    target_id="terminal-event-1",
                    position=5,
                ),
            ),
        )
        for case in invalid:
            with self.assertRaises(AgentRunContractValidationError):
                validate_agent_run_model_inference_relation_participants(case)

        wrong_type_relation = Relation(
            id="relation-1",
            relation_type="other.relation",
            participants=participants,
            source_event_id="source-event",
            created_at="2026-07-10T12:00:00Z",
        )
        wrong_schema_relation = Relation(
            id="relation-2",
            relation_type=CORE_MOVE_ATTEMPTED_MODEL_INFERENCE_RELATION_TYPE,
            participants=participants,
            source_event_id="source-event",
            created_at="2026-07-10T12:00:00Z",
            schema_version=2,
        )
        for relation in (wrong_type_relation, wrong_schema_relation):
            with self.assertRaises(AgentRunContractValidationError):
                validate_agent_run_model_inference_relation(relation)

    def test_failure_precedence_is_exact_and_deterministic(self) -> None:
        expected = (
            "bound_model_cardinality_violated",
            "bound_model_not_attempted",
            "bound_model_authority_denied",
            "bound_model_request_invalid",
            "bound_model_unavailable",
            "bound_model_provenance_invalid",
            "bound_model_response_invalid",
            "bound_model_failed",
            "agent_authority_denied",
            "agent_provider_failed",
            "agent_provider_result_invalid",
            "agent_terminal_provenance_failed",
            "agent_terminalization_failed",
        )
        self.assertEqual(AGENT_RUN_FAILURE_REASON_PRECEDENCE, expected)
        self.assertEqual(select_agent_run_failure_reason(expected), expected[0])
        for reason in expected:
            self.assertEqual(select_agent_run_failure_reason({reason: True}), reason)
        self.assertEqual(
            select_agent_run_failure_reason(
                {"agent_provider_failed": True, "bound_model_not_attempted": True}
            ),
            "bound_model_not_attempted",
        )

    def test_failure_precedence_rejects_empty_unknown_and_wrong_type_predicates(self) -> None:
        invalid = (
            {},
            set(),
            {"unknown": True},
            {"agent_provider_failed": 1},
            "agent_provider_failed",
            (7,),
        )
        for predicates in invalid:
            with self.assertRaises(AgentRunContractValidationError):
                select_agent_run_failure_reason(predicates)  # type: ignore[arg-type]

    def test_handler_outcome_classification_is_closed_and_fail_closed(self) -> None:
        cases = (
            (
                {
                    "cardinality_violated": True,
                    "attempt_state": AGENT_RUN_OUTCOME_UNKNOWN,
                    "provider_failed": True,
                    "provider_result_valid": False,
                },
                (AGENT_RUN_OUTCOME_UNKNOWN, None),
            ),
            (
                {
                    "cardinality_violated": True,
                    "attempt_state": "succeeded",
                    "provider_failed": False,
                    "provider_result_valid": True,
                },
                ("failed", "bound_model_cardinality_violated"),
            ),
            (
                {
                    "cardinality_violated": False,
                    "attempt_state": None,
                    "provider_failed": False,
                    "provider_result_valid": False,
                },
                ("failed", "bound_model_not_attempted"),
            ),
            (
                {
                    "cardinality_violated": False,
                    "attempt_state": None,
                    "provider_failed": True,
                    "provider_result_valid": False,
                },
                ("failed", "agent_provider_failed"),
            ),
            (
                {
                    "cardinality_violated": False,
                    "attempt_state": "authority_denied",
                    "provider_failed": True,
                    "provider_result_valid": False,
                },
                ("failed", "bound_model_authority_denied"),
            ),
            (
                {
                    "cardinality_violated": False,
                    "attempt_state": "request_invalid",
                    "provider_failed": True,
                    "provider_result_valid": False,
                },
                ("failed", "bound_model_request_invalid"),
            ),
            (
                {
                    "cardinality_violated": False,
                    "attempt_state": "unavailable",
                    "provider_failed": True,
                    "provider_result_valid": False,
                },
                ("failed", "bound_model_unavailable"),
            ),
            (
                {
                    "cardinality_violated": False,
                    "attempt_state": "provenance_invalid",
                    "provider_failed": True,
                    "provider_result_valid": False,
                },
                ("failed", "bound_model_provenance_invalid"),
            ),
            (
                {
                    "cardinality_violated": False,
                    "attempt_state": "response_invalid",
                    "provider_failed": True,
                    "provider_result_valid": False,
                },
                ("failed", "bound_model_response_invalid"),
            ),
            (
                {
                    "cardinality_violated": False,
                    "attempt_state": "failed",
                    "provider_failed": True,
                    "provider_result_valid": False,
                },
                ("failed", "bound_model_failed"),
            ),
            (
                {
                    "cardinality_violated": False,
                    "attempt_state": "succeeded",
                    "provider_failed": True,
                    "provider_result_valid": False,
                },
                ("failed", "agent_provider_failed"),
            ),
            (
                {
                    "cardinality_violated": False,
                    "attempt_state": "succeeded",
                    "provider_failed": False,
                    "provider_result_valid": False,
                },
                ("failed", "agent_provider_result_invalid"),
            ),
            (
                {
                    "cardinality_violated": False,
                    "attempt_state": "succeeded",
                    "provider_failed": False,
                    "provider_result_valid": True,
                },
                ("succeeded", None),
            ),
        )
        for inputs, expected in cases:
            with self.subTest(inputs=inputs):
                outcome = classify_agent_run_handler_outcome(**inputs)
                self.assertEqual((outcome.state, outcome.failure_reason), expected)

        for field_name in ("cardinality_violated", "provider_failed", "provider_result_valid"):
            invalid = {
                "cardinality_violated": False,
                "attempt_state": "succeeded",
                "provider_failed": False,
                "provider_result_valid": True,
                field_name: 1,
            }
            with self.subTest(field=field_name), self.assertRaises(AgentRunContractValidationError):
                classify_agent_run_handler_outcome(**invalid)
        for attempt_state in ("unknown-private-state", 7):
            with (
                self.subTest(attempt_state=attempt_state),
                self.assertRaises(AgentRunContractValidationError),
            ):
                classify_agent_run_handler_outcome(
                    cardinality_violated=False,
                    attempt_state=attempt_state,
                    provider_failed=False,
                    provider_result_valid=True,
                )

    def test_failure_terminal_shape_order_is_domain_owned_and_exact(self) -> None:
        self.assertEqual(
            tuple(
                (shape.include_relation, shape.include_trace)
                for shape in agent_run_failure_terminal_shapes(relation_eligible=True)
            ),
            ((True, True), (False, True), (False, False)),
        )
        self.assertEqual(
            tuple(
                (shape.include_relation, shape.include_trace)
                for shape in agent_run_failure_terminal_shapes(relation_eligible=False)
            ),
            ((False, True), (False, False)),
        )
        with self.assertRaises(AgentRunContractValidationError):
            agent_run_failure_terminal_shapes(relation_eligible=1)  # type: ignore[arg-type]
        self.assertEqual(
            classify_agent_run_success_terminal_write_failure(
                AgentRunTerminalWriteStage.PROVENANCE
            ),
            "agent_terminal_provenance_failed",
        )
        self.assertEqual(
            classify_agent_run_success_terminal_write_failure(
                AgentRunTerminalWriteStage.TERMINALIZATION
            ),
            "agent_terminalization_failed",
        )
        self.assertTrue(
            agent_run_failure_terminal_stage_allows_degraded_retry(
                AgentRunTerminalWriteStage.RELATION
            )
        )
        self.assertTrue(
            agent_run_failure_terminal_stage_allows_degraded_retry(AgentRunTerminalWriteStage.TRACE)
        )
        self.assertFalse(
            agent_run_failure_terminal_stage_allows_degraded_retry(
                AgentRunTerminalWriteStage.CLOSURE
            )
        )
        with self.assertRaises(AgentRunContractValidationError):
            classify_agent_run_success_terminal_write_failure(AgentRunTerminalWriteStage.TRACE)
        with self.assertRaises(AgentRunContractValidationError):
            agent_run_failure_terminal_stage_allows_degraded_retry("trace")  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()

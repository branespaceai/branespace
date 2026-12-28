from __future__ import annotations

import unittest

from branespace.kernel.domain.agents.runs.agent_run_facts import (
    agent_run_model_inference_relation,
    validate_agent_run_model_inference_relation,
)
from branespace.kernel.domain.agents.runs.agent_run_outcomes import (
    select_agent_run_failure_reason,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    CORE_MOVE_ATTEMPTED_MODEL_INFERENCE_RELATION_TYPE,
    AgentRunContractValidationError,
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


if __name__ == "__main__":
    unittest.main()

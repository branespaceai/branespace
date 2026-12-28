from __future__ import annotations

import unittest
import uuid

from branespace.kernel.domain.memory.memory_operation_authority import (
    MemoryRecallAuthorityScope,
)
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_EVENT_SOURCE,
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    memory_operation_intent_payload,
)
from branespace.kernel.services.agent_runs.facts import (
    MEMORY_SELECTION_PROVENANCE_INVALID_REASON,
    agent_run_initialized_prefix_matches,
    agent_run_memory_selection_prefix_matches,
)
from tests.support.agents.memory_aware.facts import (
    _append_observe_facts,
    _Fixture,
)


def _append_undiscriminated_intent(fixture):
    fixture.append(
        MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
        fixture.job.payload["agent_provider_plugin_id"],
        MEMORY_OPERATION_EVENT_SOURCE,
        {
            "operation_id": str(uuid.uuid4()),
            "parent_operation_id": fixture.invocation_id,
        },
    )


class MemoryAwareAgentRunFactTests(unittest.TestCase):
    def test_partial_recall_is_interrupted_but_not_the_initialized_prefix(self) -> None:
        fixture = _Fixture.build(recall_required=(True,))
        fixture.append_recall_intent(0)
        facts = fixture.validate()
        self.assertEqual(facts.validation_state, "interrupted")
        self.assertEqual(len(facts.memory_recall_events), 1)
        self.assertIsNone(facts.memory_selection_event)
        self.assertFalse(agent_run_initialized_prefix_matches(facts, identity=fixture.identity))

    def test_optional_failed_accepts_all_restart_uncertainty_forms(self) -> None:
        for optional_form in ("none", "intent", "failed", "outcome_unknown", "success"):
            with self.subTest(optional_form=optional_form):
                fixture = _Fixture.build(recall_required=(True, False))
                fixture.append_recall_intent(0)
                fixture.append_recall_outcome(0, outcome_state="success", recall_item_count=2)
                if optional_form != "none":
                    fixture.append_recall_intent(1)
                if optional_form == "failed":
                    fixture.append_recall_outcome(1, outcome_state="failed")
                elif optional_form == "outcome_unknown":
                    fixture.append_recall_outcome(1, outcome_state="outcome_unknown")
                elif optional_form == "success":
                    fixture.append_recall_outcome(
                        1,
                        outcome_state="success",
                        recall_item_count=3,
                    )
                fixture.append_selection(
                    recall_attempted=True,
                    slots=(
                        fixture.selection_slot(0, "contributed", recalled=2, selected=1),
                        fixture.selection_slot(1, "optional_failed"),
                    ),
                )
                facts = fixture.validate()
                self.assertEqual(facts.validation_state, "interrupted", facts.errors)
                self.assertIsNotNone(facts.memory_selection_event)

    def test_raw_recall_schema_discriminator_catches_forged_capability(self) -> None:
        fixture = _Fixture.build(recall_required=(True,))
        binding = fixture.recall_binding(0)
        scope = MemoryRecallAuthorityScope.from_binding(binding)
        payload = dict(
            memory_operation_intent_payload(
                operation_id=str(uuid.uuid4()),
                parent_operation_id=fixture.invocation_id,
                binding=binding,
                authority_scope=scope,
            )
        )
        payload["capability_name"] = "memory.observe"
        fixture.append(
            MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
            fixture.job.payload["agent_provider_plugin_id"],
            MEMORY_OPERATION_EVENT_SOURCE,
            payload,
        )

        facts = fixture.validate()

        self.assertEqual(facts.validation_state, "invalid")
        self.assertEqual(facts.reason_code, MEMORY_SELECTION_PROVENANCE_INVALID_REASON)
        self.assertFalse(agent_run_initialized_prefix_matches(facts, identity=fixture.identity))

    def test_same_parent_preterminal_undiscriminated_memory_intent_contaminates_prefix(
        self,
    ) -> None:
        fixture = _Fixture.build(recall_required=(), observe_count=0)
        _append_undiscriminated_intent(fixture)
        selection = fixture.append_selection(recall_attempted=True, slots=())

        self.assert_contaminated_selection(fixture, selection)

    def assert_contaminated_selection(self, fixture, selection):
        facts = fixture.validate()
        self.assert_non_recall_order_error(facts)
        self.assertFalse(
            agent_run_memory_selection_prefix_matches(
                facts,
                identity=fixture.identity,
                expected_selection_event=selection,
            )
        )

    def assert_non_recall_order_error(self, facts):
        self.assertEqual(facts.validation_state, "invalid")
        self.assertEqual(facts.reason_code, MEMORY_SELECTION_PROVENANCE_INVALID_REASON)
        self.assertIn(
            "same-parent non-Recall Memory operation facts must follow "
            "the terminal agent lifecycle.",
            facts.errors,
        )

    def test_same_parent_memory_operation_before_terminal_suffix_remains_contamination(
        self,
    ) -> None:
        fixture = _Fixture.build(recall_required=(), observe_count=1)
        selection = fixture.append_selection(recall_attempted=True, slots=())
        fixture.append_successful_model_chain(selection_event_id=selection.id)
        _append_observe_facts(fixture, include_outcome=True)
        fixture.append_completed_terminal()

        self.assert_non_recall_order_error(fixture.validate())

    def test_malformed_recall_is_sanitized_and_not_returned_as_canonical_fact(self) -> None:
        private_value = "PRIVATE-SEMANTIC-MEMORY-CONTENT"
        fixture = _Fixture.build(recall_required=(True,))
        fixture.append(
            MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
            fixture.job.payload["agent_provider_plugin_id"],
            MEMORY_OPERATION_EVENT_SOURCE,
            {
                "capability_name": "memory.recall",
                "parent_operation_id": fixture.invocation_id,
                "semantic_payload": private_value,
            },
        )

        facts = fixture.validate()

        self.assertEqual(facts.validation_state, "invalid")
        self.assertEqual(facts.reason_code, MEMORY_SELECTION_PROVENANCE_INVALID_REASON)
        self.assertEqual(facts.memory_recall_events, ())
        self.assertNotIn(private_value, repr(facts))

    def test_failed_shape_accepts_partial_recall_and_exact_memory_closure(self) -> None:
        fixture = _Fixture.build(recall_required=(True,))
        fixture.append_recall_intent(0)
        fixture.append_failed_terminal(
            failure_reason="memory_recall_failed",
            memory_selection_recorded=False,
        )

        facts = fixture.validate()

        self.assertEqual(facts.validation_state, "failed", facts.errors)
        self.assertEqual(facts.reason_code, "memory_recall_failed")
        self.assertEqual(len(facts.memory_recall_events), 1)
        self.assertIsNone(facts.memory_selection_event)

    def test_memory_failure_precedence_cannot_be_masked_by_later_agent_failure(self) -> None:
        recall_failure = _Fixture.build(recall_required=(True,))
        recall_failure.append_recall_intent(0, actor_id="ai.example.foreign")
        recall_failure.append_failed_terminal(
            failure_reason="memory_recall_failed",
            memory_selection_recorded=False,
        )
        masked = _Fixture.build(recall_required=(True,))
        masked.append_recall_intent(0, actor_id="ai.example.foreign")
        masked.append_failed_terminal(
            failure_reason="agent_provider_failed",
            memory_selection_recorded=False,
        )

        recall_facts = recall_failure.validate()
        masked_facts = masked.validate()

        self.assertEqual(recall_facts.validation_state, "failed", recall_facts.errors)
        self.assertEqual(recall_facts.reason_code, "memory_recall_failed")
        self.assertIn("Memory Recall operation actor is invalid.", recall_facts.errors)
        self.assertEqual(masked_facts.validation_state, "invalid")
        self.assertIn(
            "failure closure reason violates observable durable-fact precedence.",
            masked_facts.errors,
        )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()

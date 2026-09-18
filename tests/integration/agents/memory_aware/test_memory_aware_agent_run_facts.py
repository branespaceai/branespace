from __future__ import annotations

import unittest
import uuid

from branespace.kernel.domain.agents.runs.agent_run_facts import (
    agent_run_move_metadata_payload,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_MODEL_INFERENCE_RELATION_SCHEMA_VERSION,
    AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
)
from branespace.kernel.domain.extensions.runtime import (
    Move,
)
from branespace.kernel.domain.memory.memory_operation_authority import (
    MemoryRecallAuthorityScope,
)
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_EVENT_SOURCE,
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
    MEMORY_RECALL_SUCCEEDED_REASON,
    memory_operation_intent_payload,
    memory_operation_outcome_payload,
)
from branespace.kernel.domain.substrate.branes import (
    RELATION_CREATED_EVENT_TYPE,
    RELATION_EVENT_SOURCE,
    Relation,
    RelationParticipant,
    RelationTargetType,
    relation_participants_payload,
)
from branespace.kernel.services.agent_runs.facts import (
    AGENT_RUN_COMPLETED_REASON,
    AGENT_RUN_INTERRUPTED_REASON,
    MEMORY_SELECTION_PROVENANCE_INVALID_REASON,
    agent_run_initialized_prefix_matches,
    agent_run_memory_selection_prefix_matches,
    classify_agent_run_terminal_eligibility,
)
from tests.support.agents.memory_aware.facts import (
    _CREATED_AT,
    _append_observe_facts,
    _Fixture,
)


class MemoryAwareAgentRunFactTests(unittest.TestCase):
    def test_memory_aware_job_rejects_model_only_move_metadata(self) -> None:
        fixture = _Fixture.build(recall_required=())
        move_payload = fixture.move.payload
        fixture.move = Move(
            id=fixture.move.id,
            run_id=fixture.move.run_id,
            sequence=fixture.move.sequence,
            move_type=fixture.move.move_type,
            state=fixture.move.state,
            payload=agent_run_move_metadata_payload(
                agent_run_invocation_id=fixture.invocation_id,
                agent_provider_id=move_payload["agent_provider_id"],
                agent_provider_plugin_id=move_payload["agent_provider_plugin_id"],
                model_provider_id=move_payload["model_provider_id"],
                model_provider_plugin_id=move_payload["model_provider_plugin_id"],
                selected_model_id=move_payload["selected_model_id"],
                binding_digest=move_payload["binding_digest"],
                model_authority_scope_digest=move_payload["model_authority_scope_digest"],
            ),
            created_at=fixture.move.created_at,
            updated_at=fixture.move.updated_at,
        )
        facts = fixture.validate()
        self.assertEqual(facts.validation_state, "invalid")
        self.assertIn("agent run move metadata is malformed.", facts.errors)

    def test_skipped_and_attempted_zero_lane_selection_are_distinct_valid_prefixes(self) -> None:
        for recall_attempted in (False, True):
            with self.subTest(recall_attempted=recall_attempted):
                fixture = _Fixture.build(recall_required=())
                fixture.append_selection(recall_attempted=recall_attempted, slots=())
                facts = fixture.validate()
                self.assertEqual(facts.validation_state, "interrupted")
                self.assertEqual(facts.reason_code, AGENT_RUN_INTERRUPTED_REASON)
                self.assertIsNotNone(facts.memory_selection_event)
                self.assertEqual(facts.memory_recall_events, ())
                self.assertFalse(
                    agent_run_initialized_prefix_matches(facts, identity=fixture.identity)
                )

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

    def test_valid_empty_requires_one_successful_zero_item_outcome(self) -> None:
        fixture = _Fixture.build(recall_required=(True,))
        fixture.append_recall_intent(0)
        fixture.append_recall_outcome(0, outcome_state="success", recall_item_count=0)
        fixture.append_selection(
            recall_attempted=True,
            slots=(fixture.selection_slot(0, "valid_empty"),),
        )

        facts = fixture.validate()

        self.assertEqual(facts.validation_state, "interrupted", facts.errors)

    def test_foreign_recall_identity_and_recall_after_selection_are_provenance_invalid(
        self,
    ) -> None:
        foreign = _Fixture.build(recall_required=(True,))
        foreign.append_recall_intent(0, actor_id="ai.example.foreign")
        foreign.append_selection(
            recall_attempted=True,
            slots=(foreign.selection_slot(0, "contributed", recalled=1, selected=1),),
        )
        misplaced = _Fixture.build(recall_required=(True,))
        misplaced.append_selection(
            recall_attempted=True,
            slots=(misplaced.selection_slot(0, "contributed", recalled=1, selected=1),),
        )
        misplaced.append_recall_intent(0)
        misplaced.append_recall_outcome(0, outcome_state="success", recall_item_count=1)

        for fixture in (foreign, misplaced):
            with self.subTest(events=len(fixture.events)):
                facts = fixture.validate()
                self.assertEqual(facts.validation_state, "invalid")
                self.assertEqual(
                    facts.reason_code,
                    MEMORY_SELECTION_PROVENANCE_INVALID_REASON,
                )
        self.assertEqual(foreign.validate().memory_recall_events, ())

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

    def test_seeded_recall_operation_rejects_forged_parent_lineage(self) -> None:
        fixture = _Fixture.build(recall_required=(True,))
        fixture.append_recall_intent(0)
        binding = fixture.recall_binding(0)
        scope = MemoryRecallAuthorityScope.from_binding(binding)
        fixture.append(
            MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
            fixture.job.payload["agent_provider_plugin_id"],
            MEMORY_OPERATION_EVENT_SOURCE,
            memory_operation_outcome_payload(
                operation_id=fixture.recall_operation_ids[0],
                parent_operation_id=str(uuid.uuid4()),
                binding=binding,
                authority_scope=scope,
                outcome_state="success",
                outcome_reason=MEMORY_RECALL_SUCCEEDED_REASON,
                recall_item_count=1,
                observe_disposition=None,
            ),
        )

        facts = fixture.validate()

        self.assertEqual(facts.validation_state, "invalid")
        self.assertEqual(facts.reason_code, MEMORY_SELECTION_PROVENANCE_INVALID_REASON)
        self.assertIn("Memory Recall operation parent lineage is invalid.", facts.errors)

    def test_recall_provider_operations_are_sequential_ordinal_blocks(self) -> None:
        reversed_lanes = _Fixture.build(recall_required=(True, True))
        reversed_lanes.append_recall_intent(1)
        reversed_lanes.append_recall_outcome(
            1,
            outcome_state="success",
            recall_item_count=0,
        )
        reversed_lanes.append_recall_intent(0)
        reversed_lanes.append_recall_outcome(
            0,
            outcome_state="success",
            recall_item_count=0,
        )
        interleaved = _Fixture.build(recall_required=(True, True))
        interleaved.append_recall_intent(0)
        interleaved.append_recall_intent(1)
        interleaved.append_recall_outcome(
            0,
            outcome_state="success",
            recall_item_count=0,
        )
        interleaved.append_recall_outcome(
            1,
            outcome_state="success",
            recall_item_count=0,
        )

        for fixture in (reversed_lanes, interleaved):
            with self.subTest(events=len(fixture.events)):
                facts = fixture.validate()
                self.assertEqual(facts.validation_state, "invalid")
                self.assertIn(
                    "Memory Recall provider operations are not sequentially ordered.",
                    facts.errors,
                )

    def test_later_lane_requires_every_earlier_required_lane_to_succeed(self) -> None:
        for predecessor in ("absent", "intent", "failed", "outcome_unknown"):
            with self.subTest(predecessor=predecessor):
                fixture = _Fixture.build(recall_required=(True, True))
                if predecessor != "absent":
                    fixture.append_recall_intent(0)
                if predecessor in {"failed", "outcome_unknown"}:
                    fixture.append_recall_outcome(0, outcome_state=predecessor)
                fixture.append_recall_intent(1)

                facts = fixture.validate()

                self.assertEqual(facts.validation_state, "invalid")
                self.assertIn(
                    "Memory Recall facts continue after an incomplete required provider.",
                    facts.errors,
                )

        optional_predecessor = _Fixture.build(recall_required=(False, True))
        optional_predecessor.append_recall_intent(0)
        optional_predecessor.append_recall_outcome(0, outcome_state="failed")
        optional_predecessor.append_recall_intent(1)
        optional_facts = optional_predecessor.validate()
        self.assertEqual(optional_facts.validation_state, "interrupted", optional_facts.errors)

    def test_memory_intent_must_name_the_exact_canonical_selection(self) -> None:
        fixture = _Fixture.build(recall_required=())
        fixture.append_selection(recall_attempted=True, slots=())
        fixture.append_model_intent(selection_event_id=str(uuid.uuid4()))

        facts = fixture.validate()

        self.assertEqual(facts.validation_state, "invalid")
        self.assertEqual(facts.reason_code, MEMORY_SELECTION_PROVENANCE_INVALID_REASON)
        self.assertTrue(
            any("canonical Memory selection" in error for error in facts.errors),
            facts.errors,
        )
        eligibility = classify_agent_run_terminal_eligibility(
            facts,
            identity=fixture.identity,
        )
        self.assertEqual(eligibility.state, "eligible")
        self.assertTrue(eligibility.memory_selection_provenance_invalid)
        self.assertFalse(eligibility.child_provenance_invalid)

    def test_same_parent_preterminal_observe_intent_and_outcome_contaminate_prefix(
        self,
    ) -> None:
        for include_outcome in (False, True):
            with self.subTest(include_outcome=include_outcome):
                fixture = _Fixture.build(recall_required=(), observe_count=1)
                _append_observe_facts(fixture, include_outcome=include_outcome)
                selection = fixture.append_selection(recall_attempted=True, slots=())

                facts = fixture.validate()

                self.assertEqual(facts.validation_state, "invalid")
                self.assertEqual(
                    facts.reason_code,
                    MEMORY_SELECTION_PROVENANCE_INVALID_REASON,
                )
                self.assertIn(
                    "same-parent non-Recall Memory operation facts must follow "
                    "the terminal agent lifecycle.",
                    facts.errors,
                )
                self.assertFalse(
                    agent_run_memory_selection_prefix_matches(
                        facts,
                        identity=fixture.identity,
                        expected_selection_event=selection,
                    )
                )

    def test_same_parent_preterminal_undiscriminated_memory_intent_contaminates_prefix(
        self,
    ) -> None:
        fixture = _Fixture.build(recall_required=(), observe_count=0)
        fixture.append(
            MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
            fixture.job.payload["agent_provider_plugin_id"],
            MEMORY_OPERATION_EVENT_SOURCE,
            {
                "operation_id": str(uuid.uuid4()),
                "parent_operation_id": fixture.invocation_id,
            },
        )
        selection = fixture.append_selection(recall_attempted=True, slots=())

        facts = fixture.validate()

        self.assertEqual(facts.validation_state, "invalid")
        self.assertEqual(facts.reason_code, MEMORY_SELECTION_PROVENANCE_INVALID_REASON)
        self.assertIn(
            "same-parent non-Recall Memory operation facts must follow "
            "the terminal agent lifecycle.",
            facts.errors,
        )
        self.assertFalse(
            agent_run_memory_selection_prefix_matches(
                facts,
                identity=fixture.identity,
                expected_selection_event=selection,
            )
        )

    def test_same_parent_memory_operation_before_terminal_suffix_remains_contamination(
        self,
    ) -> None:
        fixture = _Fixture.build(recall_required=(), observe_count=1)
        selection = fixture.append_selection(recall_attempted=True, slots=())
        fixture.append_successful_model_chain(selection_event_id=selection.id)
        _append_observe_facts(fixture, include_outcome=True)
        fixture.append_completed_terminal()

        facts = fixture.validate()

        self.assertEqual(facts.validation_state, "invalid")
        self.assertEqual(facts.reason_code, MEMORY_SELECTION_PROVENANCE_INVALID_REASON)
        self.assertIn(
            "same-parent non-Recall Memory operation facts must follow "
            "the terminal agent lifecycle.",
            facts.errors,
        )

    def test_post_terminal_non_recall_memory_facts_with_same_parent_are_ignored(
        self,
    ) -> None:
        fixture = _Fixture.build(recall_required=(), observe_count=1)
        selection = fixture.append_selection(recall_attempted=True, slots=())
        fixture.append_successful_model_chain(selection_event_id=selection.id)
        fixture.append_completed_terminal()
        _append_observe_facts(fixture, include_outcome=True)
        fixture.append(
            MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
            fixture.job.payload["agent_provider_plugin_id"],
            MEMORY_OPERATION_EVENT_SOURCE,
            {
                "operation_id": str(uuid.uuid4()),
                "parent_operation_id": fixture.invocation_id,
            },
        )

        facts = fixture.validate()

        self.assertEqual(facts.validation_state, "completed", facts.errors)
        self.assertEqual(facts.memory_recall_events, ())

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

    def test_completed_shape_requires_selection_and_preserves_existing_model_relation(self) -> None:
        fixture = _Fixture.build(recall_required=())
        selection = fixture.append_selection(recall_attempted=True, slots=())
        fixture.append_successful_model_chain(selection_event_id=selection.id)
        fixture.append_completed_terminal()

        facts = fixture.validate()

        self.assertEqual(facts.validation_state, "completed", facts.errors)
        self.assertEqual(facts.reason_code, AGENT_RUN_COMPLETED_REASON)
        self.assertIsNotNone(facts.memory_selection_event)
        self.assertIsNotNone(facts.relation)
        self.assertEqual(facts.errors, ())

    def test_reserved_model_relation_cannot_reuse_memory_selection(self) -> None:
        fixture = _Fixture.build(recall_required=())
        selection = fixture.append_selection(recall_attempted=True, slots=())
        fixture.append_successful_model_chain(selection_event_id=selection.id)
        fixture.append_completed_terminal()
        participants = (
            RelationParticipant(
                role="foreign.memory_selection",
                target_type=RelationTargetType.EVENT,
                target_id=selection.id,
                position=1,
            ),
            RelationParticipant(
                role="foreign.other",
                target_type=RelationTargetType.EVENT,
                target_id=str(uuid.uuid4()),
                position=2,
            ),
        )
        relation_id = str(uuid.uuid4())
        source = fixture.append(
            RELATION_CREATED_EVENT_TYPE,
            fixture.job.payload["agent_provider_plugin_id"],
            RELATION_EVENT_SOURCE,
            {
                "relation_id": relation_id,
                "relation_type": AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
                "weight": 1.0,
                "schema_version": AGENT_RUN_MODEL_INFERENCE_RELATION_SCHEMA_VERSION,
                "participants": relation_participants_payload(participants),
            },
        )
        fixture.relations.append(
            Relation(
                id=relation_id,
                relation_type=AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
                participants=participants,
                source_event_id=source.id,
                created_at=_CREATED_AT,
            )
        )

        facts = fixture.validate()

        self.assertEqual(facts.validation_state, "invalid")
        self.assertTrue(
            any("agent model relation count must be exactly 1" in error for error in facts.errors),
            facts.errors,
        )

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

    def test_failed_selection_only_prefix_requires_matching_closure_flag(self) -> None:
        canonical = _Fixture.build(recall_required=())
        canonical.append_selection(recall_attempted=True, slots=())
        canonical.append_failed_terminal(
            failure_reason="bound_model_not_attempted",
            memory_selection_recorded=True,
        )
        contradictory = _Fixture.build(recall_required=())
        contradictory.append_selection(recall_attempted=True, slots=())
        contradictory.append_failed_terminal(
            failure_reason="bound_model_not_attempted",
            memory_selection_recorded=False,
        )

        canonical_facts = canonical.validate()
        contradictory_facts = contradictory.validate()

        self.assertEqual(canonical_facts.validation_state, "failed", canonical_facts.errors)
        self.assertEqual(contradictory_facts.validation_state, "invalid")
        self.assertIn(
            "failure closure memory_selection_recorded flag is contradictory.",
            contradictory_facts.errors,
        )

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

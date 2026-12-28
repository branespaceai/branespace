from __future__ import annotations

import unittest

from branespace.app.services.memory.operation_contracts.bindings import (
    MemoryDependencyProfile,
    MemoryQueryEmbeddingDependency,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    MemoryRecallParticipantSelection,
    PreparedMemoryObserveParticipant,
    PreparedMemoryRecallParticipant,
)
from tests.support.memory.operations.operation_plans import (
    PROVIDER_ONE_PLUGIN_ID,
    _activation,
    _assert_unavailable,
    _observe_selection,
    _plan_fixture,
    _prepare_observe_participant,
    _prepare_observe_plan,
    _prepare_recall_participant,
    _prepare_recall_plan,
    _profiles,
    _provider_id,
    _recall_selection,
    _rederive_observe,
    _rederive_observe_plan,
    _rederive_recall,
    _rederive_recall_plan,
    _revalidate_observe,
    _revalidate_observe_plan,
    _revalidate_recall,
    _revalidate_recall_plan,
    _stale_embedding_binding,
    _total_calls,
)


class MemoryOperationPlanTests(unittest.TestCase):
    def test_participant_and_plan_rederive_and_revalidate(self) -> None:
        with _plan_fixture() as fixture:
            observe_selection = _observe_selection(fixture, provider_number=1, ordinal=3)
            recall_selection = _recall_selection(fixture, provider_number=1, ordinal=4)
            observe = _prepare_observe_participant(fixture, observe_selection)
            recall = _prepare_recall_participant(fixture, recall_selection)
            observe_plan = _prepare_observe_plan(fixture, (observe_selection,))
            recall_plan = _prepare_recall_plan(fixture, (recall_selection,))

            self.assertIs(type(observe), PreparedMemoryObserveParticipant)
            self.assertIs(type(recall), PreparedMemoryRecallParticipant)
            self.assertEqual(_rederive_observe(fixture, observe), observe)
            self.assertEqual(_rederive_recall(fixture, recall), recall)
            self.assertEqual(_revalidate_observe(fixture, observe), observe)
            self.assertEqual(_revalidate_recall(fixture, recall), recall)
            self.assertEqual(_rederive_observe_plan(fixture, observe_plan), observe_plan)
            self.assertEqual(_rederive_recall_plan(fixture, recall_plan), recall_plan)
            self.assertEqual(_revalidate_observe_plan(fixture, observe_plan), observe_plan)
            self.assertEqual(_revalidate_recall_plan(fixture, recall_plan), recall_plan)
            self.assertEqual(_total_calls(fixture), 0)

    def test_stale_embedding_child_is_rejected_while_model_free_profiles_remain_valid(self) -> None:
        with _plan_fixture() as fixture:
            owner = _activation(fixture, PROVIDER_ONE_PLUGIN_ID)
            stale_child = MemoryQueryEmbeddingDependency(_stale_embedding_binding(owner))
            stale_dependency = MemoryDependencyProfile.for_recall(
                "fixture.memory.dependencies.stale_embedding.v1",
                owner,
                query_embedding=stale_child,
            )
            selection = MemoryRecallParticipantSelection(
                provider_id=_provider_id(1, "recall"),
                participant_ordinal=1,
                participant_required=True,
                **_profiles(stale_dependency),
            )

            _assert_unavailable(
                self,
                lambda: _prepare_recall_participant(fixture, selection),
            )
            _prepare_observe_participant(
                fixture,
                _observe_selection(fixture, provider_number=1, ordinal=1),
            )
            _prepare_recall_participant(
                fixture,
                _recall_selection(fixture, provider_number=1, ordinal=1),
            )
            self.assertEqual(_total_calls(fixture), 0)


if __name__ == "__main__":
    unittest.main()

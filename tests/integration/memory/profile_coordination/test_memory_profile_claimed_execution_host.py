from __future__ import annotations

import unittest

from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryActiveGenerationPinUnavailable,
)
from branespace.app.services.memory.operation_coordination.active_generation.admission import (
    _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
)
from branespace.app.services.memory.operation_coordination.profiles.coordination import (
    _MemoryProfileCoordinationUnavailable,
)
from tests.support.extensions.runtime_loading import borrowed_mount
from tests.support.memory.profiles.profile_coordination import (
    _joined_fixture,
    _prepare_joined,
)


class MemoryProfileClaimedExecutionHostTests(unittest.TestCase):
    def test_effect_and_persistence_denied_claims_join_to_the_exact_host(self) -> None:
        with _joined_fixture(
            recall_count=1, observe_count=1, no_persistence_observe=True
        ) as joined:
            recall, observe, recall_lane = _claim_recall_lane(joined)
            _revalidate_host(joined, recall_lane, recall, joined.fixture.mounted_runtime)

            observe_lane = observe._ordered_lane_execution_custodies_for_fanout()[0]
            observe_lane._claim_for_persistence_denied_outcome(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=observe,
            )
            observe_lane._participant_and_operation_nonce_for_persistence_denied_outcome(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=observe,
            )
            _revalidate_host(joined, observe_lane, observe, joined.fixture.mounted_runtime)

            recall_lane._release_after_invocation(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=recall,
            )
            observe_lane._release_after_invocation(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=observe,
            )
            recall._revalidate_for_fanout()
            observe._revalidate_for_fanout()
            recall._revoke()
            observe._revoke()

    def test_equal_loading_result_on_a_different_mount_is_rejected_before_effects(
        self,
    ) -> None:
        with (
            _joined_fixture(recall_count=1, observe_count=1) as joined,
            borrowed_mount(
                joined.fixture.mounted_runtime,
                home=joined.fixture.memory.app_home,
                loading_result=joined.fixture.runtime,
                source_roots=(joined.fixture.memory.source_root,),
            ) as replacement_mount,
        ):
            self.assertIsNot(replacement_mount, joined.fixture.mounted_runtime)
            self.assertIs(
                replacement_mount.loading_result,
                joined.fixture.mounted_runtime.loading_result,
            )
            recall, observe, recall_lane = _claim_recall_lane(joined)
            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                _revalidate_host(joined, recall_lane, recall, replacement_mount)
            with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                recall._revalidate_for_fanout()
            observe._revalidate_for_fanout()
            observe._revoke()


def _claim_recall_lane(joined):
    recall, observe = _prepare_joined(joined)
    recall._claim_for_fanout()
    observe._claim_for_fanout()
    recall_lane = recall._ordered_lane_execution_custodies_for_fanout()[0]
    recall_lane._claim_for_recall_execution(
        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
        prepared_owner=recall,
    )
    recall_lane._admitted_lane_for_effect(
        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
        prepared_owner=recall,
    )
    return recall, observe, recall_lane


def _revalidate_host(joined, lane, owner, mounted_runtime) -> None:
    lane._revalidate_claimed_execution_host(
        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
        prepared_owner=owner,
        app_home=joined.fixture.memory.app_home,
        plugin_source_roots=(joined.fixture.memory.source_root,),
        mounted_runtime=mounted_runtime,
    )


if __name__ == "__main__":
    unittest.main()

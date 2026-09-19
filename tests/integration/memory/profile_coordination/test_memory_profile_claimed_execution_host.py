from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

from branespace.app.services.extensions.runtime import mount_plugin_runtime
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryActiveGenerationPinUnavailable,
)
from branespace.app.services.memory.operation_coordination.active_generation.admission import (
    _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
)
from branespace.app.services.memory.operation_coordination.profiles.coordination import (
    _MemoryProfileCoordinationUnavailable,
)
from tests.support.memory.profiles.profile_coordination import (
    _build_join_fixture,
    _prepare_joined,
)


class MemoryProfileClaimedExecutionHostTests(unittest.TestCase):
    def test_effect_and_persistence_denied_claims_join_to_the_exact_host(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=1,
                no_persistence_observe=True,
            )
            try:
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
                recall_lane._revalidate_claimed_execution_host(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=recall,
                    app_home=joined.fixture.memory.app_home,
                    plugin_source_roots=(joined.fixture.memory.source_root,),
                    mounted_runtime=joined.fixture.mounted_runtime,
                )

                observe_lane = observe._ordered_lane_execution_custodies_for_fanout()[0]
                observe_lane._claim_for_persistence_denied_outcome(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=observe,
                )
                observe_lane._participant_and_operation_nonce_for_persistence_denied_outcome(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=observe,
                )
                observe_lane._revalidate_claimed_execution_host(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=observe,
                    app_home=joined.fixture.memory.app_home,
                    plugin_source_roots=(joined.fixture.memory.source_root,),
                    mounted_runtime=joined.fixture.mounted_runtime,
                )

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
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_equal_loading_result_on_a_different_mount_is_rejected_before_effects(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=1,
            )
            replacement_mount = mount_plugin_runtime(
                home=joined.fixture.memory.app_home,
                loading_result=joined.fixture.runtime,
                source_roots=(joined.fixture.memory.source_root,),
            )
            try:
                self.assertIsNot(replacement_mount, joined.fixture.mounted_runtime)
                self.assertIs(
                    replacement_mount.loading_result,
                    joined.fixture.mounted_runtime.loading_result,
                )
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
                with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                    recall_lane._revalidate_claimed_execution_host(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                        app_home=joined.fixture.memory.app_home,
                        plugin_source_roots=(joined.fixture.memory.source_root,),
                        mounted_runtime=replacement_mount,
                    )
                with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                    recall._revalidate_for_fanout()
                observe._revalidate_for_fanout()
                observe._revoke()
            finally:
                asyncio.run(replacement_mount.stop())
                asyncio.run(joined.fixture.mounted_runtime.stop())


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

from threading import Barrier, BrokenBarrierError, Thread
from unittest.mock import patch

from branespace.app.services.memory.operation_authority.caller_owners import (
    _MemoryRecallProfilePlanAdmissionLease,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryActiveGenerationPinUnavailable,
    _MemoryRecallPrebindingPlan,
    _MemoryRecallPrebindingSelection,
)
from branespace.app.services.memory.operation_coordination.active_generation import (
    plan_admission as active_generation_plan_admission,
)
from branespace.app.services.memory.operation_coordination.active_generation import (
    profile_participant_admission as active_generation_profile_participant_admission,
)
from branespace.app.services.memory.operation_coordination.active_generation.plan_admission import (
    _admit_memory_recall_profile_plan,
)
from tests.support.memory.profiles import profile_scoped_callers as profile_fixtures
from tests.support.memory.profiles.profile_plan_admission import _profile_recall_selections

from .profile_scoped_plan_admission_support import _begin_profile_recall


class MemoryProfileScopedPlanAdmissionClaimCases:
    def test_concurrent_post_claim_mutation_uses_only_the_sealed_snapshot(self) -> None:
        with profile_fixtures._profile_fixture() as fixture:
            selections = _profile_recall_selections(fixture, count=1)
            original_selection = selections[0]
            original_required = original_selection.participant_required
            lease = _begin_profile_recall(fixture, selections)
            barrier = Barrier(2, timeout=10)
            sealed: list[_MemoryRecallPrebindingSelection] = []
            lane_inputs: list[_MemoryRecallPrebindingSelection] = []
            admitted_lanes: list[object] = []
            original_claim = _MemoryRecallProfilePlanAdmissionLease._claim_selection_once
            original_admit = active_generation_profile_participant_admission._admit_memory_recall_profile_participant

            def claim_then_pause(
                owner: _MemoryRecallProfilePlanAdmissionLease,
                *,
                selection: _MemoryRecallPrebindingSelection,
                runtime_observation,
            ) -> _MemoryRecallPrebindingSelection:
                snapshot = original_claim(
                    owner, selection=selection, runtime_observation=runtime_observation
                )
                sealed.append(snapshot)
                barrier.wait()
                barrier.wait()
                return snapshot

            def mutate_original() -> None:
                try:
                    barrier.wait()
                except BrokenBarrierError:
                    if sealed:
                        raise
                    return
                object.__setattr__(
                    original_selection,
                    "participant_required",
                    not original_required,
                )
                barrier.wait()

            def capture_lane(**kwargs: object):
                lane_inputs.append(kwargs["selection"])  # type: ignore[arg-type]
                admission = original_admit(**kwargs)  # type: ignore[arg-type]
                admitted_lanes.append(admission.lane)
                return admission

            thread = Thread(target=mutate_original, daemon=True)
            thread.start()
            try:
                with (
                    patch.object(
                        _MemoryRecallProfilePlanAdmissionLease,
                        "_claim_selection_once",
                        new=claim_then_pause,
                    ),
                    patch.object(
                        active_generation_plan_admission,
                        "_admit_memory_recall_profile_participant",
                        side_effect=capture_lane,
                    ),
                    self.assertRaises(_MemoryActiveGenerationPinUnavailable),
                ):
                    _admit_recall(fixture, fixture.mounted_runtime, selections, lease)
            finally:
                if not sealed:
                    barrier.abort()
                thread.join(timeout=10)
            self.assertFalse(thread.is_alive())
            self.assertEqual(len(sealed), 1)
            self.assertIsNot(sealed[0], original_selection)
            self.assertIs(lane_inputs[0], sealed[0])
            self.assertIs(sealed[0].participant_required, original_required)
            self.assertIs(original_selection.participant_required, not original_required)
            self.assertEqual(len(admitted_lanes), 1)
            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                admitted_lanes[0]._claim._claim_for_semantic_invocation()  # type: ignore[attr-defined]


def _admit_recall(fixture, mounted_runtime, selections, lease):
    return _admit_memory_recall_profile_plan(
        home=fixture.memory.app_home,
        plugin_source_roots=(fixture.memory.source_root,),
        mounted_runtime=mounted_runtime,
        prebinding_plan=_MemoryRecallPrebindingPlan(
            caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
            selections=selections,
        ),
        admission_lease=lease,
    )

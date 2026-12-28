from __future__ import annotations

import copy
import json
import pickle
import unittest
from dataclasses import replace
from threading import Barrier, Event, Lock, Thread
from typing import Any
from unittest.mock import patch

import branespace.app.services.memory.operation_coordination.active_generation.plan_admission as plan_admission
from branespace.app.services.memory.operation_authority.caller_operations import (
    _begin_memory_observe_profile_caller_construction,
    _begin_memory_recall_profile_caller_construction,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryActiveGenerationPinUnavailable,
    _MemoryObservePrebindingPlan,
    _MemoryObservePrebindingSelection,
    _MemoryRecallPrebindingPlan,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryLimitsProfile,
    MemoryPolicyProfile,
)
from branespace.app.services.memory.operation_coordination.active_generation.custody_types import (
    _AdmittedMemoryObserveProfilePlan,
    _AdmittedMemoryRecallProfilePlan,
    _VolatileMemoryProfilePlanCoordinationCapsule,
)
from branespace.app.services.memory.operation_coordination.active_generation.plan_admission import (
    _admit_memory_observe_profile_plan,
    _admit_memory_recall_profile_plan,
)
from tests.support.memory.profiles import profile_scoped_callers as profile_fixtures
from tests.support.memory.profiles.profile_plan_admission import (
    _profile_recall_selections,
)

_BOUNDED_LIMITS_ID = "agent.memory_limits.bounded.v1"


class MemoryProfilePreparedCoordinationTests(unittest.TestCase):
    def test_recall_and_observe_custody_cannot_be_crossed(self) -> None:
        with profile_fixtures._profile_fixture() as fixture:
            recall = _admit_recall(fixture, count=0)
            observe = _admit_observe(fixture)

            self.assertIs(type(recall), _AdmittedMemoryRecallProfilePlan)
            self.assertIs(type(observe), _AdmittedMemoryObserveProfilePlan)
            self.assertFalse(hasattr(recall, "_claim_for_fanout"))
            self.assertFalse(hasattr(observe, "_claim_for_fanout"))
            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                recall._take_for_profile_coordination(**_transfer_arguments(fixture, observe))

            capsule = _take_for_coordination(fixture, observe)
            capsule._revoke()

    def test_parallel_transfer_returns_one_capsule_and_replay_poisons_it(self) -> None:
        with profile_fixtures._profile_fixture() as fixture:
            admitted = _admit_recall(fixture, count=1)
            barrier = Barrier(2)
            result_lock = Lock()
            capsules: list[_VolatileMemoryProfilePlanCoordinationCapsule] = []
            failures: list[BaseException] = []

            def transfer() -> None:
                try:
                    barrier.wait()
                    capsule = _take_for_coordination(fixture, admitted)
                except BaseException as exc:
                    with result_lock:
                        failures.append(exc)
                else:
                    with result_lock:
                        capsules.append(capsule)

            threads = tuple(Thread(target=transfer, daemon=True) for _ in range(2))
            try:
                for thread in threads:
                    thread.start()
            except BaseException:
                barrier.abort()
                raise
            finally:
                for thread in threads:
                    if thread.ident is not None:
                        thread.join(timeout=10)

            self.assertTrue(all(not thread.is_alive() for thread in threads))
            self.assertEqual(len(capsules), 1)
            self.assertEqual(len(failures), 1)
            self.assertIs(type(failures[0]), _MemoryActiveGenerationPinUnavailable)
            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                admitted.lanes[0]._claim._claim_for_semantic_invocation()
            capsules[0]._revoke()

    def test_raw_claim_winning_bind_race_prevents_profile_admission_publication(self) -> None:
        with profile_fixtures._profile_fixture() as fixture:
            selections = _profile_recall_selections(fixture, count=1)
            caller_claim = _begin_memory_recall_profile_caller_construction(
                outer_prebinding=fixture.outer_prebinding,
                selections=selections,
            )
            admission_lease = caller_claim._begin_plan_admission(selections=selections)
            bind_entered = Event()
            release_bind = Event()
            captured_lanes: list[Any] = []
            admitted_plans: list[_AdmittedMemoryRecallProfilePlan] = []
            failures: list[BaseException] = []
            original_admit = plan_admission._admit_memory_recall_profile_participant
            capsule_type = _VolatileMemoryProfilePlanCoordinationCapsule
            original_bind = capsule_type._bind

            def capture_lane(**kwargs: Any) -> Any:
                admission = original_admit(**kwargs)
                captured_lanes.append(admission.lane)
                return admission

            def blocked_bind(capsule: object, **kwargs: Any) -> None:
                bind_entered.set()
                if not release_bind.wait(timeout=5):
                    raise AssertionError("profile bind was not released")
                original_bind(capsule, **kwargs)  # type: ignore[arg-type]

            def admit() -> None:
                try:
                    admitted_plans.append(
                        _admit_memory_recall_profile_plan(
                            home=fixture.memory.app_home,
                            plugin_source_roots=(fixture.memory.source_root,),
                            mounted_runtime=fixture.mounted_runtime,
                            prebinding_plan=_MemoryRecallPrebindingPlan(
                                caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
                                selections=selections,
                            ),
                            admission_lease=admission_lease,
                        )
                    )
                except BaseException as error:
                    failures.append(error)

            with (
                patch.object(
                    plan_admission,
                    "_admit_memory_recall_profile_participant",
                    side_effect=capture_lane,
                ),
                patch.object(capsule_type, "_bind", new=blocked_bind),
            ):
                thread = Thread(target=admit)
                thread.start()
                try:
                    self.assertTrue(bind_entered.wait(timeout=5))
                    self.assertEqual(len(captured_lanes), 1)
                    captured_lanes[0]._claim._claim_for_semantic_invocation()
                finally:
                    release_bind.set()
                    thread.join(timeout=5)
                self.assertFalse(thread.is_alive())

            self.assertEqual(admitted_plans, [])
            self.assertEqual(len(failures), 1)
            self.assertIs(type(failures[0]), _MemoryActiveGenerationPinUnavailable)
            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                captured_lanes[0]._claim._claim_for_semantic_invocation()

    def test_profile_admission_owners_and_capsule_are_opaque_and_nonserializable(
        self,
    ) -> None:
        with profile_fixtures._profile_fixture() as fixture:
            admitted = _admit_recall(fixture, count=1)
            original_lane = admitted.lanes[0]
            provider_id = admitted.plan.participants[0].selection.provider_id

            self.assertNotIn(provider_id, repr(admitted))
            self.assertNotIn(str(fixture.memory.app_home), repr(admitted._claim))
            self._assert_not_copyable_or_serializable(admitted)

            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                replace(admitted)
            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                original_lane._claim._claim_for_semantic_invocation()
            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                _take_for_coordination(fixture, admitted)

            admitted = _admit_recall(fixture, count=1)
            capsule = _take_for_coordination(fixture, admitted)
            self.assertNotIn(provider_id, repr(capsule))
            self.assertNotIn(str(fixture.memory.app_home), repr(capsule))
            self._assert_not_copyable_or_serializable(capsule)
            capsule._revoke()

    def _assert_not_copyable_or_serializable(self, owner):
        for operation in (copy.copy, copy.deepcopy, pickle.dumps, json.dumps):
            with self.assertRaises(TypeError):
                operation(owner)


def _admit_recall(
    fixture: profile_fixtures._Fixture,
    *,
    count: int,
) -> _AdmittedMemoryRecallProfilePlan:
    selections = _profile_recall_selections(fixture, count=count)
    claim = _begin_memory_recall_profile_caller_construction(
        outer_prebinding=fixture.outer_prebinding,
        selections=selections,
    )
    return _admit_memory_recall_profile_plan(
        home=fixture.memory.app_home,
        plugin_source_roots=(fixture.memory.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        prebinding_plan=_MemoryRecallPrebindingPlan(
            caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
            selections=selections,
        ),
        admission_lease=claim._begin_plan_admission(selections=selections),
    )


def _admit_observe(
    fixture: profile_fixtures._Fixture,
    *,
    policy_id: str | None = None,
) -> _AdmittedMemoryObserveProfilePlan:
    selections: tuple[_MemoryObservePrebindingSelection, ...] = ()
    if policy_id is not None:
        selections = (
            replace(
                fixture.observe_prebinding[0],
                policy=MemoryPolicyProfile(policy_id),
                limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
            ),
        )
    claim = _begin_memory_observe_profile_caller_construction(
        outer_prebinding=fixture.outer_prebinding,
        selections=selections,
    )
    return _admit_memory_observe_profile_plan(
        home=fixture.memory.app_home,
        plugin_source_roots=(fixture.memory.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        prebinding_plan=_MemoryObservePrebindingPlan(
            caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
            selections=selections,
        ),
        admission_lease=claim._begin_plan_admission(selections=selections),
    )


def _take_for_coordination(
    fixture: profile_fixtures._Fixture,
    admitted: _AdmittedMemoryRecallProfilePlan | _AdmittedMemoryObserveProfilePlan,
) -> _VolatileMemoryProfilePlanCoordinationCapsule:
    return admitted._take_for_profile_coordination(**_transfer_arguments(fixture, admitted))


def _transfer_arguments(
    fixture: profile_fixtures._Fixture,
    admitted: _AdmittedMemoryRecallProfilePlan | _AdmittedMemoryObserveProfilePlan,
) -> dict[str, Any]:
    return {
        "app_home": fixture.memory.app_home,
        "plugin_source_roots": (fixture.memory.source_root,),
        "mounted_runtime": fixture.mounted_runtime,
        "runtime": fixture.runtime,
        "caller_activation": fixture.agent_activation,
        "final_plan": admitted.plan,
    }


if __name__ == "__main__":
    unittest.main()

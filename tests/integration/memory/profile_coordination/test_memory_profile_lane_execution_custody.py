from __future__ import annotations

import unittest
from threading import Event, Thread
from unittest.mock import patch

import branespace.app.services.memory.operation_coordination.active_generation.custody_types as active_generation_pins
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
    _joined_fixture,
    _prepare_joined,
)


def _claim_both(joined):
    recall, observe = _prepare_joined(joined)
    recall._claim_for_fanout()
    observe._claim_for_fanout()
    return recall, observe


def _claim_recall(lane, owner):
    return lane._claim_for_recall_execution(
        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
        prepared_owner=owner,
    )


def _admitted_lane(lane, owner):
    return lane._admitted_lane_for_effect(
        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
        prepared_owner=owner,
    )


class MemoryProfileLaneExecutionCustodyTests(unittest.TestCase):
    def test_concurrent_effect_handoff_cannot_disclose_two_lanes(self) -> None:
        with _joined_fixture(recall_count=1, observe_count=1) as joined:
            entered = Event()
            release = Event()
            disclosed: list[object] = []
            failures: list[BaseException] = []
            try:
                recall, observe = _claim_both(joined)
                lane = recall._ordered_lane_execution_custodies_for_fanout()[0]
                _claim_recall(lane, recall)
                capsule_type = active_generation_pins._VolatileMemoryProfilePlanCoordinationCapsule
                original_handoff = capsule_type._profile_lane_for_claimed_effect

                def blocked_handoff(capsule: object, **kwargs: object) -> object:
                    entered.set()
                    if not release.wait(timeout=5):
                        raise AssertionError("effect handoff winner was not released")
                    return original_handoff(capsule, **kwargs)  # type: ignore[arg-type]

                def take_effect() -> None:
                    try:
                        disclosed.append(_admitted_lane(lane, recall))
                    except BaseException as error:
                        failures.append(error)

                with patch.object(
                    capsule_type,
                    "_profile_lane_for_claimed_effect",
                    new=blocked_handoff,
                ):
                    winner = Thread(target=take_effect)
                    winner.start()
                    self.assertTrue(entered.wait(timeout=5))
                    with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                        _admitted_lane(lane, recall)
                    release.set()
                    winner.join(timeout=5)
                    self.assertFalse(winner.is_alive())

                self.assertEqual(disclosed, [])
                self.assertEqual(len(failures), 1)
                self.assertIs(type(failures[0]), _MemoryActiveGenerationPinUnavailable)
                with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                    recall._revalidate_for_fanout()
                observe._revalidate_for_fanout()
                observe._revoke()
            finally:
                release.set()

    def test_replay_poisons_an_already_claimed_lane_and_its_plan(self) -> None:
        with _joined_fixture(recall_count=1, observe_count=0) as joined:
            recall, observe = _prepare_joined(joined)
            recall._claim_for_fanout()
            lane = recall._ordered_lane_execution_custodies_for_fanout()[0]
            _claim_recall(lane, recall)
            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                _claim_recall(lane, recall)
            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                lane._revalidate_claimed_for_effect(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=recall,
                )
            with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                recall._plan_for_fanout()
            observe._revalidate_ready()
            observe._revoke()

    def test_concurrent_double_claim_cannot_return_a_winner_after_replay(self) -> None:
        with _joined_fixture(recall_count=1, observe_count=0) as joined:
            entered = Event()
            release = Event()
            failures: list[BaseException] = []
            try:
                recall, observe = _prepare_joined(joined)
                recall._claim_for_fanout()
                lane = recall._ordered_lane_execution_custodies_for_fanout()[0]
                capsule_type = active_generation_pins._VolatileMemoryProfilePlanCoordinationCapsule
                original_claim = capsule_type._claim_profile_lane_execution

                def blocked_claim(capsule: object, **kwargs: object) -> None:
                    entered.set()
                    if not release.wait(timeout=5):
                        raise AssertionError("claim winner was not released")
                    original_claim(capsule, **kwargs)  # type: ignore[arg-type]

                def claim_once() -> None:
                    try:
                        _claim_recall(lane, recall)
                    except BaseException as error:
                        failures.append(error)

                with patch.object(
                    capsule_type,
                    "_claim_profile_lane_execution",
                    new=blocked_claim,
                ):
                    winner = Thread(target=claim_once)
                    winner.start()
                    self.assertTrue(entered.wait(timeout=5))
                    with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                        _claim_recall(lane, recall)
                    release.set()
                    winner.join(timeout=5)
                    self.assertFalse(winner.is_alive())

                self.assertEqual(len(failures), 1)
                self.assertIs(type(failures[0]), _MemoryActiveGenerationPinUnavailable)
                with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                    recall._revalidate_for_fanout()
                observe._revalidate_ready()
                observe._revoke()
            finally:
                release.set()


if __name__ == "__main__":
    unittest.main()

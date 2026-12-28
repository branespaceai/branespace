from __future__ import annotations

import copy
import json
import pickle
import unittest
from dataclasses import replace
from unittest.mock import patch

import branespace.app.services.memory.operation_coordination.profiles.coordination as profile_coordination
from branespace.app.services.memory.operation_authority.caller_evidence import (
    _MemoryProfileScopedCallerUnavailable,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryActiveGenerationPinUnavailable,
)
from branespace.app.services.memory.operation_coordination.active_generation import (
    profile_currentness,
)
from branespace.app.services.memory.operation_coordination.profiles.coordination import (
    _MemoryProfileCoordinationUnavailable,
    _prepare_memory_profile_plan_coordinations,
    _PreparedMemoryObserveProfileCoordination,
    _PreparedMemoryRecallProfileCoordination,
)
from tests.support.memory.profiles.profile_coordination import (
    _joined_fixture,
    _JoinFixture,
    _prepare_arguments,
    _prepare_joined,
)


class _FatalProbe(BaseException):
    pass


class MemoryProfileFinalizedCoordinationTests(unittest.TestCase):
    def test_equal_copy_outer_or_plan_identity_is_rejected_and_revokes_both(self) -> None:
        mutations = {
            "binding": lambda joined: {"binding": replace(joined.binding)},
            "authority_scope": lambda joined: {"authority_scope": replace(joined.authority_scope)},
            "recall_plan": lambda joined: _replace_recall_admitted_plan(joined),
        }
        for name, mutate in mutations.items():
            with (
                self.subTest(name=name),
                _joined_fixture(recall_count=1, observe_count=1) as joined,
            ):
                original_recall_lane = joined.recall_admitted.lanes[0]
                original_observe_lane = joined.observe_admitted.lanes[0]
                arguments = _prepare_arguments(joined)
                update = mutate(joined)
                if update is not None:
                    arguments.update(update)
                with self.assertRaises(_MemoryProfileCoordinationUnavailable) as raised:
                    _prepare_memory_profile_plan_coordinations(**arguments)
                self.assertEqual(
                    str(raised.exception),
                    "Memory profile coordination unavailable.",
                )
                for lane in (original_recall_lane, original_observe_lane):
                    with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                        lane._claim._claim_for_semantic_invocation()
                for seal in (
                    joined.recall_caller_seal,
                    joined.observe_caller_seal,
                ):
                    with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
                        seal._ordered_participant_seals()

    def test_join_base_exception_preserves_identity_and_revokes_every_owner(self) -> None:
        with _joined_fixture(recall_count=1, observe_count=1) as joined:
            fatal = _FatalProbe("profile join interruption")
            with (
                patch.object(
                    profile_currentness,
                    "_profile_memory_runtime_evidence",
                    side_effect=fatal,
                ),
                self.assertRaises(_FatalProbe) as raised,
            ):
                _prepare_joined(joined)
            self.assertIs(raised.exception, fatal)
            for lane in (
                *joined.recall_admitted.lanes,
                *joined.observe_admitted.lanes,
            ):
                with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                    lane._claim._claim_for_semantic_invocation()
            for seal in (
                joined.recall_caller_seal,
                joined.observe_caller_seal,
            ):
                with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
                    seal._ordered_participant_seals()

    def test_fanout_claim_replay_is_sticky_and_poisons_the_prepared_owner(self) -> None:
        with _joined_fixture(recall_count=1, observe_count=1) as joined:
            recall, observe = _prepare_joined(joined)
            recall._claim_for_fanout()
            with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                recall._claim_for_fanout()
            with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                recall._plan_for_fanout()
            observe._revalidate_ready()
            observe._revoke()

    def test_zero_lane_capsule_cannot_be_wrapped_by_a_second_prepared_owner(self) -> None:
        with _joined_fixture(recall_count=0, observe_count=0) as joined:
            recall, observe = _prepare_joined(joined)
            fields = {
                name: object.__getattribute__(
                    recall,
                    f"_PreparedMemoryProfileCoordination__{name}",
                )
                for name in (
                    "app_home",
                    "source_roots",
                    "mounted_runtime",
                    "pair_identity",
                    "capsule",
                    "caller_seal",
                    "participant_seals",
                    "binding",
                    "authority_scope",
                    "plan",
                )
            }

            with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                _PreparedMemoryRecallProfileCoordination(
                    _guard=profile_coordination._PREPARED_COORDINATION_GUARD,
                    **fields,
                )
            with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                recall._revalidate_ready()
            observe._revalidate_ready()
            observe._revoke()

    def test_prepared_owners_are_opaque_noncopyable_and_nonserializable(self) -> None:
        with _joined_fixture(recall_count=1, observe_count=1) as joined:
            recall, observe = _prepare_joined(joined)
            provider_id = joined.recall_admitted.plan.participants[0].selection.provider_id
            self.assertIs(type(recall), _PreparedMemoryRecallProfileCoordination)
            self.assertIs(type(observe), _PreparedMemoryObserveProfileCoordination)
            self.assertNotIn(provider_id, repr(recall))
            for owner in (recall, observe):
                for operation in (
                    lambda current=owner: copy.copy(current),
                    lambda current=owner: copy.deepcopy(current),
                    lambda current=owner: pickle.dumps(current),
                    lambda current=owner: json.dumps(current),
                ):
                    with self.assertRaises(TypeError):
                        operation()
                owner._revoke()


def _replace_recall_admitted_plan(joined: _JoinFixture) -> None:
    object.__setattr__(
        joined.recall_admitted,
        "plan",
        replace(joined.recall_admitted.plan),
    )


if __name__ == "__main__":
    unittest.main()

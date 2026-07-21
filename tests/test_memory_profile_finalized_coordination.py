from __future__ import annotations

import asyncio
import copy
import json
import pickle
import tempfile
import unittest
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

from branespace.app.services.memory_operations import active_generation_pins, profile_coordination
from branespace.app.services.memory_operations import plans as memory_plans
from branespace.app.services.memory_operations.active_generation_pin_values import (
    _MemoryActiveGenerationPinUnavailable,
    _MemoryObservePrebindingPlan,
    _MemoryRecallPrebindingPlan,
)
from branespace.app.services.memory_operations.active_generation_pins import (
    _admit_memory_observe_profile_plan,
    _admit_memory_recall_profile_plan,
    _AdmittedMemoryObserveProfilePlan,
    _AdmittedMemoryRecallProfilePlan,
)
from branespace.app.services.memory_operations.dtos import (
    MemoryLimitsProfile,
    MemoryPolicyProfile,
)
from branespace.app.services.memory_operations.profile_coordination import (
    _MemoryProfileCoordinationUnavailable,
    _prepare_memory_profile_plan_coordinations,
    _PreparedMemoryObserveProfileCoordination,
    _PreparedMemoryRecallProfileCoordination,
)
from branespace.app.services.memory_operations.profile_scoped_callers import (
    _begin_memory_observe_profile_caller_construction,
    _begin_memory_recall_profile_caller_construction,
    _finalize_memory_profile_scoped_callers,
    _FinalizedMemoryObserveCallerSeal,
    _FinalizedMemoryRecallCallerSeal,
    _MemoryProfileScopedCallerUnavailable,
)
from branespace.kernel.domain.memory_aware_agent_runs import (
    AgentRunMemoryAwareAuthorityScope,
    AgentRunMemoryAwareBinding,
)
from tests import test_memory_profile_scoped_caller_evidence as profile_fixtures
from tests.test_memory_profile_scoped_plan_admission import _profile_recall_selections

_PERSISTENCE_ADMITTED_POLICY_ID = "agent.memory_policy.persistence_admitted.v1"
_NO_PERSISTENCE_POLICY_ID = "agent.memory_policy.no_persistence.v1"
_BOUNDED_LIMITS_ID = "agent.memory_limits.bounded.v1"


@dataclass(frozen=True, slots=True)
class _JoinFixture:
    fixture: profile_fixtures._Fixture
    recall_admitted: _AdmittedMemoryRecallProfilePlan
    observe_admitted: _AdmittedMemoryObserveProfilePlan
    binding: AgentRunMemoryAwareBinding
    authority_scope: AgentRunMemoryAwareAuthorityScope
    recall_caller_seal: _FinalizedMemoryRecallCallerSeal
    observe_caller_seal: _FinalizedMemoryObserveCallerSeal


class _FatalProbe(BaseException):
    pass


class MemoryProfileFinalizedCoordinationTests(unittest.TestCase):
    def test_zero_one_and_two_lane_plans_join_and_keep_independent_lifetimes(
        self,
    ) -> None:
        for count in (0, 1, 2):
            with self.subTest(count=count), tempfile.TemporaryDirectory() as tmpdir:
                joined = _build_join_fixture(
                    Path(tmpdir),
                    recall_count=count,
                    observe_count=count,
                )
                try:
                    with patch.object(
                        memory_plans,
                        "_validate_caller",
                        side_effect=AssertionError(
                            "profile coordination reached generic caller validation"
                        ),
                    ):
                        recall, observe = _prepare_joined(joined)
                        recall._revalidate_ready()
                        observe._revalidate_ready()
                        recall._claim_for_fanout()
                        self.assertIs(
                            recall._plan_for_fanout(),
                            joined.recall_admitted.plan,
                        )
                        self.assertEqual(
                            len(recall._ordered_participant_seals_for_fanout()),
                            count,
                        )
                        recall._revoke()
                        observe._revalidate_ready()
                        observe._claim_for_fanout()
                        self.assertIs(
                            observe._plan_for_fanout(),
                            joined.observe_admitted.plan,
                        )
                        self.assertEqual(
                            len(observe._ordered_participant_seals_for_fanout()),
                            count,
                        )
                        observe._revoke()
                    self.assertEqual(
                        profile_fixtures._total_memory_provider_calls(joined.fixture),
                        0,
                    )
                finally:
                    asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_no_persistence_observe_join_avoids_semantic_and_private_facets(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=1,
                no_persistence_observe=True,
            )
            forbidden = AssertionError(
                "no-persistence Observe join crossed a forbidden semantic facet"
            )
            try:
                with (
                    patch.object(
                        active_generation_pins,
                        "_exact_memory_profile_pin_resolver_or_none",
                        side_effect=forbidden,
                    ),
                    patch.object(
                        active_generation_pins,
                        "_revalidate_profile_scoped_model_embedding_operation_binding",
                        side_effect=forbidden,
                    ),
                    patch.object(
                        active_generation_pins,
                        "_prepare_memory_profile_active_generation_pin_database",
                        side_effect=forbidden,
                    ),
                ):
                    recall, observe = _prepare_joined(joined)
                self.assertEqual(len(joined.observe_admitted.lanes), 1)
                self.assertFalse(
                    joined.observe_admitted.lanes[
                        0
                    ].participant.selection.dependency.document_embedding
                )
                self.assertEqual(
                    profile_fixtures._total_memory_provider_calls(joined.fixture),
                    0,
                )
                recall._revoke()
                observe._revoke()
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_equal_copy_outer_or_plan_identity_is_rejected_and_revokes_both(self) -> None:
        mutations = {
            "binding": lambda joined: {"binding": replace(joined.binding)},
            "authority_scope": lambda joined: {"authority_scope": replace(joined.authority_scope)},
            "recall_plan": lambda joined: _replace_recall_admitted_plan(joined),
        }
        for name, mutate in mutations.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmpdir:
                joined = _build_join_fixture(
                    Path(tmpdir),
                    recall_count=1,
                    observe_count=1,
                )
                original_recall_lane = joined.recall_admitted.lanes[0]
                original_observe_lane = joined.observe_admitted.lanes[0]
                arguments = _prepare_arguments(joined)
                update = mutate(joined)
                if update is not None:
                    arguments.update(update)
                try:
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
                finally:
                    asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_equal_copy_or_reordered_participant_seal_tuple_is_rejected(self) -> None:
        for name in ("equal_copy", "reversed"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmpdir:
                joined = _build_join_fixture(
                    Path(tmpdir),
                    recall_count=2,
                    observe_count=0,
                )
                original_lanes = joined.recall_admitted.lanes
                try:
                    capsule = _transfer_recall_capsule(joined)
                    participant_seals = joined.recall_caller_seal._ordered_participant_seals()
                    if name == "equal_copy":
                        replacement = tuple(list(participant_seals))
                    else:
                        replacement = tuple(reversed(participant_seals))
                    self.assertIsNot(replacement, participant_seals)

                    with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                        capsule._join_finalized_profile_caller(
                            binding=joined.binding,
                            authority_scope=joined.authority_scope,
                            caller_seal=joined.recall_caller_seal,
                            participant_seals=replacement,
                        )
                    for lane in original_lanes:
                        with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                            lane._claim._claim_for_semantic_invocation()
                finally:
                    asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_foreign_zero_lane_and_cross_operation_callers_cannot_join(self) -> None:
        for name in ("foreign_recall", "observe"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmpdir:
                first = _build_join_fixture(
                    Path(tmpdir) / "first",
                    recall_count=0,
                    observe_count=0,
                )
                second = _build_join_fixture(
                    Path(tmpdir) / "second",
                    recall_count=0,
                    observe_count=0,
                )
                try:
                    capsule = _transfer_recall_capsule(first)
                    if name == "foreign_recall":
                        caller_seal = second.recall_caller_seal
                        participant_seals = caller_seal._ordered_participant_seals()
                        binding = second.binding
                        authority_scope = second.authority_scope
                    else:
                        caller_seal = first.observe_caller_seal
                        participant_seals = caller_seal._ordered_participant_seals()
                        binding = first.binding
                        authority_scope = first.authority_scope
                    with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                        capsule._join_finalized_profile_caller(
                            binding=binding,
                            authority_scope=authority_scope,
                            caller_seal=caller_seal,  # type: ignore[arg-type]
                            participant_seals=participant_seals,  # type: ignore[arg-type]
                        )
                    with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
                        caller_seal._ordered_participant_seals()
                    self.assertEqual(
                        first.recall_caller_seal._ordered_participant_seals(),
                        (),
                    )
                finally:
                    asyncio.run(first.fixture.mounted_runtime.stop())
                    asyncio.run(second.fixture.mounted_runtime.stop())

    def test_join_base_exception_preserves_identity_and_revokes_every_owner(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=1,
            )
            fatal = _FatalProbe("profile join interruption")
            try:
                with (
                    patch.object(
                        active_generation_pins,
                        "_require_prepared_memory_profile_participant_current",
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
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_fanout_claim_replay_is_sticky_and_poisons_the_prepared_owner(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=1,
            )
            try:
                recall, observe = _prepare_joined(joined)
                recall._claim_for_fanout()
                with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                    recall._claim_for_fanout()
                with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                    recall._plan_for_fanout()
                observe._revalidate_ready()
                observe._revoke()
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_zero_lane_capsule_cannot_be_wrapped_by_a_second_prepared_owner(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=0,
            )
            try:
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
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_prepared_owners_are_opaque_noncopyable_and_nonserializable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=1,
            )
            try:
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
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())


def _build_join_fixture(
    root: Path,
    *,
    recall_count: int,
    observe_count: int,
    no_persistence_observe: bool = False,
    activate_memory_steward: bool = False,
    with_memory_provider_databases: bool = False,
) -> _JoinFixture:
    fixture = profile_fixtures._build_fixture(
        root,
        activate_memory_steward=activate_memory_steward,
        with_memory_provider_databases=with_memory_provider_databases,
    )
    recall_selections = _profile_recall_selections(fixture, count=recall_count)
    observe_policy_id = (
        _NO_PERSISTENCE_POLICY_ID if no_persistence_observe else _PERSISTENCE_ADMITTED_POLICY_ID
    )
    observe_selections = tuple(
        replace(
            selection,
            policy=MemoryPolicyProfile(observe_policy_id),
            limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
        )
        for selection in fixture.observe_prebinding[:observe_count]
    )
    recall_claim = _begin_memory_recall_profile_caller_construction(
        outer_prebinding=fixture.outer_prebinding,
        selections=recall_selections,
    )
    observe_claim = _begin_memory_observe_profile_caller_construction(
        outer_prebinding=fixture.outer_prebinding,
        selections=observe_selections,
    )
    recall_admitted = _admit_memory_recall_profile_plan(
        home=fixture.memory.app_home,
        plugin_source_roots=(fixture.memory.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        prebinding_plan=_MemoryRecallPrebindingPlan(
            caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
            selections=recall_selections,
        ),
        admission_lease=recall_claim._begin_plan_admission(selections=recall_selections),
    )
    observe_admitted = _admit_memory_observe_profile_plan(
        home=fixture.memory.app_home,
        plugin_source_roots=(fixture.memory.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        prebinding_plan=_MemoryObservePrebindingPlan(
            caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
            selections=observe_selections,
        ),
        admission_lease=observe_claim._begin_plan_admission(selections=observe_selections),
    )
    binding, authority_scope = profile_fixtures._outer_binding(
        fixture,
        recall_plan=recall_admitted.plan,
        observe_plan=observe_admitted.plan,
    )
    recall_caller_seal, observe_caller_seal = _finalize_memory_profile_scoped_callers(
        recall_claim=recall_claim,
        observe_claim=observe_claim,
        binding=binding,
        authority_scope=authority_scope,
        recall_plan=recall_admitted.plan,
        observe_plan=observe_admitted.plan,
    )
    return _JoinFixture(
        fixture=fixture,
        recall_admitted=recall_admitted,
        observe_admitted=observe_admitted,
        binding=binding,
        authority_scope=authority_scope,
        recall_caller_seal=recall_caller_seal,
        observe_caller_seal=observe_caller_seal,
    )


def _prepare_joined(
    joined: _JoinFixture,
) -> tuple[
    _PreparedMemoryRecallProfileCoordination,
    _PreparedMemoryObserveProfileCoordination,
]:
    return _prepare_memory_profile_plan_coordinations(**_prepare_arguments(joined))


def _prepare_arguments(joined: _JoinFixture) -> dict[str, Any]:
    return {
        "home": joined.fixture.memory.app_home,
        "plugin_source_roots": (joined.fixture.memory.source_root,),
        "mounted_runtime": joined.fixture.mounted_runtime,
        "binding": joined.binding,
        "authority_scope": joined.authority_scope,
        "recall_admitted": joined.recall_admitted,
        "observe_admitted": joined.observe_admitted,
        "recall_caller_seal": joined.recall_caller_seal,
        "observe_caller_seal": joined.observe_caller_seal,
    }


def _transfer_recall_capsule(joined: _JoinFixture):
    return joined.recall_admitted._take_for_profile_coordination(
        app_home=joined.fixture.memory.app_home,
        plugin_source_roots=(joined.fixture.memory.source_root,),
        mounted_runtime=joined.fixture.mounted_runtime,
        runtime=joined.fixture.runtime,
        caller_activation=joined.fixture.agent_activation,
        final_plan=joined.recall_admitted.plan,
    )


def _replace_recall_admitted_plan(joined: _JoinFixture) -> None:
    object.__setattr__(
        joined.recall_admitted,
        "plan",
        replace(joined.recall_admitted.plan),
    )


if __name__ == "__main__":
    unittest.main()

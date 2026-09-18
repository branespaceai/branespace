from __future__ import annotations

import asyncio
import copy
import json
import pickle
import tempfile
import unittest
from pathlib import Path
from threading import Event, Thread
from unittest.mock import patch

import branespace.app.services.memory.operation_coordination.active_generation.custody_types as active_generation_pins
import branespace.app.services.memory.operation_coordination.plans.runtime_evidence as memory_plans
import branespace.app.services.memory.operation_invocations.recall_execution as recall_invocations
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryActiveGenerationPinUnavailable,
)
from branespace.app.services.memory.operation_coordination.active_generation.admission import (
    _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
)
from branespace.app.services.memory.operation_coordination.active_generation.custody_types import (
    _MemoryObserveProfileLaneExecutionCustody,
    _MemoryRecallProfileLaneExecutionCustody,
)
from branespace.app.services.memory.operation_coordination.profiles.coordination import (
    _MemoryProfileCoordinationUnavailable,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.memory.profiles.profile_coordination import (
    _build_join_fixture,
    _prepare_joined,
)
from tests.support.memory.profiles.profile_scoped_callers import _total_memory_provider_calls


class _FatalProbe(BaseException):
    pass


class MemoryProfileLaneExecutionCustodyTests(unittest.TestCase):
    def test_zero_one_and_many_lanes_are_minted_in_exact_plan_order(self) -> None:
        for count in (0, 1, 2):
            with self.subTest(count=count), tempfile.TemporaryDirectory() as tmpdir:
                joined = _build_join_fixture(
                    Path(tmpdir),
                    recall_count=count,
                    observe_count=count,
                )
                try:
                    recall, observe = _prepare_joined(joined)
                    recall._claim_for_fanout()
                    observe._claim_for_fanout()
                    recall_lanes = recall._ordered_lane_execution_custodies_for_fanout()
                    observe_lanes = observe._ordered_lane_execution_custodies_for_fanout()
                    self.assertEqual(len(recall_lanes), count)
                    self.assertEqual(len(observe_lanes), count)

                    for owner, lane_custodies, admitted_lanes, expected_type in (
                        (
                            recall,
                            recall_lanes,
                            joined.recall_admitted.lanes,
                            _MemoryRecallProfileLaneExecutionCustody,
                        ),
                        (
                            observe,
                            observe_lanes,
                            joined.observe_admitted.lanes,
                            _MemoryObserveProfileLaneExecutionCustody,
                        ),
                    ):
                        for index, (lane_custody, admitted_lane) in enumerate(
                            zip(lane_custodies, admitted_lanes, strict=True)
                        ):
                            self.assertIs(type(lane_custody), expected_type)
                            participant, operation_nonce = (
                                lane_custody._participant_and_operation_nonce_for_fanout(
                                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                                    prepared_owner=owner,
                                )
                            )
                            self.assertIs(participant, admitted_lane.participant)
                            self.assertIs(
                                participant,
                                owner._plan_for_fanout().participants[index],
                            )
                            self.assertEqual(operation_nonce, admitted_lane.operation_nonce)
                    recall._revoke()
                    observe._revoke()
                finally:
                    asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_effect_claims_consume_exact_admitted_lanes_and_release_independently(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=2,
                observe_count=2,
            )
            try:
                recall, observe = _prepare_joined(joined)
                recall._claim_for_fanout()
                observe._claim_for_fanout()
                recall_lanes = recall._ordered_lane_execution_custodies_for_fanout()
                observe_lanes = observe._ordered_lane_execution_custodies_for_fanout()

                with patch.object(
                    memory_plans,
                    "_validate_caller",
                    side_effect=AssertionError(
                        "profile lane custody reached generic caller validation"
                    ),
                ):
                    for index, lane_custody in enumerate(recall_lanes):
                        lane_custody._claim_for_recall_execution(
                            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                            prepared_owner=recall,
                        )
                        self.assertIs(
                            lane_custody._admitted_lane_for_effect(
                                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                                prepared_owner=recall,
                            ),
                            joined.recall_admitted.lanes[index],
                        )
                        lane_custody._release_after_invocation(
                            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                            prepared_owner=recall,
                        )
                        recall._revalidate_for_fanout()

                    for index, lane_custody in enumerate(observe_lanes):
                        lane_custody._claim_for_observe_execution(
                            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                            prepared_owner=observe,
                        )
                        self.assertIs(
                            lane_custody._admitted_lane_for_effect(
                                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                                prepared_owner=observe,
                            ),
                            joined.observe_admitted.lanes[index],
                        )
                        lane_custody._release_after_invocation(
                            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                            prepared_owner=observe,
                        )
                        observe._revalidate_for_fanout()
                recall._revoke()
                observe._revoke()
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_clean_transfer_blocks_raw_lane_invocation_but_custody_remains_live(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=0,
            )
            try:
                recall, observe = _prepare_joined(joined)
                raw_lane = joined.recall_admitted.lanes[0]
                before_calls = _total_memory_provider_calls(joined.fixture)
                with patch.object(
                    recall_invocations,
                    "_run_memory_recall_participant",
                    side_effect=AssertionError("raw transferred lane reached Recall effects"),
                ) as run_effect:
                    result = recall_invocations._invoke_memory_recall_participant(
                        app_home=joined.fixture.memory.app_home,
                        plugin_source_roots=(joined.fixture.memory.source_root,),
                        mounted_runtime=joined.fixture.mounted_runtime,
                        participant=raw_lane,
                        text_inputs=("transferred raw lane must not run",),
                        operation_id=raw_lane.operation_nonce,
                        parent_operation_id="00000000-0000-4000-8000-000000000001",
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        vault=None,
                        revalidate_outer_flow=lambda: None,
                    )
                run_effect.assert_not_called()
                self.assertEqual(result.invocation_state, "unavailable")
                self.assertEqual(
                    _total_memory_provider_calls(joined.fixture),
                    before_calls,
                )

                recall._revalidate_ready()
                recall._claim_for_fanout()
                custody = recall._ordered_lane_execution_custodies_for_fanout()[0]
                custody._claim_for_recall_execution(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=recall,
                )
                self.assertIs(
                    custody._admitted_lane_for_effect(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                    ),
                    raw_lane,
                )
                custody._release_after_invocation(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=recall,
                )
                recall._revalidate_for_fanout()
                recall._revoke()
                observe._revoke()
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_wrong_prepared_owner_poison_is_operation_local(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=1,
            )
            try:
                recall, observe = _prepare_joined(joined)
                recall._claim_for_fanout()
                observe._claim_for_fanout()
                recall_lane = recall._ordered_lane_execution_custodies_for_fanout()[0]
                with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                    recall_lane._claim_for_recall_execution(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=observe,
                    )
                with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                    recall._revalidate_for_fanout()
                observe._revalidate_for_fanout()
                observe._revoke()
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_wrong_effect_owner_poison_is_operation_local(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=1,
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
                with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                    recall_lane._admitted_lane_for_effect(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=observe,
                    )
                with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                    recall._revalidate_for_fanout()
                observe._revalidate_for_fanout()
                observe._revoke()
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_effect_lane_handoff_is_exactly_once_and_replay_poisons_operation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=1,
            )
            try:
                recall, observe = _prepare_joined(joined)
                recall._claim_for_fanout()
                observe._claim_for_fanout()
                lane = recall._ordered_lane_execution_custodies_for_fanout()[0]
                lane._claim_for_recall_execution(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=recall,
                )
                self.assertIs(
                    lane._admitted_lane_for_effect(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                    ),
                    joined.recall_admitted.lanes[0],
                )
                lane._revalidate_claimed_for_effect(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=recall,
                )
                with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                    lane._admitted_lane_for_effect(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                    )
                with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                    recall._revalidate_for_fanout()
                observe._revalidate_for_fanout()
                observe._revoke()
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_concurrent_effect_handoff_cannot_disclose_two_lanes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=1,
            )
            entered = Event()
            release = Event()
            disclosed: list[object] = []
            failures: list[BaseException] = []
            try:
                recall, observe = _prepare_joined(joined)
                recall._claim_for_fanout()
                observe._claim_for_fanout()
                lane = recall._ordered_lane_execution_custodies_for_fanout()[0]
                lane._claim_for_recall_execution(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=recall,
                )
                capsule_type = active_generation_pins._VolatileMemoryProfilePlanCoordinationCapsule
                original_handoff = capsule_type._profile_lane_for_claimed_effect

                def blocked_handoff(capsule: object, **kwargs: object) -> object:
                    entered.set()
                    if not release.wait(timeout=5):
                        raise AssertionError("effect handoff winner was not released")
                    return original_handoff(capsule, **kwargs)  # type: ignore[arg-type]

                def take_effect() -> None:
                    try:
                        disclosed.append(
                            lane._admitted_lane_for_effect(
                                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                                prepared_owner=recall,
                            )
                        )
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
                        lane._admitted_lane_for_effect(
                            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                            prepared_owner=recall,
                        )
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
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_replay_poisons_an_already_claimed_lane_and_its_plan(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=0,
            )
            try:
                recall, observe = _prepare_joined(joined)
                recall._claim_for_fanout()
                lane = recall._ordered_lane_execution_custodies_for_fanout()[0]
                lane._claim_for_recall_execution(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=recall,
                )
                with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                    lane._claim_for_recall_execution(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                    )
                with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                    lane._revalidate_claimed_for_effect(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                    )
                with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                    recall._plan_for_fanout()
                observe._revalidate_ready()
                observe._revoke()
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_concurrent_double_claim_cannot_return_a_winner_after_replay(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=0,
            )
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
                        lane._claim_for_recall_execution(
                            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                            prepared_owner=recall,
                        )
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
                        lane._claim_for_recall_execution(
                            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                            prepared_owner=recall,
                        )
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
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_no_persistence_observe_has_a_distinct_content_free_claim(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=1,
                no_persistence_observe=True,
            )
            try:
                recall, observe = _prepare_joined(joined)
                observe._claim_for_fanout()
                lane = observe._ordered_lane_execution_custodies_for_fanout()[0]
                lane._claim_for_persistence_denied_outcome(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=observe,
                )
                participant, operation_nonce = (
                    lane._participant_and_operation_nonce_for_persistence_denied_outcome(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=observe,
                    )
                )
                self.assertIs(participant, joined.observe_admitted.plan.participants[0])
                self.assertEqual(
                    operation_nonce,
                    joined.observe_admitted.lanes[0].operation_nonce,
                )
                self.assertEqual(
                    _total_memory_provider_calls(joined.fixture),
                    0,
                )
                lane._release_after_invocation(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=observe,
                )
                observe._revalidate_for_fanout()
                recall._revoke()
                observe._revoke()
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_persistence_denied_outcome_handoff_is_exactly_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=1,
                no_persistence_observe=True,
            )
            try:
                recall, observe = _prepare_joined(joined)
                observe._claim_for_fanout()
                lane = observe._ordered_lane_execution_custodies_for_fanout()[0]
                lane._claim_for_persistence_denied_outcome(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=observe,
                )
                participant, operation_nonce = (
                    lane._participant_and_operation_nonce_for_persistence_denied_outcome(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=observe,
                    )
                )
                self.assertIs(participant, joined.observe_admitted.plan.participants[0])
                self.assertEqual(operation_nonce, joined.observe_admitted.lanes[0].operation_nonce)
                with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                    lane._participant_and_operation_nonce_for_persistence_denied_outcome(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=observe,
                    )
                with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                    observe._revalidate_for_fanout()
                recall._revalidate_ready()
                recall._revoke()
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_lane_list_failure_translates_and_revokes_only_exact_operation(self) -> None:
        for fatal in (False, True):
            with self.subTest(fatal=fatal), tempfile.TemporaryDirectory() as tmpdir:
                joined = _build_join_fixture(
                    Path(tmpdir),
                    recall_count=1,
                    observe_count=1,
                )
                injected: BaseException = (
                    _FatalProbe("lane list interrupted")
                    if fatal
                    else ValueError("invalid lane list")
                )
                try:
                    recall, observe = _prepare_joined(joined)
                    recall._claim_for_fanout()
                    with (
                        patch.object(
                            active_generation_pins._VolatileMemoryProfilePlanCoordinationCapsule,
                            "_ordered_profile_lane_execution_custodies",
                            side_effect=injected,
                        ),
                        self.assertRaises(
                            _FatalProbe if fatal else _MemoryProfileCoordinationUnavailable
                        ) as raised,
                    ):
                        recall._ordered_lane_execution_custodies_for_fanout()
                    if fatal:
                        self.assertIs(raised.exception, injected)
                    with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                        recall._revalidate_for_fanout()
                    observe._revalidate_ready()
                    observe._revoke()
                finally:
                    asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_claim_base_exception_preserves_identity_and_revokes_exact_operation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=0,
            )
            fatal = _FatalProbe("lane custody interrupted")
            try:
                recall, observe = _prepare_joined(joined)
                recall._claim_for_fanout()
                lane = recall._ordered_lane_execution_custodies_for_fanout()[0]
                with (
                    patch.object(
                        active_generation_pins._VolatileMemoryProfilePlanCoordinationCapsule,
                        "_claim_profile_lane_execution",
                        side_effect=fatal,
                    ),
                    self.assertRaises(_FatalProbe) as raised,
                ):
                    lane._claim_for_recall_execution(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                    )
                self.assertIs(raised.exception, fatal)
                with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                    recall._revalidate_for_fanout()
                observe._revalidate_ready()
                observe._revoke()
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_effect_base_exception_preserves_identity_and_revokes_exact_operation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=1,
            )
            fatal = _FatalProbe("lane effect access interrupted")
            try:
                recall, observe = _prepare_joined(joined)
                recall._claim_for_fanout()
                observe._claim_for_fanout()
                lane = recall._ordered_lane_execution_custodies_for_fanout()[0]
                lane._claim_for_recall_execution(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=recall,
                )
                with (
                    patch.object(
                        active_generation_pins._VolatileMemoryProfilePlanCoordinationCapsule,
                        "_profile_lane_for_claimed_effect",
                        side_effect=fatal,
                    ),
                    self.assertRaises(_FatalProbe) as raised,
                ):
                    lane._admitted_lane_for_effect(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                    )
                self.assertIs(raised.exception, fatal)
                with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                    recall._revalidate_for_fanout()
                observe._revalidate_for_fanout()
                observe._revoke()
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_lane_custody_is_opaque_noncopyable_and_nonserializable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=0,
            )
            try:
                recall, observe = _prepare_joined(joined)
                recall._claim_for_fanout()
                lane = recall._ordered_lane_execution_custodies_for_fanout()[0]
                provider_id = joined.recall_admitted.plan.participants[0].provider.provider_id
                self.assertNotIn(provider_id, repr(lane))
                self.assertNotIn(str(joined.fixture.memory.app_home), repr(lane))
                for operation in (
                    lambda: copy.copy(lane),
                    lambda: copy.deepcopy(lane),
                    lambda: pickle.dumps(lane),
                    lambda: json.dumps(lane),
                ):
                    with self.assertRaises(TypeError):
                        operation()
                recall._revoke()
                observe._revoke()
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import asyncio
import copy
import json
import pickle
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Barrier, Event, Lock, Thread
from typing import Any
from unittest.mock import patch

import branespace.app.services.memory.operation_coordination.active_generation.plan_admission as plan_admission
from branespace.app.services.extensions.runtime import mount_plugin_runtime
from branespace.app.services.memory.operation_authority.caller_operations import (
    _begin_memory_observe_profile_caller_construction,
    _begin_memory_recall_profile_caller_construction,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryActiveGenerationPinUnavailable,
    _MemoryObservePrebindingPlan,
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
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryRecallParticipant,
)
from tests.support.memory.profiles import profile_scoped_callers as profile_fixtures
from tests.support.memory.profiles.profile_plan_admission import (
    _admit_pin_recall,
    _build_profile_pin_fixture,
    _profile_recall_selections,
)
from tests.support.memory.providers import plugin as pin_fixtures

_NO_PERSISTENCE_POLICY_ID = "agent.memory_policy.no_persistence.v1"
_PERSISTENCE_ADMITTED_POLICY_ID = "agent.memory_policy.persistence_admitted.v1"
_BOUNDED_LIMITS_ID = "agent.memory_limits.bounded.v1"


class _FatalProbe(BaseException):
    pass


class MemoryProfilePreparedCoordinationTests(unittest.TestCase):
    def test_provider_currentness_borrows_exact_mount_reader_and_keeps_live_failures(self):
        from branespace.app.services.extensions.management.lifecycle.commands import (
            disable_plugin,
            enable_plugin,
        )
        from branespace.app.services.memory.operation_coordination.plans import currentness
        from branespace.app.services.memory.operation_coordination.plans.models import (
            MemoryOperationPlanError,
        )
        from branespace.data_layer.common.transactions import admission_rows
        from branespace.data_layer.sqlite.transactions import resources
        from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
        from tests.support.memory.operations.operation_plans import _total_calls

        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = profile_fixtures._build_fixture(Path(tmpdir))
            admitted = None
            try:
                captured = []
                original = plan_admission._admit_memory_recall_profile_participant

                def capture(**kwargs):
                    admission = original(**kwargs)
                    captured.append(admission)
                    return admission

                with patch.object(
                    plan_admission, "_admit_memory_recall_profile_participant", new=capture
                ):
                    admitted = _admit_recall(fixture, count=2)
                self.assertEqual(len(captured), 2)
                providers = tuple(item.provider_currentness for item in captured)
                proofs = tuple(item._published[0] for item in providers)
                reader = fixture.mounted_runtime._published_currentness.reader
                for proof in proofs:
                    self.assertIs(proof._mounted, fixture.mounted_runtime)
                    self.assertIs(proof._state.reader, reader)
                    self.assertFalse(proof._state.owns_reader)
                self.assertIsNot(proofs[0]._state, proofs[1]._state)
                self.assertIsNot(proofs[0]._state.invalidated, proofs[1]._state.invalidated)

                def revalidate(index):
                    return currentness._revalidate_memory_provider_runtime_currentness(
                        runtime_snapshot=fixture.runtime, currentness=providers[index]
                    )

                cursors = tuple(proof._state.cursor for proof in proofs)
                expected = revalidate(0)
                self.assertIsNot(proofs[0]._state.cursor, cursors[0])
                self.assertIs(proofs[1]._state.cursor, cursors[1])
                with (
                    patch.object(
                        resources,
                        "connect_readonly_database",
                        wraps=resources.connect_readonly_database,
                    ) as opened,
                    patch.object(
                        admission_rows,
                        "read_current_preparation_frontier",
                        wraps=admission_rows.read_current_preparation_frontier,
                    ) as snapshots,
                ):
                    self.assertEqual(revalidate(0), expected)
                    revalidate(1)
                self.assertEqual(opened.call_count, 0)
                self.assertEqual(snapshots.call_count, 2)

                with (
                    patch.object(
                        admission_rows,
                        "read_current_preparation_frontier",
                        side_effect=RuntimeError("fixture read fault"),
                    ),
                    self.assertRaises(MemoryOperationPlanError),
                ):
                    revalidate(0)
                self.assertEqual(reader._connection_owner.state().active, 0)
                self.assertFalse(reader._closed)
                self.assertEqual(revalidate(0), expected)
                self.assertEqual(reader._connection_owner.state().active, 0)

                for change in (disable_plugin, enable_plugin):
                    change(
                        home=fixture.memory.app_home,
                        plugin_source_roots=(fixture.memory.source_root,),
                        plugin_id=providers[0]._identity.provider_owner_plugin_id,
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    )
                with self.assertRaises(MemoryOperationPlanError):
                    revalidate(0)
                with self.assertRaises(MemoryOperationPlanError):
                    revalidate(0)
                revalidate(1)
                self.assertTrue(proofs[0]._state.invalidated)
                self.assertIsNot(proofs[0]._state.invalidated, proofs[1]._state.invalidated)
                proofs[0]._state.close()
                self.assertFalse(reader._closed)
                revalidate(1)
                asyncio.run(fixture.mounted_runtime.stop())
                self.assertTrue(reader._closed)
                self.assertEqual(reader._connection_owner.state().active, 0)
                with self.assertRaises(MemoryOperationPlanError):
                    revalidate(1)
                self.assertEqual(_total_calls(fixture.memory), 0)
            finally:
                if admitted is not None:
                    admitted._revoke()
                asyncio.run(fixture.mounted_runtime.stop())

    def test_zero_one_and_many_lane_admissions_transfer_exactly_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = profile_fixtures._build_fixture(Path(tmpdir))
            self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))

            for count in (0, 1, 2):
                with self.subTest(count=count):
                    admitted = _admit_recall(fixture, count=count)
                    self.assertIs(type(admitted), _AdmittedMemoryRecallProfilePlan)
                    self.assertEqual(len(admitted.lanes), count)
                    if admitted.lanes:
                        with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                            admitted.lanes[0]._claim._claim_for_semantic_invocation()
                    capsule = admitted._take_for_profile_coordination(
                        **_recall_transfer_arguments(fixture, admitted)
                    )
                    self.assertIs(
                        type(capsule),
                        _VolatileMemoryProfilePlanCoordinationCapsule,
                    )
                    with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                        admitted._take_for_profile_coordination(
                            **_recall_transfer_arguments(fixture, admitted)
                        )
                    capsule._revoke()

    def test_transfer_rejects_every_equal_or_wrong_custody_identity_and_revokes_lane(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = profile_fixtures._build_fixture(Path(tmpdir))
            self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))
            second_mount = mount_plugin_runtime(
                home=fixture.memory.app_home,
                loading_result=fixture.runtime,
                source_roots=(fixture.memory.source_root,),
            )
            self.addCleanup(lambda: asyncio.run(second_mount.stop()))

            mutations = {
                "home": lambda admitted: {
                    "app_home": fixture.memory.app_home.parent,
                },
                "roots": lambda admitted: {
                    "plugin_source_roots": (fixture.memory.source_root.parent,),
                },
                "mount": lambda admitted: {"mounted_runtime": second_mount},
                "runtime_equal_copy": lambda admitted: {
                    "runtime": replace(fixture.runtime),
                },
                "caller_equal_copy": lambda admitted: {
                    "caller_activation": replace(fixture.agent_activation),
                },
                "plan_equal_copy": lambda admitted: {
                    "final_plan": replace(admitted.plan),
                },
            }
            for name, mutate in mutations.items():
                with self.subTest(name=name):
                    admitted = _admit_recall(fixture, count=1)
                    arguments = _recall_transfer_arguments(fixture, admitted)
                    arguments.update(mutate(admitted))
                    with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                        admitted._take_for_profile_coordination(**arguments)
                    with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                        admitted.lanes[0]._claim._claim_for_semantic_invocation()

    def test_recall_and_observe_custody_cannot_be_crossed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = profile_fixtures._build_fixture(Path(tmpdir))
            self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))
            recall = _admit_recall(fixture, count=0)
            observe = _admit_empty_observe(fixture)

            self.assertIs(type(recall), _AdmittedMemoryRecallProfilePlan)
            self.assertIs(type(observe), _AdmittedMemoryObserveProfilePlan)
            self.assertFalse(hasattr(recall, "_claim_for_fanout"))
            self.assertFalse(hasattr(observe, "_claim_for_fanout"))
            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                recall._take_for_profile_coordination(
                    app_home=fixture.memory.app_home,
                    plugin_source_roots=(fixture.memory.source_root,),
                    mounted_runtime=fixture.mounted_runtime,
                    runtime=fixture.runtime,
                    caller_activation=fixture.agent_activation,
                    final_plan=observe.plan,  # type: ignore[arg-type]
                )

            capsule = observe._take_for_profile_coordination(
                app_home=fixture.memory.app_home,
                plugin_source_roots=(fixture.memory.source_root,),
                mounted_runtime=fixture.mounted_runtime,
                runtime=fixture.runtime,
                caller_activation=fixture.agent_activation,
                final_plan=observe.plan,
            )
            capsule._revoke()

    def test_revocation_before_transfer_is_sticky_and_cascades_to_lane(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = profile_fixtures._build_fixture(Path(tmpdir))
            self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))
            admitted = _admit_recall(fixture, count=1)

            admitted._revoke()

            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                admitted._take_for_profile_coordination(
                    **_recall_transfer_arguments(fixture, admitted)
                )
            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                admitted.lanes[0]._claim._claim_for_semantic_invocation()

    def test_capsule_revocation_cascades_to_its_exact_original_lanes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = profile_fixtures._build_fixture(Path(tmpdir))
            self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))
            admitted = _admit_recall(fixture, count=1)
            original_lane = admitted.lanes[0]
            capsule = admitted._take_for_profile_coordination(
                **_recall_transfer_arguments(fixture, admitted)
            )

            object.__setattr__(admitted, "lanes", ())
            capsule._revoke()

            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                original_lane._claim._claim_for_semantic_invocation()

    def test_transfer_revalidates_wrapper_lane_and_plan_structure_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = profile_fixtures._build_fixture(Path(tmpdir))
            self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))

            mutations = {
                "wrapper_lanes": lambda admitted: object.__setattr__(
                    admitted,
                    "lanes",
                    (),
                ),
                "operation_nonce": lambda admitted: object.__setattr__(
                    admitted.lanes[0],
                    "operation_nonce",
                    "not-a-valid-operation-nonce",
                ),
                "participant_caller_equal_copy": lambda admitted: object.__setattr__(
                    admitted.plan.participants[0],
                    "caller_activation",
                    replace(fixture.agent_activation),
                ),
                "participants_list": lambda admitted: object.__setattr__(
                    admitted.plan,
                    "participants",
                    list(admitted.plan.participants),
                ),
            }
            for name, mutate in mutations.items():
                with self.subTest(name=name):
                    admitted = _admit_recall(fixture, count=1)
                    original_lane = admitted.lanes[0]
                    mutate(admitted)

                    with self.assertRaises(_MemoryActiveGenerationPinUnavailable) as raised:
                        admitted._take_for_profile_coordination(
                            **_recall_transfer_arguments(fixture, admitted)
                        )
                    self.assertEqual(
                        str(raised.exception),
                        "Memory active-generation pin unavailable.",
                    )
                    with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                        original_lane._claim._claim_for_semantic_invocation()

    def test_equal_copy_admission_evidence_substitution_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = profile_fixtures._build_fixture(Path(tmpdir))
            self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))

            mutations = {
                "selection": lambda admission: object.__setattr__(
                    admission,
                    "selection",
                    replace(admission.selection),
                ),
                "provider_currentness": lambda admission: object.__setattr__(
                    admission,
                    "provider_currentness",
                    replace(admission.provider_currentness),
                ),
                "resolver_inspection_fact": lambda admission: object.__setattr__(
                    admission,
                    "resolver_inspected",
                    False,
                ),
            }
            for name, mutate in mutations.items():
                with self.subTest(name=name):
                    admitted, admission = _admit_recall_with_captured_admission(
                        fixture,
                        count=1,
                    )
                    original_lane = admitted.lanes[0]
                    mutate(admission)

                    with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                        admitted._take_for_profile_coordination(
                            **_recall_transfer_arguments(fixture, admitted)
                        )
                    with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                        original_lane._claim._claim_for_semantic_invocation()

    def test_active_embedding_and_resolver_evidence_substitution_is_rejected(self) -> None:
        for name in (
            "embedding_tuple",
            "embedding_seal",
            "resolver_reference",
        ):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmpdir:
                fixture = _build_profile_pin_fixture(Path(tmpdir))
                self.addCleanup(lambda current=fixture: asyncio.run(current.mounted_runtime.stop()))
                pin_fixtures._insert_active_generation(fixture.pin)
                admitted, admission = _admit_pin_recall_with_captured_admission(fixture)
                original_lane = admitted.lanes[0]
                embedding_currentness = admission.embedding_currentness
                self.assertEqual(len(embedding_currentness), 1)
                self.assertIsNotNone(admission.selected_resolver)

                if name == "embedding_tuple":
                    replacement = tuple(list(embedding_currentness))
                    self.assertIsNot(replacement, embedding_currentness)
                    object.__setattr__(admission, "embedding_currentness", replacement)
                elif name == "embedding_seal":
                    object.__setattr__(
                        admission,
                        "embedding_currentness",
                        (replace(embedding_currentness[0]),),
                    )
                else:
                    object.__setattr__(
                        admission,
                        "selected_resolver",
                        replace(admission.selected_resolver),
                    )

                with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                    admitted._take_for_profile_coordination(
                        app_home=fixture.pin.app_home,
                        plugin_source_roots=(fixture.pin.source_root,),
                        mounted_runtime=fixture.mounted_runtime,
                        runtime=fixture.runtime,
                        caller_activation=fixture.agent_activation,
                        final_plan=admitted.plan,
                    )
                with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                    original_lane._active_pin._reveal_for_same_provider_context()

    def test_two_lane_reorder_or_tuple_substitution_revokes_both_originals(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = profile_fixtures._build_fixture(Path(tmpdir))
            self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))

            for name, substitute in (
                ("reversed", lambda lanes: tuple(reversed(lanes))),
                ("equal_copy", lambda lanes: tuple(list(lanes))),
            ):
                with self.subTest(name=name):
                    admitted = _admit_recall(fixture, count=2)
                    original_lanes = admitted.lanes
                    replacement = substitute(original_lanes)
                    self.assertIsNot(replacement, original_lanes)
                    object.__setattr__(admitted, "lanes", replacement)

                    with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                        admitted._take_for_profile_coordination(
                            **_recall_transfer_arguments(fixture, admitted)
                        )
                    for lane in original_lanes:
                        with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                            lane._claim._claim_for_semantic_invocation()

    def test_transfer_time_fatal_error_preserves_identity_and_revokes_lane(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = profile_fixtures._build_fixture(Path(tmpdir))
            self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))
            admitted = _admit_recall(fixture, count=1)
            original_lane = admitted.lanes[0]
            fatal = _FatalProbe("profile coordination interruption")

            with (
                patch.object(
                    PreparedMemoryRecallParticipant,
                    "__post_init__",
                    side_effect=fatal,
                ),
                self.assertRaises(_FatalProbe) as raised,
            ):
                admitted._take_for_profile_coordination(
                    **_recall_transfer_arguments(fixture, admitted)
                )

            self.assertIs(raised.exception, fatal)
            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                original_lane._claim._claim_for_semantic_invocation()

    def test_nonzero_no_persistence_observe_transfers_without_generic_plan_claim(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = profile_fixtures._build_fixture(Path(tmpdir))
            self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))
            admitted = _admit_no_persistence_observe(fixture)

            self.assertIs(type(admitted), _AdmittedMemoryObserveProfilePlan)
            self.assertEqual(len(admitted.lanes), 1)
            self.assertFalse(hasattr(admitted, "_claim_for_fanout"))
            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                admitted.lanes[0]._claim._claim_for_semantic_invocation()
            capsule = admitted._take_for_profile_coordination(
                app_home=fixture.memory.app_home,
                plugin_source_roots=(fixture.memory.source_root,),
                mounted_runtime=fixture.mounted_runtime,
                runtime=fixture.runtime,
                caller_activation=fixture.agent_activation,
                final_plan=admitted.plan,
            )
            capsule._revoke()
            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                admitted.lanes[0]._claim._claim_for_semantic_invocation()

    def test_persistence_admitted_observe_consumes_raw_claim_before_transfer(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = profile_fixtures._build_fixture(Path(tmpdir))
            self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))
            selections = (
                replace(
                    fixture.observe_prebinding[0],
                    policy=MemoryPolicyProfile(_PERSISTENCE_ADMITTED_POLICY_ID),
                    limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
                ),
            )
            claim = _begin_memory_observe_profile_caller_construction(
                outer_prebinding=fixture.outer_prebinding,
                selections=selections,
            )
            admitted = _admit_memory_observe_profile_plan(
                home=fixture.memory.app_home,
                plugin_source_roots=(fixture.memory.source_root,),
                mounted_runtime=fixture.mounted_runtime,
                prebinding_plan=_MemoryObservePrebindingPlan(
                    caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
                    selections=selections,
                ),
                admission_lease=claim._begin_plan_admission(selections=selections),
            )

            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                admitted.lanes[0]._claim._claim_for_semantic_invocation()
            capsule = admitted._take_for_profile_coordination(
                app_home=fixture.memory.app_home,
                plugin_source_roots=(fixture.memory.source_root,),
                mounted_runtime=fixture.mounted_runtime,
                runtime=fixture.runtime,
                caller_activation=fixture.agent_activation,
                final_plan=admitted.plan,
            )
            capsule._revoke()

    def test_capsule_revocation_also_revokes_an_exact_active_pin(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_pin_fixture(Path(tmpdir))
            self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))
            pin_fixtures._insert_active_generation(fixture.pin)
            admitted = _admit_pin_recall(fixture, pin_fixtures.ACTIVE_SCOPE_ID)
            active_pin = admitted.lanes[0]._active_pin
            capsule = admitted._take_for_profile_coordination(
                app_home=fixture.pin.app_home,
                plugin_source_roots=(fixture.pin.source_root,),
                mounted_runtime=fixture.mounted_runtime,
                runtime=fixture.runtime,
                caller_activation=fixture.agent_activation,
                final_plan=admitted.plan,
            )

            capsule._revoke()

            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                active_pin._reveal_for_same_provider_context()

    def test_capsule_constructor_requires_the_private_admission_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = profile_fixtures._build_fixture(Path(tmpdir))
            self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))
            admitted = _admit_recall(fixture, count=0)

            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                _VolatileMemoryProfilePlanCoordinationCapsule(
                    _guard=object(),
                    app_home=fixture.memory.app_home,
                    plugin_source_roots=(fixture.memory.source_root,),
                    mounted_runtime=fixture.mounted_runtime,
                    runtime=fixture.runtime,
                    caller_activation=fixture.agent_activation,
                    final_plan=admitted.plan,
                    admissions=(),
                )

            capsule = admitted._take_for_profile_coordination(
                **_recall_transfer_arguments(fixture, admitted)
            )
            capsule._revoke()

    def test_parallel_transfer_returns_one_capsule_and_replay_poisons_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = profile_fixtures._build_fixture(Path(tmpdir))
            self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))
            admitted = _admit_recall(fixture, count=1)
            barrier = Barrier(2)
            result_lock = Lock()
            capsules: list[_VolatileMemoryProfilePlanCoordinationCapsule] = []
            failures: list[BaseException] = []

            def transfer() -> None:
                barrier.wait()
                try:
                    capsule = admitted._take_for_profile_coordination(
                        **_recall_transfer_arguments(fixture, admitted)
                    )
                except BaseException as exc:
                    with result_lock:
                        failures.append(exc)
                else:
                    with result_lock:
                        capsules.append(capsule)

            threads = tuple(Thread(target=transfer, daemon=True) for _ in range(2))
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=10)

            self.assertTrue(all(not thread.is_alive() for thread in threads))
            self.assertEqual(len(capsules), 1)
            self.assertEqual(len(failures), 1)
            self.assertIs(type(failures[0]), _MemoryActiveGenerationPinUnavailable)
            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                admitted.lanes[0]._claim._claim_for_semantic_invocation()
            capsules[0]._revoke()

    def test_raw_claim_winning_bind_race_prevents_profile_admission_publication(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = profile_fixtures._build_fixture(Path(tmpdir))
            self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))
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

            try:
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
                    self.assertTrue(bind_entered.wait(timeout=5))
                    self.assertEqual(len(captured_lanes), 1)
                    captured_lanes[0]._claim._claim_for_semantic_invocation()
                    release_bind.set()
                    thread.join(timeout=5)
                    self.assertFalse(thread.is_alive())
            finally:
                release_bind.set()

            self.assertEqual(admitted_plans, [])
            self.assertEqual(len(failures), 1)
            self.assertIs(type(failures[0]), _MemoryActiveGenerationPinUnavailable)
            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                captured_lanes[0]._claim._claim_for_semantic_invocation()

    def test_profile_admission_owners_and_capsule_are_opaque_and_nonserializable(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = profile_fixtures._build_fixture(Path(tmpdir))
            self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))
            admitted = _admit_recall(fixture, count=1)
            original_lane = admitted.lanes[0]
            provider_id = admitted.plan.participants[0].selection.provider_id

            self.assertNotIn(provider_id, repr(admitted))
            self.assertNotIn(str(fixture.memory.app_home), repr(admitted._claim))
            for operation in (
                lambda: copy.copy(admitted),
                lambda: copy.deepcopy(admitted),
                lambda: pickle.dumps(admitted),
                lambda: json.dumps(admitted),
            ):
                with self.assertRaises(TypeError):
                    operation()

            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                replace(admitted)
            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                original_lane._claim._claim_for_semantic_invocation()
            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                admitted._take_for_profile_coordination(
                    **_recall_transfer_arguments(fixture, admitted)
                )

            admitted = _admit_recall(fixture, count=1)
            capsule = admitted._take_for_profile_coordination(
                **_recall_transfer_arguments(fixture, admitted)
            )
            self.assertNotIn(provider_id, repr(capsule))
            self.assertNotIn(str(fixture.memory.app_home), repr(capsule))
            for operation in (
                lambda: copy.copy(capsule),
                lambda: copy.deepcopy(capsule),
                lambda: pickle.dumps(capsule),
                lambda: json.dumps(capsule),
            ):
                with self.assertRaises(TypeError):
                    operation()
            capsule._revoke()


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


def _admit_recall_with_captured_admission(
    fixture: profile_fixtures._Fixture,
    *,
    count: int,
) -> tuple[_AdmittedMemoryRecallProfilePlan, Any]:
    captured: list[Any] = []
    original = plan_admission._admit_memory_recall_profile_participant

    def capture(**kwargs: Any) -> Any:
        admission = original(**kwargs)
        captured.append(admission)
        return admission

    with patch.object(
        plan_admission,
        "_admit_memory_recall_profile_participant",
        side_effect=capture,
    ):
        admitted = _admit_recall(fixture, count=count)
    if len(captured) != count:
        raise AssertionError("expected one captured admission per Recall lane")
    return admitted, captured[0]


def _admit_pin_recall_with_captured_admission(
    fixture: Any,
) -> tuple[_AdmittedMemoryRecallProfilePlan, Any]:
    captured: list[Any] = []
    original = plan_admission._admit_memory_recall_profile_participant

    def capture(**kwargs: Any) -> Any:
        admission = original(**kwargs)
        captured.append(admission)
        return admission

    with patch.object(
        plan_admission,
        "_admit_memory_recall_profile_participant",
        side_effect=capture,
    ):
        admitted = _admit_pin_recall(fixture, pin_fixtures.ACTIVE_SCOPE_ID)
    if len(captured) != 1:
        raise AssertionError("expected one captured active Recall admission")
    return admitted, captured[0]


def _admit_empty_observe(
    fixture: profile_fixtures._Fixture,
) -> _AdmittedMemoryObserveProfilePlan:
    selections = ()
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


def _admit_no_persistence_observe(
    fixture: profile_fixtures._Fixture,
) -> _AdmittedMemoryObserveProfilePlan:
    selections = (
        replace(
            fixture.observe_prebinding[0],
            policy=MemoryPolicyProfile(_NO_PERSISTENCE_POLICY_ID),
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


def _recall_transfer_arguments(
    fixture: profile_fixtures._Fixture,
    admitted: _AdmittedMemoryRecallProfilePlan,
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

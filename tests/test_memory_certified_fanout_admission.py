from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

from branespace.app.services.memory_operations import active_generation_pins, fanout
from branespace.app.services.memory_operations.active_generation_pin_values import (
    _CertifiedUnpinnedMemoryObserveParticipant,
    _CertifiedUnpinnedMemoryRecallParticipant,
    _MemoryActiveGenerationPinUnavailable,
    _MemoryObservePrebindingPlan,
    _MemoryObservePrebindingSelection,
    _MemoryRecallPrebindingPlan,
    _MemoryRecallPrebindingSelection,
)
from branespace.app.services.memory_operations.active_generation_pins import (
    _admit_memory_observe_plan,
    _admit_memory_recall_plan,
)
from branespace.app.services.memory_operations.dtos import (
    MemoryLimitsProfile,
    MemoryPolicyProfile,
)
from branespace.app.services.memory_operations.fanout import (
    _invoke_memory_observe_plan,
    _invoke_memory_recall_plan,
)
from branespace.app.services.memory_operations.observations import (
    _seal_memory_observe_envelope,
)
from branespace.app.services.memory_operations.recall_invocations import (
    _invoke_memory_recall_participant,
)
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests import test_memory_active_generation_pin_materialization as pin_fixtures
from tests import test_memory_active_generation_semantic_invocation as semantic_fixtures
from tests import test_memory_operation_fanout as fanout_fixtures
from tests import test_memory_operation_plans as plan_fixtures

_PERSISTENCE_ADMITTED_POLICY_ID = "agent.memory_policy.persistence_admitted.v1"
_NO_PERSISTENCE_POLICY_ID = "agent.memory_policy.no_persistence.v1"
_BOUNDED_LIMITS_ID = "agent.memory_limits.bounded.v1"


class _FatalProbe(BaseException):
    pass


class MemoryCertifiedFanoutAdmissionTests(unittest.TestCase):
    def test_unpinned_recall_and_observe_are_certified_without_pin_database_access(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = fanout_fixtures._build_fixture(Path(tmpdir))
            recall_prebinding = _recall_prebinding_plan(fixture, provider_numbers=(1,))
            observe_prebinding = _observe_prebinding_plan(fixture, provider_numbers=(1,))

            with patch.object(
                active_generation_pins,
                "_prepare_memory_active_generation_pin_database",
                side_effect=AssertionError("pin database must not open"),
            ):
                recall = _admit_memory_recall_plan(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.source_root,),
                    mounted_runtime=fixture.mounted_runtime,
                    prebinding_plan=recall_prebinding,
                )
                observe = _admit_memory_observe_plan(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.source_root,),
                    mounted_runtime=fixture.mounted_runtime,
                    prebinding_plan=observe_prebinding,
                )

            self.assertIs(type(recall.lanes[0]), _CertifiedUnpinnedMemoryRecallParticipant)
            self.assertIs(type(observe.lanes[0]), _CertifiedUnpinnedMemoryObserveParticipant)
            self.assertIsNone(recall.plan.participants[0].selection.dependency.query_embedding)
            self.assertIsNone(observe.plan.participants[0].selection.dependency.document_embedding)
            recall._revoke()
            observe._revoke()

    def test_every_operation_nonce_is_allocated_before_first_lane_admission(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = fanout_fixtures._build_fixture(Path(tmpdir))
            prebinding = _recall_prebinding_plan(fixture, provider_numbers=(1, 2))
            fixed = (
                UUID("11111111-1111-4111-8111-111111111111"),
                UUID("22222222-2222-4222-8222-222222222222"),
            )
            events: list[str] = []
            allocations = iter(fixed)
            original_admit = active_generation_pins._admit_memory_recall_participant

            def allocate_uuid():
                events.append("allocate")
                try:
                    return next(allocations)
                except StopIteration:
                    return uuid4()

            def admit_lane(**kwargs):
                events.append(f"admit:{kwargs['operation_nonce']}")
                return original_admit(**kwargs)

            with (
                patch.object(active_generation_pins, "uuid4", side_effect=allocate_uuid),
                patch.object(
                    active_generation_pins,
                    "_admit_memory_recall_participant",
                    side_effect=admit_lane,
                ),
            ):
                admitted = _admit_memory_recall_plan(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.source_root,),
                    mounted_runtime=fixture.mounted_runtime,
                    prebinding_plan=prebinding,
                )

            self.assertEqual(events[:2], ["allocate", "allocate"])
            self.assertEqual(
                tuple(lane.operation_nonce for lane in admitted.lanes),
                tuple(str(value) for value in fixed),
            )
            admitted._revoke()

    def test_later_admission_failure_revokes_every_earlier_lane(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = fanout_fixtures._build_fixture(Path(tmpdir))
            prebinding = _recall_prebinding_plan(fixture, provider_numbers=(1, 2))
            original_admit = active_generation_pins._admit_memory_recall_participant
            captured = []

            def admit_lane(**kwargs):
                if captured:
                    raise _MemoryActiveGenerationPinUnavailable("later lane unavailable")
                lane = original_admit(**kwargs)
                captured.append(lane)
                return lane

            with (
                patch.object(
                    active_generation_pins,
                    "_admit_memory_recall_participant",
                    side_effect=admit_lane,
                ),
                self.assertRaises(_MemoryActiveGenerationPinUnavailable),
            ):
                _admit_memory_recall_plan(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.source_root,),
                    mounted_runtime=fixture.mounted_runtime,
                    prebinding_plan=prebinding,
                )

            self.assertEqual(len(captured), 1)
            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                captured[0]._claim._claim_for_semantic_invocation()

    def test_profile_failure_revokes_the_just_created_lane(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = fanout_fixtures._build_fixture(Path(tmpdir))
            captured = []
            original_admit = active_generation_pins._admit_memory_recall_participant

            def admit_lane(**kwargs):
                lane = original_admit(**kwargs)
                captured.append(lane)
                return lane

            with (
                patch.object(
                    active_generation_pins,
                    "_admit_memory_recall_participant",
                    side_effect=admit_lane,
                ),
                patch.object(
                    active_generation_pins,
                    "_resolve_memory_recall_execution_profile",
                    side_effect=ValueError("profile drift"),
                ),
                self.assertRaises(_MemoryActiveGenerationPinUnavailable),
            ):
                _admit_memory_recall_plan(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.source_root,),
                    mounted_runtime=fixture.mounted_runtime,
                    prebinding_plan=_recall_prebinding_plan(fixture, provider_numbers=(1,)),
                )

            self.assertEqual(len(captured), 1)
            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                captured[0]._claim._claim_for_semantic_invocation()

    def test_admitted_plan_cannot_be_subsetted_or_reordered(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = fanout_fixtures._build_fixture(Path(tmpdir))
            admitted = _admit_memory_recall_plan(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                mounted_runtime=fixture.mounted_runtime,
                prebinding_plan=_recall_prebinding_plan(fixture, provider_numbers=(1, 2)),
            )

            for lanes in (admitted.lanes[:1], tuple(reversed(admitted.lanes))):
                with (
                    self.subTest(lanes=lanes),
                    self.assertRaises(_MemoryActiveGenerationPinUnavailable),
                ):
                    replace(
                        admitted,
                        plan=replace(
                            admitted.plan,
                            participants=tuple(lane.participant for lane in lanes),
                        ),
                        lanes=lanes,
                    )
            admitted._revoke()

    def test_no_persistence_observe_never_inspects_a_generation_resolver(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = fanout_fixtures._build_fixture(Path(tmpdir))
            prebinding = _observe_prebinding_plan(
                fixture,
                provider_numbers=(1,),
                policy_id=_NO_PERSISTENCE_POLICY_ID,
            )
            with (
                patch.object(
                    active_generation_pins,
                    "_exact_pin_resolver_or_none",
                    side_effect=AssertionError("resolver inspection must not run"),
                ),
                patch.object(
                    active_generation_pins,
                    "_prepare_memory_active_generation_pin_database",
                    side_effect=AssertionError("pin database must not open"),
                ),
            ):
                admitted = _admit_memory_observe_plan(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.source_root,),
                    mounted_runtime=fixture.mounted_runtime,
                    prebinding_plan=prebinding,
                )

            self.assertIs(type(admitted.lanes[0]), _CertifiedUnpinnedMemoryObserveParticipant)
            admitted._revoke()

    def test_base_exception_revokes_attempted_and_unattempted_fanout_lanes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = fanout_fixtures._build_fixture(Path(tmpdir))
            admitted = _admit_memory_recall_plan(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                mounted_runtime=fixture.mounted_runtime,
                prebinding_plan=_recall_prebinding_plan(fixture, provider_numbers=(1, 2)),
            )
            fatal = _FatalProbe("semantic interruption")
            with (
                patch.object(
                    fanout,
                    "_invoke_memory_recall_participant",
                    side_effect=fatal,
                ),
                self.assertRaises(_FatalProbe) as raised,
            ):
                _invoke_memory_recall_plan(
                    app_home=fixture.app_home,
                    plugin_source_roots=(fixture.source_root,),
                    mounted_runtime=fixture.mounted_runtime,
                    plan=admitted,
                    text_inputs=("private cleanup sentinel",),
                    parent_operation_id=str(uuid4()),
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    vault=None,
                    revalidate_outer_flow=lambda: None,
                )

            self.assertIs(raised.exception, fatal)
            for lane in admitted.lanes:
                with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                    lane._claim._claim_for_semantic_invocation()

    def test_base_exception_during_fanout_validation_still_revokes_the_plan(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = fanout_fixtures._build_fixture(Path(tmpdir))
            admitted = _admit_memory_recall_plan(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                mounted_runtime=fixture.mounted_runtime,
                prebinding_plan=_recall_prebinding_plan(fixture, provider_numbers=(1,)),
            )
            fatal = _FatalProbe("validation interruption")
            with (
                patch.object(fanout, "_validate_structural_inputs", side_effect=fatal),
                self.assertRaises(_FatalProbe) as raised,
            ):
                _invoke_memory_recall_plan(
                    app_home=fixture.app_home,
                    plugin_source_roots=(fixture.source_root,),
                    mounted_runtime=fixture.mounted_runtime,
                    plan=admitted,
                    text_inputs=("private validation sentinel",),
                    parent_operation_id=str(uuid4()),
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    vault=None,
                    revalidate_outer_flow=lambda: None,
                )

            self.assertIs(raised.exception, fatal)
            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                admitted._claim._claim_for_fanout(admitted)
            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                admitted.lanes[0]._claim._claim_for_semantic_invocation()

    def test_empty_and_active_recall_flow_through_real_certified_fanout(self) -> None:
        for state in ("empty", "active"):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as tmpdir:
                fixture = semantic_fixtures._build_fixture(Path(tmpdir))
                if state == "active":
                    pin_fixtures._insert_active_generation(fixture.base)
                scope_id = (
                    pin_fixtures.EMPTY_SCOPE_ID
                    if state == "empty"
                    else pin_fixtures.ACTIVE_SCOPE_ID
                )
                selection = replace(
                    pin_fixtures._recall_selection(scope_id),
                    policy=MemoryPolicyProfile(_PERSISTENCE_ADMITTED_POLICY_ID),
                    limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
                )
                admitted = _admit_memory_recall_plan(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.source_root,),
                    mounted_runtime=fixture.base.mounted_runtime,
                    prebinding_plan=_MemoryRecallPrebindingPlan(
                        caller_plugin_id=pin_fixtures.CALLER_PLUGIN_ID,
                        selections=(selection,),
                    ),
                )
                semantic_fixtures._grant_recall(fixture, admitted.lanes[0])
                if state == "active":
                    semantic_fixtures._grant_embedding(fixture)
                    semantic_fixtures._set_mode(fixture, "active_recall_success")

                result = _invoke_memory_recall_plan(
                    app_home=fixture.app_home,
                    plugin_source_roots=(fixture.source_root,),
                    mounted_runtime=fixture.base.mounted_runtime,
                    plan=admitted,
                    text_inputs=(semantic_fixtures._PROMPT_SENTINEL,),
                    parent_operation_id=str(uuid4()),
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    vault=None,
                    revalidate_outer_flow=lambda: None,
                )

                self.assertEqual(result.fanout_state, "succeeded")
                self.assertEqual(
                    result.lanes[0].lane_state,
                    "valid_empty" if state == "empty" else "contributed",
                )
                if state == "empty":
                    self.assertEqual(semantic_fixtures._handler_calls(fixture), ())
                    self.assertEqual(semantic_fixtures._model_calls(fixture), ())
                else:
                    self.assertEqual(
                        semantic_fixtures._only_handler_call(fixture)["phases"],
                        ["confirmed_before_embedding", "embedded", "confirmed_before_reveal"],
                    )
                    self.assertEqual(len(semantic_fixtures._model_calls(fixture)), 1)

    def test_stripped_empty_wrapper_is_rejected_before_any_disclosure(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = semantic_fixtures._build_fixture(Path(tmpdir))
            selection = replace(
                pin_fixtures._recall_selection(pin_fixtures.EMPTY_SCOPE_ID),
                policy=MemoryPolicyProfile(_PERSISTENCE_ADMITTED_POLICY_ID),
                limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
            )
            admitted = _admit_memory_recall_plan(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                mounted_runtime=fixture.base.mounted_runtime,
                prebinding_plan=_MemoryRecallPrebindingPlan(
                    caller_plugin_id=pin_fixtures.CALLER_PLUGIN_ID,
                    selections=(selection,),
                ),
            )
            semantic_fixtures._grant_recall(fixture, admitted.lanes[0])

            result = _invoke_memory_recall_participant(
                app_home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                mounted_runtime=fixture.base.mounted_runtime,
                participant=admitted.lanes[0].participant,  # type: ignore[arg-type]
                text_inputs=(semantic_fixtures._PROMPT_SENTINEL,),
                operation_id=admitted.lanes[0].operation_nonce,
                parent_operation_id=str(uuid4()),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                vault=None,
                revalidate_outer_flow=lambda: None,
            )

            self.assertEqual(result.invocation_state, "unavailable")
            self.assertEqual(semantic_fixtures._handler_calls(fixture), ())
            self.assertEqual(semantic_fixtures._model_calls(fixture), ())
            self.assertEqual(semantic_fixtures._memory_events(fixture), ())
            admitted._revoke()

    def test_empty_and_active_observe_flow_through_real_certified_fanout(self) -> None:
        for state in ("empty", "active"):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as tmpdir:
                fixture = semantic_fixtures._build_fixture(Path(tmpdir))
                if state == "active":
                    pin_fixtures._insert_active_generation(fixture.base)
                scope_id = (
                    pin_fixtures.EMPTY_SCOPE_ID
                    if state == "empty"
                    else pin_fixtures.ACTIVE_SCOPE_ID
                )
                selection = replace(
                    pin_fixtures._observe_selection(scope_id),
                    policy=MemoryPolicyProfile(_PERSISTENCE_ADMITTED_POLICY_ID),
                    limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
                )
                admitted = _admit_memory_observe_plan(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.source_root,),
                    mounted_runtime=fixture.base.mounted_runtime,
                    prebinding_plan=_MemoryObservePrebindingPlan(
                        caller_plugin_id=pin_fixtures.CALLER_PLUGIN_ID,
                        selections=(selection,),
                    ),
                )
                semantic_fixtures._grant_observe(fixture, admitted.lanes[0])
                semantic_fixtures._grant_embedding(fixture)
                semantic_fixtures._set_mode(
                    fixture,
                    "empty_observe_establish" if state == "empty" else "active_observe_success",
                )

                result = _invoke_memory_observe_plan(
                    app_home=fixture.app_home,
                    plugin_source_roots=(fixture.source_root,),
                    mounted_runtime=fixture.base.mounted_runtime,
                    plan=admitted,
                    envelope=_seal_memory_observe_envelope(
                        text_inputs=(semantic_fixtures._PROMPT_SENTINEL,),
                        causal_exclusion_id=str(uuid4()),
                    ),
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    vault=None,
                    revalidate_outer_flow=lambda: None,
                )

                self.assertEqual(result.fanout_state, "completed")
                self.assertEqual(result.lanes[0].lane_state, "observed")
                self.assertEqual(result.lanes[0].disposition, "retained")
                self.assertEqual(len(semantic_fixtures._model_calls(fixture)), 1)
                self.assertEqual(
                    semantic_fixtures._only_handler_call(fixture)["phases"],
                    (
                        ["confirmed_empty", "embedded", "established"]
                        if state == "empty"
                        else ["confirmed_before_embedding", "embedded", "confirmed_in_commit"]
                    ),
                )


def _recall_prebinding_plan(
    fixture: fanout_fixtures._Fixture,
    *,
    provider_numbers: tuple[int, ...],
) -> _MemoryRecallPrebindingPlan:
    selections = tuple(
        plan_fixtures._recall_selection(
            fixture.plan_fixture,
            provider_number=provider_number,
            ordinal=index,
        )
        for index, provider_number in enumerate(provider_numbers)
    )
    return _MemoryRecallPrebindingPlan(
        caller_plugin_id=plan_fixtures.CALLER_PLUGIN_ID,
        selections=tuple(
            _MemoryRecallPrebindingSelection(
                provider_id=selection.provider_id,
                participant_ordinal=selection.participant_ordinal,
                participant_required=selection.participant_required,
                memory_scope=selection.memory_scope,
                recipient=selection.recipient,
                downstream_flow=selection.downstream_flow,
                policy=MemoryPolicyProfile(_PERSISTENCE_ADMITTED_POLICY_ID),
                limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
                dependency_id=selection.dependency.dependency_id,
            )
            for selection in selections
        ),
    )


def _observe_prebinding_plan(
    fixture: fanout_fixtures._Fixture,
    *,
    provider_numbers: tuple[int, ...],
    policy_id: str = _PERSISTENCE_ADMITTED_POLICY_ID,
) -> _MemoryObservePrebindingPlan:
    selections = tuple(
        plan_fixtures._observe_selection(
            fixture.plan_fixture,
            provider_number=provider_number,
            ordinal=index,
        )
        for index, provider_number in enumerate(provider_numbers)
    )
    return _MemoryObservePrebindingPlan(
        caller_plugin_id=plan_fixtures.CALLER_PLUGIN_ID,
        selections=tuple(
            _MemoryObservePrebindingSelection(
                provider_id=selection.provider_id,
                participant_ordinal=selection.participant_ordinal,
                participant_required=selection.participant_required,
                memory_scope=selection.memory_scope,
                recipient=selection.recipient,
                downstream_flow=selection.downstream_flow,
                policy=MemoryPolicyProfile(policy_id),
                limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
                dependency_id=selection.dependency.dependency_id,
                retention_inference=selection.dependency.retention_inference,
            )
            for selection in selections
        ),
    )


if __name__ == "__main__":
    unittest.main()

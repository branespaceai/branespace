from __future__ import annotations

import ast
import inspect
import tempfile
import unittest
from dataclasses import dataclass, replace
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

from branespace.app.services.memory_operations import (
    fanout,
    observe_invocations,
    recall_invocations,
)
from branespace.app.services.memory_operations.active_generation_pin_values import (
    _CertifiedUnpinnedMemoryObserveParticipant,
    _CertifiedUnpinnedMemoryRecallParticipant,
)
from branespace.app.services.memory_operations.active_generation_pins import (
    _AdmittedMemoryObservePlan,
    _AdmittedMemoryRecallPlan,
    _VolatileMemoryPlanAdmissionClaim,
)
from branespace.app.services.memory_operations.dtos import (
    MemoryLimitsProfile,
    MemoryPolicyProfile,
)
from branespace.app.services.memory_operations.fanout import (
    _invoke_memory_observe_plan,
    _invoke_memory_recall_plan,
    _MemoryObserveFanoutResult,
    _MemoryRecallFanoutResult,
)
from branespace.app.services.memory_operations.observations import (
    _seal_memory_observe_envelope,
    _SealedMemoryObserveEnvelope,
)
from branespace.app.services.memory_operations.observe_invocations import (
    _MemoryObserveParticipantInvocationResult,
)
from branespace.app.services.memory_operations.plans import (
    MemoryObserveParticipantSelection,
    MemoryRecallParticipantSelection,
    PreparedMemoryObservePlan,
    PreparedMemoryRecallPlan,
)
from branespace.app.services.memory_operations.recall_invocations import (
    _MemoryRecallParticipantInvocationResult,
)
from branespace.app.services.plugin_runtime import (
    MountedPluginRuntime,
    mount_plugin_runtime,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.events.store import read_events_by_type
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory_operation_invocations import (
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.memory_operations import (
    MemoryObserveResponse,
    MemoryRecallResponse,
)
from tests import test_memory_operation_plans as plan_fixtures

_PROMPT_SENTINEL = "private fanout prompt sentinel 51b3"
_RECALL_ONE_SENTINEL = "private first recall sentinel 51b3"
_RECALL_TWO_SENTINEL = "private second recall sentinel 51b3"
_NO_PERSISTENCE_POLICY_ID = "agent.memory_policy.no_persistence.v1"
_BOUNDED_LIMITS_ID = "agent.memory_limits.bounded.v1"


@dataclass(frozen=True, slots=True)
class _Fixture:
    plan_fixture: plan_fixtures._Fixture
    mounted_runtime: MountedPluginRuntime

    @property
    def app_home(self) -> Path:
        return self.plan_fixture.app_home

    @property
    def source_root(self) -> Path:
        return self.plan_fixture.source_root


class MemoryOperationFanoutTests(unittest.TestCase):
    def test_zero_plans_do_not_revalidate_outer_invoke_or_record_facts(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            outer_calls = 0

            def outer_revalidation() -> None:
                nonlocal outer_calls
                outer_calls += 1

            with (
                patch.object(fanout, "_invoke_memory_recall_participant") as recall_lane,
                patch.object(fanout, "_invoke_memory_observe_participant") as observe_lane,
            ):
                recall = _invoke_recall(
                    fixture,
                    plan=_recall_plan(fixture),
                    revalidate_outer_flow=outer_revalidation,
                )
                observe = _invoke_observe(
                    fixture,
                    plan=_observe_plan(fixture),
                    revalidate_outer_flow=outer_revalidation,
                )

            self.assertIs(type(recall), _MemoryRecallFanoutResult)
            self.assertEqual(recall.fanout_state, "succeeded")
            self.assertEqual(recall.lanes, ())
            self.assertEqual(recall.items, ())
            self.assertIs(type(observe), _MemoryObserveFanoutResult)
            self.assertEqual(observe.fanout_state, "completed")
            self.assertEqual(observe.lanes, ())
            self.assertEqual(outer_calls, 0)
            recall_lane.assert_not_called()
            observe_lane.assert_not_called()
            self.assertEqual(_memory_facts(fixture), ())

    def test_recall_preserves_plan_and_item_order_with_host_attribution(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            plan = _recall_plan(
                fixture,
                _recall_selection(fixture, provider_number=1, ordinal=7),
                _recall_selection(fixture, provider_number=2, ordinal=2),
            )
            parent_operation_id = str(uuid4())
            calls: list[dict[str, object]] = []
            queued = [
                _recall_lane_result(
                    "succeeded",
                    texts=(_RECALL_ONE_SENTINEL, _RECALL_TWO_SENTINEL),
                ),
                _recall_lane_result("succeeded", texts=("third attributed item",)),
            ]

            def invoke_lane(**kwargs):
                calls.append(kwargs)
                return queued.pop(0)

            with patch.object(
                fanout,
                "_invoke_memory_recall_participant",
                side_effect=invoke_lane,
            ):
                result = _invoke_recall(
                    fixture,
                    plan=plan,
                    parent_operation_id=parent_operation_id,
                )

            self.assertEqual(result.fanout_state, "succeeded")
            self.assertEqual(tuple(lane.participant_ordinal for lane in result.lanes), (7, 2))
            self.assertEqual(tuple(lane.lane_state for lane in result.lanes), ("contributed",) * 2)
            self.assertEqual(tuple(lane.item_count for lane in result.lanes), (2, 1))
            self.assertEqual(
                tuple(
                    (item.participant_ordinal, item.item_ordinal, item.text)
                    for item in result.items
                ),
                (
                    (7, 0, _RECALL_ONE_SENTINEL),
                    (7, 1, _RECALL_TWO_SENTINEL),
                    (2, 0, "third attributed item"),
                ),
            )
            self.assertEqual(
                tuple(item.provider_id for item in result.items),
                (
                    plan.participants[0].provider.provider_id,
                    plan.participants[0].provider.provider_id,
                    plan.participants[1].provider.provider_id,
                ),
            )
            self.assertEqual(len(calls), 2)
            lane_ids = tuple(call["operation_id"] for call in calls)
            _assert_canonical_unique_ids(self, lane_ids)
            self.assertEqual(
                tuple(call["parent_operation_id"] for call in calls),
                (parent_operation_id, parent_operation_id),
            )
            self.assertEqual(
                tuple(call["participant"].participant for call in calls),
                plan.participants,
            )
            self.assertEqual(
                tuple(item.lane_operation_id for item in result.items),
                (lane_ids[0], lane_ids[0], lane_ids[1]),
            )

    def test_observe_lanes_reuse_one_sealed_envelope_but_have_unique_ids(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            plan = _observe_plan(
                fixture,
                _observe_selection(fixture, provider_number=1, ordinal=9),
                _observe_selection(fixture, provider_number=2, ordinal=3, required=False),
            )
            causal_exclusion_id = str(uuid4())
            envelope = _seal_memory_observe_envelope(
                text_inputs=(_PROMPT_SENTINEL,),
                causal_exclusion_id=causal_exclusion_id,
            )
            calls: list[dict[str, object]] = []
            queued = [
                _observe_lane_result("succeeded", disposition="retained"),
                _observe_lane_result("succeeded", disposition="declined"),
            ]

            def invoke_lane(**kwargs):
                calls.append(kwargs)
                return queued.pop(0)

            with patch.object(
                fanout,
                "_invoke_memory_observe_participant",
                side_effect=invoke_lane,
            ):
                result = _invoke_observe(
                    fixture,
                    plan=plan,
                    envelope=envelope,
                )

            self.assertEqual(result.fanout_state, "completed")
            self.assertEqual(tuple(lane.participant_ordinal for lane in result.lanes), (9, 3))
            self.assertEqual(tuple(lane.lane_state for lane in result.lanes), ("observed",) * 2)
            self.assertEqual(
                tuple(lane.disposition for lane in result.lanes), ("retained", "declined")
            )
            lane_ids = tuple(call["operation_id"] for call in calls)
            _assert_canonical_unique_ids(self, lane_ids)
            self.assertTrue(all(call["envelope"] is envelope for call in calls))
            self.assertEqual(envelope.causal_exclusion_id, causal_exclusion_id)
            self.assertEqual(envelope.request.text_inputs, (_PROMPT_SENTINEL,))
            for call in calls:
                self.assertTrue(
                    {"text_inputs", "observation_id", "parent_operation_id"}.isdisjoint(call)
                )
            self.assertEqual(tuple(lane.lane_operation_id for lane in result.lanes), lane_ids)

    def test_no_persistence_observe_skips_outer_plan_and_active_surfaces(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            selection = replace(
                _observe_selection(fixture, provider_number=1, ordinal=5),
                policy=MemoryPolicyProfile(_NO_PERSISTENCE_POLICY_ID),
                limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
            )
            plan = _observe_plan(fixture, selection)
            outer_calls = 0

            def outer_revalidation() -> None:
                nonlocal outer_calls
                outer_calls += 1

            with (
                patch.object(fanout, "revalidate_prepared_memory_observe_plan") as revalidate_plan,
                patch.object(observe_invocations, "_inspect_current_participant") as inspect_lane,
                patch.object(
                    observe_invocations,
                    "_prepare_memory_observe_database_facet",
                ) as prepare_database,
                patch.object(
                    observe_invocations,
                    "_open_memory_operation_database_facet",
                ) as open_database,
                patch.object(
                    observe_invocations,
                    "_invoke_presealed_model_inference",
                ) as invoke_inference,
                patch.object(
                    observe_invocations,
                    "_invoke_presealed_model_embedding",
                ) as invoke_embedding,
                patch.object(
                    observe_invocations,
                    "_record_memory_operation_intent",
                ) as record_intent,
            ):
                result = _invoke_observe(
                    fixture,
                    plan=plan,
                    revalidate_outer_flow=outer_revalidation,
                )

            self.assertEqual(result.fanout_state, "completed")
            self.assertEqual(len(result.lanes), 1)
            self.assertEqual(result.lanes[0].lane_state, "persistence_denied")
            self.assertEqual(result.lanes[0].invocation_state, "persistence_denied")
            self.assertIsNone(result.lanes[0].disposition)
            self.assertEqual(outer_calls, 0)
            revalidate_plan.assert_not_called()
            inspect_lane.assert_not_called()
            prepare_database.assert_not_called()
            open_database.assert_not_called()
            invoke_inference.assert_not_called()
            invoke_embedding.assert_not_called()
            record_intent.assert_not_called()
            self.assertEqual(plan_fixtures._total_calls(fixture.plan_fixture), 0)
            facts = _memory_facts(fixture)
            self.assertEqual(len(facts), 1)
            self.assertEqual(
                facts[0].event_type,
                MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
            )

    def test_required_valid_empty_recall_is_success(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            plan = _recall_plan(
                fixture,
                _recall_selection(fixture, provider_number=1, ordinal=4),
            )

            with patch.object(
                fanout,
                "_invoke_memory_recall_participant",
                return_value=_recall_lane_result("succeeded"),
            ) as invoke_lane:
                result = _invoke_recall(fixture, plan=plan)

            self.assertEqual(result.fanout_state, "succeeded")
            self.assertEqual(result.items, ())
            self.assertEqual(len(result.lanes), 1)
            self.assertEqual(result.lanes[0].lane_state, "valid_empty")
            self.assertEqual(result.lanes[0].item_count, 0)
            invoke_lane.assert_called_once()

    def test_required_failure_discards_prior_items_or_leaves_later_lane_unattempted(
        self,
    ) -> None:
        for failure_position in (0, 1):
            with (
                self.subTest(failure_position=failure_position),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture = _build_fixture(Path(tmpdir))
                plan = _recall_plan(
                    fixture,
                    _recall_selection(fixture, provider_number=1, ordinal=8),
                    _recall_selection(fixture, provider_number=2, ordinal=1),
                )
                queued = (
                    [_recall_lane_result("provider_failed")]
                    if failure_position == 0
                    else [
                        _recall_lane_result("succeeded", texts=(_RECALL_ONE_SENTINEL,)),
                        _recall_lane_result("provider_failed"),
                    ]
                )

                with patch.object(
                    fanout,
                    "_invoke_memory_recall_participant",
                    side_effect=queued,
                ) as invoke_lane:
                    result = _invoke_recall(fixture, plan=plan)

                self.assertEqual(result.fanout_state, "failed")
                self.assertEqual(result.items, ())
                self.assertEqual(invoke_lane.call_count, failure_position + 1)
                expected_states = (
                    ("failed", "unattempted")
                    if failure_position == 0
                    else ("contributed", "failed")
                )
                self.assertEqual(
                    tuple(lane.lane_state for lane in result.lanes),
                    expected_states,
                )

    def test_optional_failure_and_unknown_continue_to_required_recall(self) -> None:
        for optional_state in ("provider_failed", "outcome_unknown"):
            with (
                self.subTest(optional_state=optional_state),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture = _build_fixture(Path(tmpdir))
                plan = _recall_plan(
                    fixture,
                    _recall_selection(
                        fixture,
                        provider_number=1,
                        ordinal=6,
                        required=False,
                    ),
                    _recall_selection(fixture, provider_number=2, ordinal=5),
                )
                with patch.object(
                    fanout,
                    "_invoke_memory_recall_participant",
                    side_effect=(
                        _recall_lane_result(optional_state),
                        _recall_lane_result("succeeded", texts=(_RECALL_TWO_SENTINEL,)),
                    ),
                ) as invoke_lane:
                    result = _invoke_recall(fixture, plan=plan)

                self.assertEqual(result.fanout_state, "succeeded")
                self.assertEqual(invoke_lane.call_count, 2)
                self.assertEqual(
                    tuple(lane.lane_state for lane in result.lanes),
                    ("optional_failed", "contributed"),
                )
                self.assertEqual(tuple(item.text for item in result.items), (_RECALL_TWO_SENTINEL,))

    def test_final_optional_failure_cannot_release_prior_items_after_plan_drift(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            plan = _recall_plan(
                fixture,
                _recall_selection(fixture, provider_number=1, ordinal=1),
                _recall_selection(
                    fixture,
                    provider_number=2,
                    ordinal=2,
                    required=False,
                ),
            )
            drifted_runtime = _drifted_runtime_for_participant(
                fixture,
                plan.participants[1],
            )
            calls = 0

            def invoke_lane(**_kwargs):
                nonlocal calls
                calls += 1
                if calls == 1:
                    return _recall_lane_result(
                        "succeeded",
                        texts=(_RECALL_ONE_SENTINEL,),
                    )
                fixture.mounted_runtime._loading_result = drifted_runtime
                return _recall_lane_result("provider_failed")

            with patch.object(
                fanout,
                "_invoke_memory_recall_participant",
                side_effect=invoke_lane,
            ) as invoke:
                result = _invoke_recall(fixture, plan=plan)

            self.assertEqual(invoke.call_count, 2)
            self.assertEqual(result.fanout_state, "unavailable")
            self.assertEqual(result.items, ())
            self.assertEqual(
                tuple(lane.lane_state for lane in result.lanes),
                ("contributed", "optional_failed"),
            )

    def test_recall_lane_exception_is_unavailable_without_retry(self) -> None:
        for first_required, expected_state, expected_lane_states, expected_calls in (
            (True, "unavailable", ("failed", "unattempted"), 1),
            (False, "succeeded", ("optional_failed", "contributed"), 2),
        ):
            with (
                self.subTest(first_required=first_required),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture = _build_fixture(Path(tmpdir))
                plan = _recall_plan(
                    fixture,
                    _recall_selection(
                        fixture,
                        provider_number=1,
                        ordinal=3,
                        required=first_required,
                    ),
                    _recall_selection(fixture, provider_number=2, ordinal=7),
                )
                calls = 0

                def invoke_lane(**_kwargs):
                    nonlocal calls
                    calls += 1
                    if calls == 1:
                        raise RuntimeError("private recall lane failure")
                    return _recall_lane_result(
                        "succeeded",
                        texts=(_RECALL_TWO_SENTINEL,),
                    )

                with patch.object(
                    fanout,
                    "_invoke_memory_recall_participant",
                    side_effect=invoke_lane,
                ) as invoke:
                    result = _invoke_recall(fixture, plan=plan)

                self.assertEqual(result.fanout_state, expected_state)
                self.assertEqual(invoke.call_count, expected_calls)
                self.assertEqual(
                    tuple(lane.lane_state for lane in result.lanes),
                    expected_lane_states,
                )
                self.assertEqual(result.lanes[0].invocation_state, "unavailable")
                self.assertNotIn("private recall lane failure", repr(result))
                self.assertEqual(
                    tuple(item.text for item in result.items),
                    (_RECALL_TWO_SENTINEL,) if not first_required else (),
                )

    def test_observe_never_lets_one_lane_suppress_another(self) -> None:
        for first_state, first_lane_state, expected_fanout_state in (
            ("provider_failed", "failed", "completed"),
            ("persistence_denied", "persistence_denied", "completed"),
            ("outcome_unknown", "outcome_unknown", "outcome_unknown"),
        ):
            with (
                self.subTest(first_state=first_state),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture = _build_fixture(Path(tmpdir))
                plan = _observe_plan(
                    fixture,
                    _observe_selection(fixture, provider_number=1, ordinal=4),
                    _observe_selection(fixture, provider_number=2, ordinal=8),
                )
                with patch.object(
                    fanout,
                    "_invoke_memory_observe_participant",
                    side_effect=(
                        _observe_lane_result(first_state),
                        _observe_lane_result("succeeded", disposition="retained"),
                    ),
                ) as invoke_lane:
                    result = _invoke_observe(fixture, plan=plan)

                self.assertEqual(result.fanout_state, expected_fanout_state)
                self.assertEqual(invoke_lane.call_count, 2)
                self.assertEqual(
                    tuple(lane.lane_state for lane in result.lanes),
                    (first_lane_state, "observed"),
                )

    def test_observe_lane_exception_or_invalid_return_is_unknown_and_continues(self) -> None:
        for failure_kind in ("exception", "invalid_return"):
            with (
                self.subTest(failure_kind=failure_kind),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture = _build_fixture(Path(tmpdir))
                plan = _observe_plan(
                    fixture,
                    _observe_selection(fixture, provider_number=1, ordinal=3),
                    _observe_selection(fixture, provider_number=2, ordinal=7),
                )
                calls = 0

                def invoke_lane(*, _failure_kind=failure_kind, **_kwargs):
                    nonlocal calls
                    calls += 1
                    if calls == 1:
                        if _failure_kind == "exception":
                            raise RuntimeError("private observe lane failure")
                        return object()
                    return _observe_lane_result("succeeded", disposition="retained")

                with patch.object(
                    fanout,
                    "_invoke_memory_observe_participant",
                    side_effect=invoke_lane,
                ) as invoke:
                    result = _invoke_observe(fixture, plan=plan)

                self.assertEqual(result.fanout_state, "outcome_unknown")
                self.assertEqual(invoke.call_count, 2)
                self.assertEqual(
                    tuple(lane.lane_state for lane in result.lanes),
                    ("outcome_unknown", "observed"),
                )
                self.assertEqual(result.lanes[0].invocation_state, "outcome_unknown")
                self.assertEqual(result.lanes[1].disposition, "retained")
                self.assertNotIn("private observe lane failure", repr(result))

    def test_outer_denial_before_second_lane_stops_later_recall_without_retry(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            plan = _recall_plan(
                fixture,
                _recall_selection(fixture, provider_number=1, ordinal=1),
                _recall_selection(fixture, provider_number=2, ordinal=2),
            )
            checkpoints = 0

            def deny_second_lane() -> str | None:
                nonlocal checkpoints
                checkpoints += 1
                return "authority_denied" if checkpoints == 2 else None

            with patch.object(
                fanout,
                "_invoke_memory_recall_participant",
                return_value=_recall_lane_result(
                    "succeeded",
                    texts=(_RECALL_ONE_SENTINEL,),
                ),
            ) as invoke_lane:
                result = _invoke_recall(
                    fixture,
                    plan=plan,
                    revalidate_outer_flow=deny_second_lane,
                )

            self.assertEqual(checkpoints, 2)
            self.assertEqual(invoke_lane.call_count, 1)
            self.assertEqual(result.fanout_state, "authority_denied")
            self.assertEqual(result.items, ())
            self.assertEqual(
                tuple(lane.lane_state for lane in result.lanes),
                ("contributed", "unattempted"),
            )

    def test_coherent_plan_drift_before_second_lane_stops_later_observe(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            plan = _observe_plan(
                fixture,
                _observe_selection(fixture, provider_number=1, ordinal=1),
                _observe_selection(fixture, provider_number=2, ordinal=2),
            )
            checkpoints = 0
            drifted_runtime = _drifted_runtime_for_participant(
                fixture,
                plan.participants[1],
            )

            def drift_second_lane() -> None:
                nonlocal checkpoints
                checkpoints += 1
                if checkpoints == 2:
                    fixture.mounted_runtime._loading_result = drifted_runtime

            with patch.object(
                fanout,
                "_invoke_memory_observe_participant",
                return_value=_observe_lane_result("succeeded", disposition="declined"),
            ) as invoke_lane:
                result = _invoke_observe(
                    fixture,
                    plan=plan,
                    revalidate_outer_flow=drift_second_lane,
                )

            self.assertEqual(checkpoints, 2)
            self.assertEqual(invoke_lane.call_count, 1)
            self.assertEqual(result.fanout_state, "unavailable")
            self.assertEqual(
                tuple(lane.lane_state for lane in result.lanes),
                ("observed", "unattempted"),
            )

    def test_base_exception_propagates_without_retrying_or_attempting_later_lane(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            plan = _recall_plan(
                fixture,
                _recall_selection(fixture, provider_number=1, ordinal=1),
                _recall_selection(fixture, provider_number=2, ordinal=2),
            )
            fatal = _FatalProbe("fanout fatal sentinel")

            with (
                patch.object(
                    fanout,
                    "_invoke_memory_recall_participant",
                    side_effect=fatal,
                ) as invoke_lane,
                self.assertRaises(_FatalProbe) as raised,
            ):
                _invoke_recall(fixture, plan=plan)

            self.assertIs(raised.exception, fatal)
            self.assertEqual(invoke_lane.call_count, 1)

    def test_recall_content_is_accessible_only_through_items_not_repr_or_core_facts(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            plan = _recall_plan(
                fixture,
                _recall_selection(fixture, provider_number=1, ordinal=1),
            )
            with patch.object(
                fanout,
                "_invoke_memory_recall_participant",
                return_value=_recall_lane_result(
                    "succeeded",
                    texts=(_RECALL_ONE_SENTINEL,),
                ),
            ):
                result = _invoke_recall(fixture, plan=plan)

            self.assertEqual(tuple(item.text for item in result.items), (_RECALL_ONE_SENTINEL,))
            self.assertNotIn(_PROMPT_SENTINEL, repr(result))
            self.assertNotIn(_RECALL_ONE_SENTINEL, repr(result))
            self.assertEqual(_memory_facts(fixture), ())
            database_bytes = database_path(fixture.app_home).read_bytes()
            self.assertNotIn(_PROMPT_SENTINEL.encode(), database_bytes)
            self.assertNotIn(_RECALL_ONE_SENTINEL.encode(), database_bytes)


class _FatalProbe(BaseException):
    pass


def _build_fixture(root: Path) -> _Fixture:
    plan_fixture = plan_fixtures._build_fixture(root)
    return _Fixture(
        plan_fixture=plan_fixture,
        mounted_runtime=mount_plugin_runtime(
            home=plan_fixture.app_home,
            loading_result=plan_fixture.runtime,
            source_roots=(plan_fixture.source_root,),
        ),
    )


def _observe_selection(
    fixture: _Fixture,
    *,
    provider_number: int,
    ordinal: int,
    required: bool = True,
) -> MemoryObserveParticipantSelection:
    return plan_fixtures._observe_selection(
        fixture.plan_fixture,
        provider_number=provider_number,
        ordinal=ordinal,
        required=required,
    )


def _recall_selection(
    fixture: _Fixture,
    *,
    provider_number: int,
    ordinal: int,
    required: bool = True,
) -> MemoryRecallParticipantSelection:
    return plan_fixtures._recall_selection(
        fixture.plan_fixture,
        provider_number=provider_number,
        ordinal=ordinal,
        required=required,
    )


def _observe_plan(
    fixture: _Fixture,
    *selections: MemoryObserveParticipantSelection,
) -> PreparedMemoryObservePlan:
    return plan_fixtures._prepare_observe_plan(fixture.plan_fixture, tuple(selections))


def _recall_plan(
    fixture: _Fixture,
    *selections: MemoryRecallParticipantSelection,
) -> PreparedMemoryRecallPlan:
    return plan_fixtures._prepare_recall_plan(fixture.plan_fixture, tuple(selections))


def _invoke_recall(
    fixture: _Fixture,
    *,
    plan: PreparedMemoryRecallPlan,
    parent_operation_id: str | None = None,
    revalidate_outer_flow=lambda: None,
):
    admitted = _AdmittedMemoryRecallPlan(
        plan=plan,
        lanes=tuple(
            _CertifiedUnpinnedMemoryRecallParticipant(
                participant=participant,
                operation_nonce=str(uuid4()),
            )
            for participant in plan.participants
        ),
        _claim=_VolatileMemoryPlanAdmissionClaim(),
    )
    return _invoke_memory_recall_plan(
        app_home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        plan=admitted,
        text_inputs=(_PROMPT_SENTINEL,),
        parent_operation_id=(str(uuid4()) if parent_operation_id is None else parent_operation_id),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        vault=None,
        revalidate_outer_flow=revalidate_outer_flow,
    )


def _invoke_observe(
    fixture: _Fixture,
    *,
    plan: PreparedMemoryObservePlan,
    envelope: _SealedMemoryObserveEnvelope | None = None,
    revalidate_outer_flow=lambda: None,
):
    if envelope is None:
        envelope = _seal_memory_observe_envelope(
            text_inputs=(_PROMPT_SENTINEL,),
            causal_exclusion_id=str(uuid4()),
        )
    admitted = _AdmittedMemoryObservePlan(
        plan=plan,
        lanes=tuple(
            _CertifiedUnpinnedMemoryObserveParticipant(
                participant=participant,
                operation_nonce=str(uuid4()),
            )
            for participant in plan.participants
        ),
        _claim=_VolatileMemoryPlanAdmissionClaim(),
    )
    return _invoke_memory_observe_plan(
        app_home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        plan=admitted,
        envelope=envelope,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        vault=None,
        revalidate_outer_flow=revalidate_outer_flow,
    )


def _recall_lane_result(
    state: str,
    *,
    texts: tuple[str, ...] = (),
) -> _MemoryRecallParticipantInvocationResult:
    response = (
        MemoryRecallResponse.from_payload(
            {
                "schema_version": 1,
                "items": [{"text": text} for text in texts],
            }
        )
        if state == "succeeded"
        else None
    )
    return recall_invocations._result(state, response=response)


def _observe_lane_result(
    state: str,
    *,
    disposition: str | None = None,
) -> _MemoryObserveParticipantInvocationResult:
    response = (
        MemoryObserveResponse.from_payload({"schema_version": 1, "disposition": disposition})
        if state == "succeeded"
        else None
    )
    return observe_invocations._result(state, response=response)


def _assert_canonical_unique_ids(
    test: unittest.TestCase,
    values: tuple[object, ...],
) -> None:
    test.assertEqual(len(values), len(set(values)))
    for value in values:
        test.assertIs(type(value), str)
        assert isinstance(value, str)
        test.assertEqual(str(UUID(value)), value)


def _memory_facts(fixture: _Fixture):
    return read_events_by_type(
        database_path(fixture.app_home),
        event_types=(
            MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
            MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
        ),
    )


def _drifted_runtime_for_participant(fixture: _Fixture, participant):
    runtime = fixture.mounted_runtime.loading_result
    original_sidecar = participant.provider_contract
    drifted_sidecar = replace(
        original_sidecar,
        contract_digest="sha256:" + ("6" * 64),
    )
    return replace(
        runtime,
        provider_contract_sidecars=tuple(
            drifted_sidecar if sidecar == original_sidecar else sidecar
            for sidecar in runtime.provider_contract_sidecars
        ),
        plugin_results=tuple(
            replace(
                result,
                provider_contract_sidecars=tuple(
                    drifted_sidecar if sidecar == original_sidecar else sidecar
                    for sidecar in result.provider_contract_sidecars
                ),
            )
            if result.plugin_id == original_sidecar.provider_plugin_id
            else result
            for result in runtime.plugin_results
        ),
    )


class MemoryOperationFanoutArchitectureTests(unittest.TestCase):
    def test_private_entrypoints_keep_exact_keyword_only_signatures(self) -> None:
        expected_prefix = (
            "app_home",
            "plugin_source_roots",
            "mounted_runtime",
            "plan",
        )
        expected_common_tail = (
            "parent_operation_id",
            "command_origin",
            "vault",
            "revalidate_outer_flow",
        )
        for entrypoint, expected_names in (
            (
                _invoke_memory_recall_plan,
                (*expected_prefix, "text_inputs", *expected_common_tail),
            ),
            (
                _invoke_memory_observe_plan,
                (
                    *expected_prefix,
                    "envelope",
                    "command_origin",
                    "vault",
                    "revalidate_outer_flow",
                ),
            ),
        ):
            with self.subTest(entrypoint=entrypoint.__name__):
                parameters = tuple(inspect.signature(entrypoint).parameters.values())
                self.assertEqual(tuple(item.name for item in parameters), expected_names)
                self.assertTrue(
                    all(item.kind is inspect.Parameter.KEYWORD_ONLY for item in parameters)
                )

    def test_fanout_module_is_private_and_not_reexported(self) -> None:
        self.assertEqual(fanout.__all__, ())
        fanout_path = Path(fanout.__file__)
        source = fanout_path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        package_source = fanout_path.with_name("__init__.py").read_text(encoding="utf-8")
        self.assertNotIn("fanout", package_source)
        self.assertNotIn("_invoke_memory_recall_plan", package_source)
        self.assertNotIn("_invoke_memory_observe_plan", package_source)
        self.assertEqual(
            tuple(
                node.name
                for node in tree.body
                if isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
                and not node.name.startswith("_")
            ),
            (),
        )

    def test_fanout_uses_only_private_typed_lanes_without_generic_or_direct_handlers(
        self,
    ) -> None:
        source = Path(fanout.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        forbidden_import_prefixes = (
            "branespace.app.cli",
            "branespace.app.server",
            "branespace.app.services.capability_invocations",
            "branespace.app.services.capability_routes",
            "branespace.data_layer",
            "branespace.kernel.services",
            "branespace.surfaces",
            "fastapi",
            "starlette",
        )
        imported_modules = tuple(
            node.module
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module is not None
        )
        self.assertFalse(
            tuple(
                module
                for module in imported_modules
                if module.startswith(forbidden_import_prefixes)
            )
        )
        called_names = tuple(
            node.func.id
            if isinstance(node.func, ast.Name)
            else node.func.attr
            if isinstance(node.func, ast.Attribute)
            else ""
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
        )
        self.assertIn("_invoke_memory_recall_participant", called_names)
        self.assertIn("_invoke_memory_observe_participant", called_names)
        forbidden_calls = {
            "invoke_capability_provider",
            "invoke_capability_provider_with_trace",
            "invoke_prepared_capability_provider",
            "invoke_provider_handler",
        }
        self.assertTrue(forbidden_calls.isdisjoint(called_names))
        self.assertNotIn("ProviderInvocationContext", source)
        self.assertFalse(
            tuple(
                node
                for node in ast.walk(tree)
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "handler"
            )
        )


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.memory.operation_coordination.active_generation.custody_types import (
    _VolatileMemoryProfilePlanCoordinationCapsule,
)
from branespace.app.services.memory.operation_coordination.active_generation.profile_validation import (
    _MemoryProfileValidationMixin,
)
from branespace.app.services.memory.operation_coordination.profiles.failures import (
    _MemoryProfileCoordinationUnavailable,
)
from branespace.app.services.memory.operation_invocations.fanout_execution import (
    _invoke_memory_recall_profile_plan,
)
from branespace.app.services.memory.operation_invocations.fanout_validation import (
    _validate_profile_structural_inputs,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.memory.profiles import profile_scoped_callers as profile_fixtures
from tests.support.memory.profiles.profile_coordination import _prepare_joined
from tests.support.memory.profiles.profile_fanout import (
    _build_profile_fixture,
    _grant_plan_authorities,
)


@contextmanager
def _count_runtime_sweeps():
    counts = {"all_lane_sweeps": 0, "lane_refreshes": 0}
    full = _MemoryProfileValidationMixin._validate_runtime_currentness
    lane = _MemoryProfileValidationMixin._validate_profile_lane_runtime_currentness_after_static

    def count_full(self, **kwargs):
        counts["all_lane_sweeps"] += 1
        return full(self, **kwargs)

    def count_lane(self, **kwargs):
        counts["lane_refreshes"] += 1
        return lane(self, **kwargs)

    with (
        patch.object(_MemoryProfileValidationMixin, "_validate_runtime_currentness", count_full),
        patch.object(
            _MemoryProfileValidationMixin,
            "_validate_profile_lane_runtime_currentness_after_static",
            count_lane,
        ),
    ):
        yield counts


def _collect(joined, owner):
    return _validate_profile_structural_inputs(
        app_home=joined.fixture.memory.app_home,
        plugin_source_roots=(joined.fixture.memory.source_root,),
        mounted_runtime=joined.fixture.mounted_runtime,
        prepared_owner=owner,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        revalidate_outer_flow=lambda: None,
    )


def _measure_collector_counts(root):
    rows = {}
    for lane_count in (0, 1, 2):
        joined = _build_profile_fixture(
            root / str(lane_count), recall_count=lane_count, observe_count=lane_count
        )
        recall = observe = None
        try:
            recall, observe = _prepare_joined(joined)
            for role, owner in (("recall", recall), ("observe", observe)):
                owner._claim_for_fanout()
                with _count_runtime_sweeps() as counts:
                    _, _, plan, custodies, identities = _collect(joined, owner)
                assert len(plan.participants) == len(custodies) == len(identities) == lane_count
                assert all(
                    participant is identity[0]
                    for participant, identity in zip(plan.participants, identities, strict=True)
                )
                rows[f"{role}_{lane_count}"] = dict(counts)
            assert profile_fixtures._total_memory_provider_calls(joined.fixture) == 0
        finally:
            if recall is not None:
                recall._revoke()
            if observe is not None:
                observe._revoke()
            asyncio.run(joined.fixture.mounted_runtime.stop())
    return rows


class MemoryFanoutSnapshotTests(unittest.TestCase):
    def test_collector_never_acquires_runtime_facts_for_zero_one_and_two_lanes(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            self.assertEqual(
                _measure_collector_counts(Path(tmpdir)),
                {
                    f"{role}_{count}": {"all_lane_sweeps": 0, "lane_refreshes": 0}
                    for count in (0, 1, 2)
                    for role in ("recall", "observe")
                },
            )

    def test_local_custody_mutations_and_actual_participant_admission(self):
        for mutation in (
            "no_change",
            "source",
            "handler",
            "lane_tuple",
            "revocation",
            "host_after_refresh",
        ):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as tmpdir:
                joined = _build_profile_fixture(Path(tmpdir), recall_count=1, observe_count=1)
                recall = observe = None
                restore = ExitStack()
                try:
                    recall, observe = _prepare_joined(joined)
                    _grant_plan_authorities(joined)
                    actual_entry = mutation in {"no_change", "source", "handler"}
                    if not actual_entry:
                        recall._claim_for_fanout()
                    original = _VolatileMemoryProfilePlanCoordinationCapsule._profile_fanout_inputs_structure
                    triggered = False
                    collections = 0

                    def collect_then_mutate(
                        capsule,
                        *,
                        _original=original,
                        _mutation=mutation,
                        _joined=joined,
                        _recall=recall,
                        _restore=restore,
                        **kwargs,
                    ):
                        nonlocal triggered, collections
                        result = _original(capsule, **kwargs)
                        collections += 1
                        if _mutation == "host_after_refresh" and collections != 2:
                            return result
                        if triggered:
                            return result
                        triggered = True
                        if _mutation == "source":
                            path = (
                                _joined.fixture.memory.source_root
                                / "memory_plan_provider_1"
                                / "plugin.json"
                            )
                            before = path.read_bytes()
                            value = json.loads(before)
                            value["version"] = "9.9.9"
                            path.write_text(json.dumps(value))
                            _restore.callback(path.write_bytes, before)
                        elif _mutation == "handler":
                            provider_id = kwargs["final_plan"].participants[0].provider.provider_id
                            reference = next(
                                item
                                for item in _joined.fixture.runtime.provider_handlers
                                if item.provider_id == provider_id
                            )
                            before = object.__getattribute__(reference, "handler")
                            object.__setattr__(reference, "handler", lambda *args: None)
                            _restore.callback(object.__setattr__, reference, "handler", before)
                        elif _mutation == "lane_tuple":
                            field = "_VolatileMemoryProfilePlanCoordinationCapsule__lane_execution_custodies"
                            before = object.__getattribute__(capsule, field)
                            object.__setattr__(capsule, field, tuple(list(before)))
                            _restore.callback(object.__setattr__, capsule, field, before)
                        elif _mutation == "host_after_refresh":
                            field = "_PreparedMemoryProfileCoordination__app_home"
                            before = object.__getattribute__(_recall, field)
                            object.__setattr__(_recall, field, before / "foreign")
                            _restore.callback(object.__setattr__, _recall, field, before)
                        elif _mutation == "revocation":
                            _recall._revoke()
                        return result

                    with patch.object(
                        _VolatileMemoryProfilePlanCoordinationCapsule,
                        "_profile_fanout_inputs_structure",
                        collect_then_mutate,
                    ):
                        if actual_entry:
                            result = _invoke_memory_recall_profile_plan(
                                app_home=joined.fixture.memory.app_home,
                                plugin_source_roots=(joined.fixture.memory.source_root,),
                                mounted_runtime=joined.fixture.mounted_runtime,
                                prepared_owner=recall,
                                text_inputs=("fixture recall",),
                                parent_operation_id=str(uuid4()),
                                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                                vault=None,
                                revalidate_outer_flow=lambda: None,
                            )
                            self.assertEqual(len(result.lanes), 1)
                            # ADR-016/118 retains the loaded release after an
                            # unactivated source edit. Live handler substitution
                            # is rejected before disclosure to that participant.
                            self.assertEqual(
                                result.lanes[0].invocation_state,
                                "succeeded"
                                if mutation in {"no_change", "source"}
                                else "unavailable",
                            )
                        else:
                            with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                                _collect(joined, recall)
                    self.assertTrue(triggered)
                    restore.close()
                    with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                        _collect(joined, recall)
                    self.assertEqual(
                        profile_fixtures._total_memory_provider_calls(joined.fixture),
                        1 if mutation in {"no_change", "source"} else 0,
                    )
                finally:
                    restore.close()
                    if recall is not None:
                        recall._revoke()
                    if observe is not None:
                        observe._revoke()
                    asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_collection_rejects_mixed_lanes_and_boolean_ordinal(self):
        for mutation in ("mixed_lane", "boolean_ordinal"):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as tmpdir:
                joined = _build_profile_fixture(Path(tmpdir), recall_count=1, observe_count=1)
                recall = observe = None
                restore = ExitStack()
                try:
                    recall, observe = _prepare_joined(joined)
                    recall._claim_for_fanout()
                    observe._claim_for_fanout()
                    _, lanes, _ = recall._fanout_inputs()
                    if mutation == "boolean_ordinal":
                        field = "_MemoryProfileLaneExecutionCustody__ordinal"
                        before = object.__getattribute__(lanes[0], field)
                        object.__setattr__(lanes[0], field, False)
                        restore.callback(object.__setattr__, lanes[0], field, before)
                    else:
                        _, other_lanes, _ = observe._fanout_inputs()
                        capsule = object.__getattribute__(
                            recall, "_PreparedMemoryProfileCoordination__capsule"
                        )
                        field = "_VolatileMemoryProfilePlanCoordinationCapsule__lane_execution_custodies"
                        object.__setattr__(capsule, field, other_lanes)
                        restore.callback(object.__setattr__, capsule, field, lanes)
                    with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                        _collect(joined, recall)
                    self.assertEqual(
                        profile_fixtures._total_memory_provider_calls(joined.fixture), 0
                    )
                finally:
                    restore.close()
                    if recall is not None:
                        recall._revoke()
                    if observe is not None:
                        observe._revoke()
                    asyncio.run(joined.fixture.mounted_runtime.stop())

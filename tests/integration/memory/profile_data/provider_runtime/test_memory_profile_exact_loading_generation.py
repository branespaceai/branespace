from __future__ import annotations

import asyncio
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
)
from branespace.app.services.memory.operation_authority.caller_evidence import (
    _MemoryProfileScopedCallerUnavailable,
)
from branespace.app.services.memory.operation_authority.caller_operations import (
    _begin_memory_observe_profile_caller_construction,
    _begin_memory_recall_profile_caller_construction,
)
from branespace.app.services.memory.operation_authority.caller_owners import (
    _MemoryObserveProfilePlanAdmissionLease,
    _MemoryRecallProfilePlanAdmissionLease,
)
from branespace.app.services.memory.operation_contracts import active_generation_pin_values
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryObservePrebindingPlan,
    _MemoryObservePrebindingSelection,
    _MemoryRecallPrebindingPlan,
    _MemoryRecallPrebindingSelection,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryLimitsProfile,
    MemoryPolicyProfile,
)
from branespace.app.services.memory.operation_coordination.active_generation import (
    participant_materialization,
    profile_participant_admission,
)
from branespace.app.services.memory.operation_coordination.active_generation.plan_admission import (
    _admit_memory_observe_profile_plan,
    _admit_memory_recall_profile_plan,
)
from tests.support.memory.profiles import profile_scoped_callers as profile_fixtures

_PERSISTENCE_ADMITTED_POLICY_ID = "agent.memory_policy.persistence_admitted.v1"
_BOUNDED_LIMITS_ID = "agent.memory_limits.bounded.v1"


class MemoryProfileExactLoadingGenerationTests(unittest.TestCase):
    def test_transient_equal_loading_result_replacement_fails_before_recall_lane_work(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = profile_fixtures._build_fixture(Path(tmpdir))
            try:
                source = fixture.recall_prebinding[0]
                selection = replace(
                    source,
                    policy=MemoryPolicyProfile(_PERSISTENCE_ADMITTED_POLICY_ID),
                    limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
                )
                selections = (selection,)
                claim = _begin_memory_recall_profile_caller_construction(
                    outer_prebinding=fixture.outer_prebinding,
                    selections=selections,
                )
                lease = claim._begin_plan_admission(selections=selections)
                plan = _MemoryRecallPrebindingPlan(
                    caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
                    selections=selections,
                )

                self._assert_transient_replacement_rejected(
                    fixture=fixture,
                    lease=lease,
                    selections=selections,
                    admit=lambda: _admit_memory_recall_profile_plan(
                        home=fixture.memory.app_home,
                        plugin_source_roots=(fixture.memory.source_root,),
                        mounted_runtime=fixture.mounted_runtime,
                        prebinding_plan=plan,
                        admission_lease=lease,
                    ),
                )
            finally:
                asyncio.run(fixture.mounted_runtime.stop())

    def test_transient_equal_loading_result_replacement_fails_before_observe_lane_work(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = profile_fixtures._build_fixture(Path(tmpdir))
            try:
                source = fixture.observe_prebinding[0]
                selection = replace(
                    source,
                    policy=MemoryPolicyProfile(_PERSISTENCE_ADMITTED_POLICY_ID),
                    limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
                )
                selections = (selection,)
                claim = _begin_memory_observe_profile_caller_construction(
                    outer_prebinding=fixture.outer_prebinding,
                    selections=selections,
                )
                lease = claim._begin_plan_admission(selections=selections)
                plan = _MemoryObservePrebindingPlan(
                    caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
                    selections=selections,
                )

                self._assert_transient_replacement_rejected(
                    fixture=fixture,
                    lease=lease,
                    selections=selections,
                    admit=lambda: _admit_memory_observe_profile_plan(
                        home=fixture.memory.app_home,
                        plugin_source_roots=(fixture.memory.source_root,),
                        mounted_runtime=fixture.mounted_runtime,
                        prebinding_plan=plan,
                        admission_lease=lease,
                    ),
                )
            finally:
                asyncio.run(fixture.mounted_runtime.stop())

    def _assert_transient_replacement_rejected(
        self,
        *,
        fixture: profile_fixtures._Fixture,
        lease: _MemoryRecallProfilePlanAdmissionLease | _MemoryObserveProfilePlanAdmissionLease,
        selections: tuple[_MemoryRecallPrebindingSelection, ...]
        | tuple[_MemoryObservePrebindingSelection, ...],
        admit: object,
    ) -> None:
        self.assertTrue(callable(admit))
        exact_runtime = fixture.runtime
        replacement_runtime = replace(exact_runtime)
        self.assertIs(type(replacement_runtime), PluginRuntimeLoadingResult)
        self.assertIsNot(replacement_runtime, exact_runtime)
        self.assertEqual(replacement_runtime, exact_runtime)
        armed = False
        replacement_reads = 0
        original_runtime_getter = MountedPluginRuntime.loading_result.fget
        if original_runtime_getter is None:
            self.fail("Mounted runtime loading-result getter is unavailable")
        lease_type = type(lease)
        original_selection_revalidation = lease_type._revalidate_exact_selections

        def arm_after_selection_revalidation(
            owner: _MemoryRecallProfilePlanAdmissionLease | _MemoryObserveProfilePlanAdmissionLease,
            *,
            selections: tuple[_MemoryRecallPrebindingSelection, ...]
            | tuple[_MemoryObservePrebindingSelection, ...],
            runtime_observation: object = None,
        ) -> None:
            nonlocal armed
            original_selection_revalidation(
                owner,
                selections=selections,
                runtime_observation=runtime_observation,
            )
            armed = True

        def transient_runtime_getter(owner: MountedPluginRuntime) -> PluginRuntimeLoadingResult:
            nonlocal armed, replacement_reads
            if owner is fixture.mounted_runtime and armed:
                armed = False
                replacement_reads += 1
                return replacement_runtime
            return original_runtime_getter(owner)

        admitted = None
        with (
            patch.object(
                lease_type,
                "_revalidate_exact_selections",
                new=arm_after_selection_revalidation,
            ),
            patch.object(
                MountedPluginRuntime,
                "loading_result",
                new=property(transient_runtime_getter),
            ),
            patch.object(
                profile_participant_admission,
                "_profile_memory_route_source_evidence",
                wraps=profile_participant_admission._profile_memory_route_source_evidence,
            ) as route_source,
            patch.object(
                participant_materialization,
                "_prepare_memory_profile_active_generation_pin_database",
                wraps=(
                    participant_materialization._prepare_memory_profile_active_generation_pin_database
                ),
            ) as database_prepare,
        ):
            try:
                with self.assertRaises(
                    active_generation_pin_values._MemoryActiveGenerationPinUnavailable
                ):
                    admitted = admit()  # type: ignore[operator]
            finally:
                if admitted is not None:
                    admitted._revoke()

        self.assertEqual(replacement_reads, 1)
        self.assertFalse(armed)
        route_source.assert_not_called()
        database_prepare.assert_not_called()
        self.assertIs(fixture.mounted_runtime._loading_result, exact_runtime)
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            lease._revalidate_bound_caller_activation(caller_activation=fixture.agent_activation)


if __name__ == "__main__":
    unittest.main()

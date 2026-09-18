from __future__ import annotations

import asyncio
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import branespace.app.services.memory.operation_coordination.active_generation.binding_resolution as binding
import branespace.app.services.memory.operation_coordination.active_generation.plan_admission as admission
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryActiveGenerationPinUnavailable,
    _MemoryObservePrebindingPlan,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryLimitsProfile,
    MemoryPolicyProfile,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
)
from tests.support.memory.profiles import profile_plan_admission as plan_fixtures
from tests.support.memory.providers import plugin as pin_fixtures


class MemoryProfileExactRouteTopologyTests(unittest.TestCase):
    def test_no_persistence_observe_rejects_equal_copy_load_result_sidecar_without_resolver_inspection(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = plan_fixtures._build_profile_pin_fixture(Path(tmpdir))
            admitted = None
            try:
                runtime = fixture.runtime
                sidecar = next(
                    item
                    for item in runtime.provider_contract_sidecars
                    if item.provider_id == pin_fixtures.OBSERVE_PROVIDER_ID
                    and item.capability_name == MEMORY_OBSERVE_CAPABILITY_NAME
                )
                load_result = next(
                    item
                    for item in runtime.plugin_results
                    if item.plugin_id == sidecar.provider_plugin_id
                )
                equal_copy = replace(sidecar)
                self.assertEqual(equal_copy, sidecar)
                self.assertIsNot(equal_copy, sidecar)
                altered_load_result = replace(
                    load_result,
                    provider_contract_sidecars=tuple(
                        equal_copy if item is sidecar else item
                        for item in load_result.provider_contract_sidecars
                    ),
                )
                object.__setattr__(
                    runtime,
                    "plugin_results",
                    tuple(
                        altered_load_result if item is load_result else item
                        for item in runtime.plugin_results
                    ),
                )

                selection = replace(
                    pin_fixtures._observe_selection(pin_fixtures.EMPTY_SCOPE_ID),
                    participant_ordinal=0,
                    policy=MemoryPolicyProfile(
                        plan_fixtures._NO_PERSISTENCE_POLICY_ID,
                    ),
                    limits=MemoryLimitsProfile(plan_fixtures._BOUNDED_LIMITS_ID),
                )
                selections = (selection,)
                lease = plan_fixtures._begin_pin_observe(fixture, selections)
                forbidden = AssertionError("no-persistence Observe inspected a resolver")

                with patch.object(
                    binding,
                    "_exact_memory_profile_pin_resolver_or_none",
                    side_effect=forbidden,
                ) as resolver_inspection:
                    with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                        admitted = admission._admit_memory_observe_profile_plan(
                            home=fixture.pin.app_home,
                            plugin_source_roots=(fixture.pin.source_root,),
                            mounted_runtime=fixture.mounted_runtime,
                            prebinding_plan=_MemoryObservePrebindingPlan(
                                caller_plugin_id=plan_fixtures.profile_fixtures._AGENT_PLUGIN_ID,
                                selections=selections,
                            ),
                            admission_lease=lease,
                        )
                    resolver_inspection.assert_not_called()
            finally:
                if admitted is not None:
                    admitted._revoke()
                asyncio.run(fixture.mounted_runtime.stop())


if __name__ == "__main__":
    unittest.main()

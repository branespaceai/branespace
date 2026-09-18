from __future__ import annotations

import ast
import asyncio
import builtins
import inspect
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import branespace.app.services.memory.operation_invocations.coordinator as coordinator
from branespace.app.services.memory.operation_authority.authority_checks import (
    _MemoryOperationAuthorityInspectionState,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryActiveGenerationPinUnavailable,
    _MemoryRecallPrebindingPlan,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryLimitsProfile,
    MemoryPolicyProfile,
)
from branespace.app.services.memory.operation_contracts.observations import (
    _seal_memory_observe_envelope,
)
from branespace.app.services.memory.operation_invocations.coordinator import (
    _coordinate_memory_observe_plan,
    _coordinate_memory_recall_plan,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.memory.operations import operation_fanout as admission_fixtures
from tests.support.memory.operations import operation_fanout as fanout_fixtures
from tests.support.memory.providers import active_generation as semantic_fixtures
from tests.support.memory.providers import plugin as pin_fixtures

_PRIVATE_PROMPT = "private coordinator prompt sentinel 731d"
_PERSISTENCE_ADMITTED_POLICY_ID = "agent.memory_policy.persistence_admitted.v1"
_BOUNDED_LIMITS_ID = "agent.memory_limits.bounded.v1"


class _FatalProbe(BaseException):
    pass


class MemoryOperationCoordinatorTests(unittest.TestCase):
    def test_recall_orders_admission_preflight_and_fanout_then_revokes_plan(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = fanout_fixtures._build_fixture(Path(tmpdir))
            prebinding = admission_fixtures._recall_prebinding_plan(
                fixture,
                provider_numbers=(1,),
            )
            events: list[str] = []
            captured = []
            expected_result = object()
            original_admit = coordinator._admit_memory_recall_plan

            def admit(**kwargs):
                events.append("admit")
                admitted = original_admit(**kwargs)
                captured.append(admitted)
                return admitted

            def inspect_authority(**kwargs):
                events.append("inspect")
                self.assertIs(kwargs["plan"], captured[0].plan)
                return _MemoryOperationAuthorityInspectionState.READY

            def invoke(**kwargs):
                events.append("invoke")
                self.assertIs(kwargs["plan"], captured[0])
                return expected_result

            try:
                with (
                    patch.object(coordinator, "_admit_memory_recall_plan", side_effect=admit),
                    patch.object(
                        coordinator,
                        "_inspect_memory_recall_plan_authority",
                        side_effect=inspect_authority,
                    ),
                    patch.object(
                        coordinator,
                        "_invoke_memory_recall_plan",
                        side_effect=invoke,
                    ),
                ):
                    result = _coordinate_recall(fixture, prebinding)
            finally:
                asyncio.run(fixture.mounted_runtime.stop())

            self.assertIs(result, expected_result)
            self.assertEqual(events, ["admit", "inspect", "invoke"])
            self.assertEqual(len(captured), 1)
            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                captured[0]._claim_for_fanout()

    def test_failed_recall_preflight_returns_all_final_lanes_unattempted(self) -> None:
        for authority_state, expected_state in (
            (_MemoryOperationAuthorityInspectionState.DENIED, "authority_denied"),
            (_MemoryOperationAuthorityInspectionState.UNAVAILABLE, "unavailable"),
        ):
            with (
                self.subTest(authority_state=authority_state),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture = fanout_fixtures._build_fixture(Path(tmpdir))
                prebinding = admission_fixtures._recall_prebinding_plan(
                    fixture,
                    provider_numbers=(1, 2),
                )
                try:
                    with (
                        patch.object(
                            coordinator,
                            "_inspect_memory_recall_plan_authority",
                            return_value=authority_state,
                        ),
                        patch.object(
                            coordinator,
                            "_invoke_memory_recall_plan",
                            side_effect=AssertionError(
                                "failed whole-plan preflight must not enter fanout"
                            ),
                        ) as invoke,
                    ):
                        result = _coordinate_recall(fixture, prebinding)
                finally:
                    asyncio.run(fixture.mounted_runtime.stop())

                self.assertEqual(result.fanout_state, expected_state)
                self.assertEqual(result.items, ())
                self.assertEqual(
                    tuple(lane.lane_state for lane in result.lanes),
                    ("unattempted", "unattempted"),
                )
                self.assertNotIn(_PRIVATE_PROMPT, repr(result))
                self.assertFalse(any(path.exists() for path in fixture.plan_fixture.call_logs))
                invoke.assert_not_called()

    def test_admission_failure_does_not_inspect_authority_or_enter_fanout(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = fanout_fixtures._build_fixture(Path(tmpdir))
            try:
                prebinding = admission_fixtures._recall_prebinding_plan(
                    fixture,
                    provider_numbers=(1,),
                )
                with (
                    patch.object(
                        coordinator,
                        "_admit_memory_recall_plan",
                        side_effect=RuntimeError("private admission detail"),
                    ),
                    patch.object(
                        coordinator,
                        "_inspect_memory_recall_plan_authority",
                    ) as inspect_authority,
                    patch.object(coordinator, "_invoke_memory_recall_plan") as invoke,
                ):
                    result = _coordinate_recall(fixture, prebinding)
            finally:
                asyncio.run(fixture.mounted_runtime.stop())

            self.assertEqual(result.fanout_state, "unavailable")
            self.assertEqual(result.lanes, ())
            self.assertEqual(result.items, ())
            inspect_authority.assert_not_called()
            invoke.assert_not_called()

    def test_base_exception_from_preflight_or_fanout_propagates_after_cleanup(self) -> None:
        for phase in ("preflight", "fanout"):
            with self.subTest(phase=phase), tempfile.TemporaryDirectory() as tmpdir:
                fixture = fanout_fixtures._build_fixture(Path(tmpdir))
                prebinding = admission_fixtures._recall_prebinding_plan(
                    fixture,
                    provider_numbers=(1, 2),
                )
                captured = []
                fatal = _FatalProbe(phase)
                original_admit = coordinator._admit_memory_recall_plan

                def admit(
                    *,
                    _original_admit=original_admit,
                    _captured=captured,
                    **kwargs,
                ):
                    admitted = _original_admit(**kwargs)
                    _captured.append(admitted)
                    return admitted

                inspection_patch = (
                    patch.object(
                        coordinator,
                        "_inspect_memory_recall_plan_authority",
                        side_effect=fatal,
                    )
                    if phase == "preflight"
                    else patch.object(
                        coordinator,
                        "_inspect_memory_recall_plan_authority",
                        return_value=_MemoryOperationAuthorityInspectionState.READY,
                    )
                )
                fanout = fatal if phase == "fanout" else AssertionError("must not invoke")
                try:
                    with (
                        patch.object(
                            coordinator,
                            "_admit_memory_recall_plan",
                            side_effect=admit,
                        ),
                        inspection_patch,
                        patch.object(
                            coordinator,
                            "_invoke_memory_recall_plan",
                            side_effect=fanout,
                        ),
                        self.assertRaises(_FatalProbe) as raised,
                    ):
                        _coordinate_recall(fixture, prebinding)
                finally:
                    asyncio.run(fixture.mounted_runtime.stop())

                self.assertIs(raised.exception, fatal)
                self.assertEqual(len(captured), 1)
                with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                    captured[0]._claim_for_fanout()

    def test_no_persistence_observe_needs_no_grants_or_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = fanout_fixtures._build_fixture(Path(tmpdir))
            prebinding = admission_fixtures._observe_prebinding_plan(
                fixture,
                provider_numbers=(1,),
                policy_id="agent.memory_policy.no_persistence.v1",
            )
            outer_calls = 0

            def revalidate_outer_flow() -> None:
                nonlocal outer_calls
                outer_calls += 1

            try:
                with patch(
                    "branespace.app.services.memory.operation_authority.authority_checks."
                    "_read_scoped_permission_grant_snapshot",
                    side_effect=AssertionError("no grant snapshot is needed"),
                ):
                    result = _coordinate_memory_observe_plan(
                        app_home=fixture.app_home,
                        plugin_source_roots=(fixture.source_root,),
                        mounted_runtime=fixture.mounted_runtime,
                        prebinding_plan=prebinding,
                        envelope=_seal_memory_observe_envelope(
                            text_inputs=(_PRIVATE_PROMPT,),
                            causal_exclusion_id=str(uuid4()),
                        ),
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        vault=None,
                        revalidate_outer_flow=revalidate_outer_flow,
                    )
            finally:
                asyncio.run(fixture.mounted_runtime.stop())

            self.assertEqual(result.fanout_state, "completed")
            self.assertEqual(len(result.lanes), 1)
            self.assertEqual(result.lanes[0].lane_state, "persistence_denied")
            self.assertEqual(outer_calls, 0)
            self.assertFalse(any(path.exists() for path in fixture.plan_fixture.call_logs))

    def test_active_recall_requires_outer_and_embedding_grants_before_disclosure(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = semantic_fixtures._build_fixture(Path(tmpdir))
            pin_fixtures._insert_active_generation(fixture.base)
            selection = replace(
                pin_fixtures._recall_selection(pin_fixtures.ACTIVE_SCOPE_ID),
                policy=MemoryPolicyProfile(_PERSISTENCE_ADMITTED_POLICY_ID),
                limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
            )
            prebinding = _MemoryRecallPrebindingPlan(
                caller_plugin_id=pin_fixtures.CALLER_PLUGIN_ID,
                selections=(selection,),
            )
            admitted = coordinator._admit_memory_recall_plan(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                mounted_runtime=fixture.base.mounted_runtime,
                prebinding_plan=prebinding,
            )
            try:
                semantic_fixtures._grant_recall(fixture, admitted.lanes[0])
            finally:
                admitted._revoke()

            try:
                with patch.object(
                    coordinator,
                    "_invoke_memory_recall_plan",
                    side_effect=AssertionError("missing child grant must block all disclosure"),
                ) as invoke:
                    denied = _coordinate_memory_recall_plan(
                        app_home=fixture.app_home,
                        plugin_source_roots=(fixture.source_root,),
                        mounted_runtime=fixture.base.mounted_runtime,
                        prebinding_plan=prebinding,
                        text_inputs=(semantic_fixtures._PROMPT_SENTINEL,),
                        parent_operation_id=str(uuid4()),
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        vault=None,
                        revalidate_outer_flow=lambda: None,
                    )
                self.assertEqual(denied.fanout_state, "authority_denied")
                self.assertEqual(denied.lanes[0].lane_state, "unattempted")
                invoke.assert_not_called()
                self.assertEqual(semantic_fixtures._handler_calls(fixture), ())
                self.assertEqual(semantic_fixtures._model_calls(fixture), ())

                semantic_fixtures._grant_embedding(fixture)
                semantic_fixtures._set_mode(fixture, "active_recall_success")
                succeeded = _coordinate_memory_recall_plan(
                    app_home=fixture.app_home,
                    plugin_source_roots=(fixture.source_root,),
                    mounted_runtime=fixture.base.mounted_runtime,
                    prebinding_plan=prebinding,
                    text_inputs=(semantic_fixtures._PROMPT_SENTINEL,),
                    parent_operation_id=str(uuid4()),
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    vault=None,
                    revalidate_outer_flow=lambda: None,
                )
            finally:
                asyncio.run(fixture.base.mounted_runtime.stop())
                for key in (
                    fixture.retained_database_key,
                    fixture.retained_generation_key,
                ):
                    if hasattr(builtins, key):
                        delattr(builtins, key)

            self.assertEqual(succeeded.fanout_state, "succeeded")
            self.assertEqual(succeeded.lanes[0].lane_state, "contributed")
            self.assertEqual(len(semantic_fixtures._handler_calls(fixture)), 1)
            self.assertEqual(len(semantic_fixtures._model_calls(fixture)), 1)


class MemoryOperationCoordinatorArchitectureTests(unittest.TestCase):
    def test_private_coordinator_has_exact_seams_and_no_effect_authority(self) -> None:
        self.assertEqual(coordinator.__all__, ())
        path = Path(coordinator.__file__)
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        package_source = path.with_name("__init__.py").read_text(encoding="utf-8")
        self.assertNotIn("coordinator", package_source)
        self.assertNotIn("_coordinate_memory_recall_plan", package_source)
        self.assertNotIn("_coordinate_memory_observe_plan", package_source)

        expected_parameters = {
            "_coordinate_memory_recall_plan": (
                "app_home",
                "plugin_source_roots",
                "mounted_runtime",
                "prebinding_plan",
                "text_inputs",
                "parent_operation_id",
                "command_origin",
                "vault",
                "revalidate_outer_flow",
            ),
            "_coordinate_memory_observe_plan": (
                "app_home",
                "plugin_source_roots",
                "mounted_runtime",
                "prebinding_plan",
                "envelope",
                "command_origin",
                "vault",
                "revalidate_outer_flow",
            ),
        }
        for name, expected in expected_parameters.items():
            function = getattr(coordinator, name)
            parameters = tuple(inspect.signature(function).parameters.values())
            self.assertEqual(tuple(parameter.name for parameter in parameters), expected)
            self.assertTrue(
                all(parameter.kind is inspect.Parameter.KEYWORD_ONLY for parameter in parameters)
            )

        imported_modules = tuple(
            node.module
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module is not None
        )
        forbidden_imports = (
            "branespace.app.cli",
            "branespace.app.server",
            "branespace.app.services.memory.operation_authority.authority_commands",
            "branespace.app.services.models.embedding.authority_commands",
            "branespace.app.services.models.inference.authority_commands",
            "branespace.data_layer",
            "branespace.kernel.services",
            "branespace.surfaces",
        )
        self.assertFalse(
            tuple(
                imported for imported in imported_modules if imported.startswith(forbidden_imports)
            )
        )
        called_names = {
            node.func.id
            if isinstance(node.func, ast.Name)
            else node.func.attr
            if isinstance(node.func, ast.Attribute)
            else ""
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
        }
        self.assertTrue(
            {
                "_admit_memory_recall_plan",
                "_admit_memory_observe_plan",
                "_inspect_memory_recall_plan_authority",
                "_inspect_memory_observe_plan_authority",
                "_invoke_memory_recall_plan",
                "_invoke_memory_observe_plan",
                "_revoke",
            }.issubset(called_names)
        )
        self.assertTrue(
            {
                "grant_memory_recall_authority",
                "grant_memory_observe_authority",
                "grant_model_embedding_authority",
                "grant_model_inference_authority",
                "invoke_capability_provider",
                "invoke_provider_handler",
            }.isdisjoint(called_names)
        )


def _coordinate_recall(fixture, prebinding):
    return _coordinate_memory_recall_plan(
        app_home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        prebinding_plan=prebinding,
        text_inputs=(_PRIVATE_PROMPT,),
        parent_operation_id=str(uuid4()),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        vault=None,
        revalidate_outer_flow=lambda: None,
    )


if __name__ == "__main__":
    unittest.main()

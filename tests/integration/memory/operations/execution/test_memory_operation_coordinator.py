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
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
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
from tests.support.memory.operations import operation_fanout as fanout_fixtures
from tests.support.memory.providers import active_generation as semantic_fixtures
from tests.support.memory.providers import plugin as pin_fixtures

_PRIVATE_PROMPT = "private coordinator prompt sentinel 731d"
_PERSISTENCE_ADMITTED_POLICY_ID = "agent.memory_policy.persistence_admitted.v1"
_BOUNDED_LIMITS_ID = "agent.memory_limits.bounded.v1"


class MemoryOperationCoordinatorTests(unittest.TestCase):
    def test_no_persistence_observe_needs_no_grants_or_snapshot(self) -> None:
        with fanout_fixtures._fanout_fixture() as fixture:
            prebinding = fanout_fixtures._observe_prebinding_plan(
                fixture,
                provider_numbers=(1,),
                policy_id="agent.memory_policy.no_persistence.v1",
            )
            outer_calls = 0

            def revalidate_outer_flow() -> None:
                nonlocal outer_calls
                outer_calls += 1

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


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import asyncio
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import branespace.app.services.memory.operation_invocations.fanout_execution as fanout_execution
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryActiveGenerationPinUnavailable,
    _MemoryObservePrebindingPlan,
    _MemoryRecallPrebindingPlan,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryLimitsProfile,
    MemoryPolicyProfile,
)
from branespace.app.services.memory.operation_contracts.observations import (
    _seal_memory_observe_envelope,
)
from branespace.app.services.memory.operation_coordination.active_generation.plan_admission import (
    _admit_memory_observe_plan,
    _admit_memory_recall_plan,
)
from branespace.app.services.memory.operation_invocations.fanout_execution import (
    _invoke_memory_observe_plan,
    _invoke_memory_recall_plan,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.memory.operations.operation_fanout import (
    _BOUNDED_LIMITS_ID,
    _PERSISTENCE_ADMITTED_POLICY_ID,
    _fanout_fixture,
    _recall_prebinding_plan,
)
from tests.support.memory.providers import active_generation as semantic_fixtures
from tests.support.memory.providers import plugin as pin_fixtures


class _FatalProbe(BaseException):
    pass


@contextmanager
def _semantic_fixture(state: str):
    with tempfile.TemporaryDirectory() as tmpdir:
        fixture = semantic_fixtures._build_fixture(Path(tmpdir))
        try:
            if state == "active":
                pin_fixtures._insert_active_generation(fixture.base)
            scope_id = (
                pin_fixtures.EMPTY_SCOPE_ID if state == "empty" else pin_fixtures.ACTIVE_SCOPE_ID
            )
            yield fixture, scope_id
        finally:
            asyncio.run(fixture.base.mounted_runtime.stop())


def _admit_semantic_recall(fixture: semantic_fixtures._Fixture, scope_id: str):
    selection = replace(
        pin_fixtures._recall_selection(scope_id),
        policy=MemoryPolicyProfile(_PERSISTENCE_ADMITTED_POLICY_ID),
        limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
    )
    return _admit_memory_recall_plan(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=fixture.base.mounted_runtime,
        prebinding_plan=_MemoryRecallPrebindingPlan(
            caller_plugin_id=pin_fixtures.CALLER_PLUGIN_ID,
            selections=(selection,),
        ),
    )


def _admit_recall(fixture, prebinding: _MemoryRecallPrebindingPlan):
    return _admit_memory_recall_plan(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        prebinding_plan=prebinding,
    )


def _invoke_recall(fixture, admitted, text: str):
    return _invoke_memory_recall_plan(
        app_home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        plan=admitted,
        text_inputs=(text,),
        parent_operation_id=str(uuid4()),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        vault=None,
        revalidate_outer_flow=lambda: None,
    )


class MemoryCertifiedFanoutAdmissionTests(unittest.TestCase):
    def test_base_exception_during_fanout_validation_still_revokes_the_plan(self) -> None:
        with _fanout_fixture() as fixture:
            admitted = _admit_recall(
                fixture, _recall_prebinding_plan(fixture, provider_numbers=(1,))
            )
            fatal = _FatalProbe("validation interruption")
            with (
                patch.object(fanout_execution, "_validate_structural_inputs", side_effect=fatal),
                self.assertRaises(_FatalProbe) as raised,
            ):
                _invoke_recall(fixture, admitted, "private validation sentinel")

            self.assertIs(raised.exception, fatal)
            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                admitted._claim._claim_for_fanout(admitted)
            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                admitted.lanes[0]._claim._claim_for_semantic_invocation()

    def test_empty_and_active_recall_flow_through_real_certified_fanout(self) -> None:
        for state in ("empty", "active"):
            with self.subTest(state=state), _semantic_fixture(state) as (fixture, scope_id):
                admitted = _admit_semantic_recall(fixture, scope_id)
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

    def test_empty_and_active_observe_flow_through_real_certified_fanout(self) -> None:
        for state in ("empty", "active"):
            with self.subTest(state=state), _semantic_fixture(state) as (fixture, scope_id):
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


if __name__ == "__main__":
    unittest.main()

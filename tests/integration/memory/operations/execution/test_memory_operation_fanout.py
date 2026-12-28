from __future__ import annotations

import inspect
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _CertifiedUnpinnedMemoryObserveParticipant,
    _CertifiedUnpinnedMemoryRecallParticipant,
)
from branespace.app.services.memory.operation_contracts.observations import (
    _seal_memory_observe_envelope,
    _SealedMemoryObserveEnvelope,
)
from branespace.app.services.memory.operation_coordination.active_generation.plan_admission import (
    _AdmittedMemoryObservePlan,
    _AdmittedMemoryRecallPlan,
    _VolatileMemoryPlanAdmissionClaim,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObservePlan,
    PreparedMemoryRecallPlan,
)
from branespace.app.services.memory.operation_invocations import (
    fanout_execution,
    observe_outcomes,
    recall_outcomes,
)
from branespace.app.services.memory.operation_invocations.fanout_execution import (
    _invoke_memory_observe_plan,
    _invoke_memory_recall_plan,
)
from branespace.app.services.memory.operation_invocations.observe_context_values import (
    _MemoryObserveParticipantInvocationResult,
)
from branespace.app.services.memory.operation_invocations.recall_context import (
    _MemoryRecallParticipantInvocationResult,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory.memory_operations import (
    MemoryObserveResponse,
    MemoryRecallResponse,
)
from tests.support.memory.operations.operation_fanout import (
    _FANOUT_INVOCATION_MODULES,
    _PRIVATE_INVOCATION_MODULES,
    _called_names,
    _direct_handler_calls,
    _fanout_fixture,
    _Fixture,
    _imported_module_names,
    _observe_plan,
    _observe_selection,
    _private_invocation_module_evidence,
    _private_invocation_package_source,
    _public_top_level_definition_names,
    _recall_plan,
    _recall_selection,
)

_PROMPT_SENTINEL = "private fanout prompt sentinel 51b3"
_RECALL_ONE_SENTINEL = "private first recall sentinel 51b3"
_RECALL_TWO_SENTINEL = "private second recall sentinel 51b3"


def _recall_pair(fixture, first, second, *, first_required=True, second_required=True):
    return _recall_plan(
        fixture,
        _recall_selection(fixture, provider_number=1, ordinal=first, required=first_required),
        _recall_selection(fixture, provider_number=2, ordinal=second, required=second_required),
    )


def _observe_pair(fixture, first, second, *, second_required=True):
    return _observe_plan(
        fixture,
        _observe_selection(fixture, provider_number=1, ordinal=first),
        _observe_selection(fixture, provider_number=2, ordinal=second, required=second_required),
    )


class MemoryOperationFanoutTests(unittest.TestCase):
    def _assert_fanout(self, result, invoke, state, lanes, *, calls):
        self.assertEqual(invoke.call_count, calls)
        self.assertFalse(any(call.args for call in invoke.call_args_list))
        self.assertEqual(result.fanout_state, state)
        self.assertEqual(tuple(lane.lane_state for lane in result.lanes), lanes)

    def test_optional_failure_and_unknown_continue_to_required_recall(self) -> None:
        for optional_state in ("provider_failed", "outcome_unknown"):
            with self.subTest(optional_state=optional_state), _fanout_fixture() as fixture:
                plan = _recall_pair(fixture, 6, 5, first_required=False)
                with _patch_recall_lane(
                    side_effect=(
                        _recall_lane_result(optional_state),
                        _recall_lane_result("succeeded", texts=(_RECALL_TWO_SENTINEL,)),
                    ),
                ) as invoke_lane:
                    result = _invoke_recall(fixture, plan=plan)

                self._assert_fanout(
                    result, invoke_lane, "succeeded", ("optional_failed", "contributed"), calls=2
                )
                self.assertEqual(tuple(item.text for item in result.items), (_RECALL_TWO_SENTINEL,))

    def test_recall_lane_exception_is_unavailable_without_retry(self) -> None:
        for first_required, expected_state, expected_lane_states, expected_calls in (
            (True, "unavailable", ("failed", "unattempted"), 1),
            (False, "succeeded", ("optional_failed", "contributed"), 2),
        ):
            with self.subTest(first_required=first_required), _fanout_fixture() as fixture:
                plan = _recall_pair(fixture, 3, 7, first_required=first_required)
                queued = (
                    RuntimeError("private recall lane failure"),
                    _recall_lane_result("succeeded", texts=(_RECALL_TWO_SENTINEL,)),
                )
                with _patch_recall_lane(side_effect=queued) as invoke:
                    result = _invoke_recall(fixture, plan=plan)

                self._assert_fanout(
                    result, invoke, expected_state, expected_lane_states, calls=expected_calls
                )
                self.assertEqual(result.lanes[0].invocation_state, "unavailable")
                self.assertNotIn("private recall lane failure", repr(result))
                self.assertEqual(
                    tuple(item.text for item in result.items),
                    (_RECALL_TWO_SENTINEL,) if not first_required else (),
                )

    def test_observe_lane_exception_or_invalid_return_is_unknown_and_continues(self) -> None:
        for failure_kind in ("exception", "invalid_return"):
            with self.subTest(failure_kind=failure_kind), _fanout_fixture() as fixture:
                plan = _observe_pair(fixture, 3, 7)
                first = (
                    RuntimeError("private observe lane failure")
                    if failure_kind == "exception"
                    else object()
                )
                queued = (first, _observe_lane_result("succeeded", disposition="retained"))
                with _patch_observe_lane(side_effect=queued) as invoke:
                    result = _invoke_observe(fixture, plan=plan)

                self._assert_fanout(
                    result, invoke, "outcome_unknown", ("outcome_unknown", "observed"), calls=2
                )
                self.assertEqual(result.lanes[0].invocation_state, "outcome_unknown")
                self.assertEqual(result.lanes[1].disposition, "retained")
                self.assertNotIn("private observe lane failure", repr(result))

    def test_outer_denial_before_second_lane_stops_later_recall_without_retry(self) -> None:
        with _fanout_fixture() as fixture:
            plan = _recall_pair(fixture, 1, 2)
            checkpoints = 0

            def deny_second_lane() -> str | None:
                nonlocal checkpoints
                checkpoints += 1
                return "authority_denied" if checkpoints == 2 else None

            with _patch_recall_lane(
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
            self._assert_fanout(
                result, invoke_lane, "authority_denied", ("contributed", "unattempted"), calls=1
            )
            self.assertEqual(result.items, ())

    def test_coherent_plan_drift_before_second_lane_stops_later_observe(self) -> None:
        with _fanout_fixture() as fixture:
            plan = _observe_pair(fixture, 1, 2)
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

            with _patch_observe_lane(
                return_value=_observe_lane_result("succeeded", disposition="declined")
            ) as invoke_lane:
                result = _invoke_observe(
                    fixture,
                    plan=plan,
                    revalidate_outer_flow=drift_second_lane,
                )

            self.assertEqual(checkpoints, 2)
            self._assert_fanout(
                result, invoke_lane, "unavailable", ("observed", "unattempted"), calls=1
            )


def _patch_recall_lane(**options):
    return patch.object(fanout_execution, "_invoke_memory_recall_participant", **options)


def _patch_observe_lane(**options):
    return patch.object(fanout_execution, "_invoke_memory_observe_participant", **options)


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
    return recall_outcomes._result(state, response=response)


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
    return observe_outcomes._result(state, response=response)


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
        evidence = _private_invocation_module_evidence()
        for item in evidence:
            with self.subTest(module=item.module.__name__):
                self.assertEqual(item.module.__all__, ())
                self.assertEqual(_public_top_level_definition_names(item.tree), ())

        package_source = _private_invocation_package_source()
        for module in _PRIVATE_INVOCATION_MODULES:
            with self.subTest(package_export=module.__name__):
                self.assertNotIn(Path(module.__file__).stem, package_source)
        self.assertNotIn("_invoke_memory_recall_plan", package_source)
        self.assertNotIn("_invoke_memory_observe_plan", package_source)

    def test_fanout_uses_only_private_typed_lanes_without_generic_or_direct_handlers(
        self,
    ) -> None:
        evidence = _private_invocation_module_evidence()
        forbidden_import_prefixes = (
            "branespace.app.cli",
            "branespace.app.server",
            "branespace.app.services.governance.capabilities.invocations",
            "branespace.app.services.governance.capabilities.routes",
            "branespace.data_layer",
            "branespace.kernel.services",
            "branespace.surfaces",
            "fastapi",
            "starlette",
        )
        self.assertFalse(
            tuple(
                module
                for module in _imported_module_names(evidence)
                if module.startswith(forbidden_import_prefixes)
            )
        )
        forbidden_calls = {
            "invoke_capability_provider",
            "invoke_capability_provider_with_trace",
            "invoke_prepared_capability_provider",
            "invoke_provider_handler",
        }
        self.assertTrue(forbidden_calls.isdisjoint(_called_names(evidence)))
        self.assertTrue(all("ProviderInvocationContext" not in item.source for item in evidence))

        fanout_called_names = _called_names(
            evidence,
            modules=_FANOUT_INVOCATION_MODULES,
        )
        self.assertIn("_invoke_memory_recall_participant", fanout_called_names)
        self.assertIn("_invoke_memory_observe_participant", fanout_called_names)
        self.assertFalse(
            _direct_handler_calls(
                evidence,
                modules=_FANOUT_INVOCATION_MODULES,
            )
        )


if __name__ == "__main__":
    unittest.main()

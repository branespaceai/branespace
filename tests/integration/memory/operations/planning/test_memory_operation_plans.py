from __future__ import annotations

import hashlib
import inspect
import tempfile
import unittest
from dataclasses import fields, replace
from pathlib import Path
from unittest import mock

import branespace.app.services.memory.operation_coordination.plans.runtime_evidence as memory_operation_plans
from branespace.app.runtime.plugins.artifacts import (
    verify_plugin_runtime_artifact_stage,
)
from branespace.app.services.extensions.runtime import (
    ProviderContractSidecarResult,
    ProviderHandlerReference,
)
from branespace.app.services.memory.operation_contracts.bindings import (
    MemoryDependencyProfile,
    MemoryQueryEmbeddingDependency,
)
from branespace.app.services.memory.operation_contracts.dtos import MemoryScopeProfile
from branespace.app.services.memory.operation_coordination.plans.models import (
    MemoryObserveParticipantSelection,
    MemoryOperationPlanError,
    MemoryRecallParticipantSelection,
    PreparedMemoryObserveParticipant,
    PreparedMemoryObservePlan,
    PreparedMemoryRecallParticipant,
    PreparedMemoryRecallPlan,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_OBSERVE_CONTRACT_DIGEST,
    MEMORY_OBSERVE_CONTRACT_ID,
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_CONTRACT_DIGEST,
    MEMORY_RECALL_CONTRACT_ID,
    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
)
from tests.support.memory.operations.operation_plans import (
    CALLER_PLUGIN_ID,
    PROVIDER_ONE_PLUGIN_ID,
    PROVIDER_TWO_PLUGIN_ID,
    _activation,
    _assert_unavailable,
    _build_fixture,
    _observe_selection,
    _prepare_observe_participant,
    _prepare_observe_plan,
    _prepare_recall_participant,
    _prepare_recall_plan,
    _profiles,
    _provider_id,
    _recall_selection,
    _rederive_observe,
    _rederive_observe_plan,
    _rederive_recall,
    _rederive_recall_plan,
    _registry_without_provider,
    _revalidate_observe,
    _revalidate_observe_plan,
    _revalidate_recall,
    _revalidate_recall_plan,
    _stale_embedding_binding,
    _total_calls,
)


class MemoryOperationPlanTests(unittest.TestCase):
    def test_zero_one_two_plans_preserve_explicit_execution_order_and_lane_identity(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            zero = _prepare_observe_plan(fixture, ())
            first = _observe_selection(fixture, provider_number=1, ordinal=7, required=True)
            second = _observe_selection(fixture, provider_number=2, ordinal=2, required=False)
            one = _prepare_observe_plan(fixture, (first,))
            two = _prepare_observe_plan(fixture, (first, second))
            reordered = _prepare_observe_plan(fixture, (second, first))

            self.assertIs(type(zero), PreparedMemoryObservePlan)
            self.assertEqual(zero.participants, ())
            self.assertEqual(tuple(item.selection for item in two.participants), (first, second))
            self.assertEqual(
                tuple(item.selection for item in reordered.participants),
                (second, first),
            )
            self.assertEqual(one.participants[0].binding, two.participants[0].binding)
            self.assertEqual(
                one.participants[0].authority_scope, two.participants[0].authority_scope
            )
            self.assertEqual(two.participants[0].selection.participant_ordinal, 7)
            self.assertEqual(two.participants[1].selection.participant_ordinal, 2)
            self.assertTrue(two.participants[0].binding.payload["participant"]["required"])
            self.assertFalse(two.participants[1].binding.payload["participant"]["required"])
            self.assertEqual(_total_calls(fixture), 0)

    def test_recall_plan_excludes_unselected_active_providers_and_preserves_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            second = _recall_selection(fixture, provider_number=2, ordinal=9, required=False)

            zero = _prepare_recall_plan(fixture, ())
            plan = _prepare_recall_plan(fixture, (second,))

            self.assertIs(type(zero), PreparedMemoryRecallPlan)
            self.assertEqual(zero.participants, ())
            self.assertEqual(len(plan.participants), 1)
            self.assertEqual(plan.participants[0].provider.provider_id, _provider_id(2, "recall"))
            self.assertNotEqual(
                plan.participants[0].provider.provider_id, _provider_id(1, "recall")
            )
            self.assertFalse(plan.participants[0].binding.payload["participant"]["required"])
            self.assertEqual(_total_calls(fixture), 0)

    def test_participant_and_plan_rederive_and_revalidate(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            observe_selection = _observe_selection(fixture, provider_number=1, ordinal=3)
            recall_selection = _recall_selection(fixture, provider_number=1, ordinal=4)
            observe = _prepare_observe_participant(fixture, observe_selection)
            recall = _prepare_recall_participant(fixture, recall_selection)
            observe_plan = _prepare_observe_plan(fixture, (observe_selection,))
            recall_plan = _prepare_recall_plan(fixture, (recall_selection,))

            self.assertIs(type(observe), PreparedMemoryObserveParticipant)
            self.assertIs(type(recall), PreparedMemoryRecallParticipant)
            self.assertEqual(_rederive_observe(fixture, observe), observe)
            self.assertEqual(_rederive_recall(fixture, recall), recall)
            self.assertEqual(_revalidate_observe(fixture, observe), observe)
            self.assertEqual(_revalidate_recall(fixture, recall), recall)
            self.assertEqual(_rederive_observe_plan(fixture, observe_plan), observe_plan)
            self.assertEqual(_rederive_recall_plan(fixture, recall_plan), recall_plan)
            self.assertEqual(_revalidate_observe_plan(fixture, observe_plan), observe_plan)
            self.assertEqual(_revalidate_recall_plan(fixture, recall_plan), recall_plan)
            self.assertEqual(_total_calls(fixture), 0)

    def test_prebinding_runtime_evidence_is_dependency_free_and_final_resolution_keeps_owner_gate(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            source = memory_operation_plans._source_evidence(
                home=fixture.app_home,
                source_roots=(fixture.source_root,),
            )
            provider_id = _provider_id(1, "observe")
            contract_identity = (
                MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
                MEMORY_OBSERVE_CONTRACT_ID,
                MEMORY_OBSERVE_CONTRACT_DIGEST,
            )

            with mock.patch.object(
                memory_operation_plans,
                "_resolve_memory_provider_prebinding_runtime_evidence",
                wraps=(memory_operation_plans._resolve_memory_provider_prebinding_runtime_evidence),
            ) as provider_resolver:
                evidence = memory_operation_plans._resolve_memory_prebinding_runtime_evidence(
                    runtime_snapshot=fixture.runtime,
                    caller_plugin_id=CALLER_PLUGIN_ID,
                    capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
                    contract_identity=contract_identity,
                    provider_id=provider_id,
                    source=source,
                    caller_activation=None,
                )

            provider_resolver.assert_called_once_with(
                runtime_snapshot=fixture.runtime,
                capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
                contract_identity=contract_identity,
                provider_id=provider_id,
                source=source,
            )

            self.assertEqual(evidence.caller_activation, _activation(fixture, CALLER_PLUGIN_ID))
            self.assertEqual(evidence.provider.provider_id, provider_id)
            self.assertEqual(
                evidence.provider_activation,
                _activation(fixture, PROVIDER_ONE_PLUGIN_ID),
            )
            self.assertEqual(evidence.provider_contract.provider_id, provider_id)
            self.assertEqual(evidence.provider_load_result.plugin_id, PROVIDER_ONE_PLUGIN_ID)
            self.assertTrue(evidence.handler.accepts_context)
            revalidated = memory_operation_plans._revalidate_memory_prebinding_runtime_evidence(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                runtime_snapshot=fixture.runtime,
                evidence=evidence,
            )
            self.assertEqual(revalidated, evidence)
            self.assertIs(revalidated.handler.handler, evidence.handler.handler)

            foreign_dependency = MemoryDependencyProfile.for_observe(
                "fixture.memory.dependencies.foreign_owner.v1",
                _activation(fixture, PROVIDER_TWO_PLUGIN_ID),
            )
            foreign_selection = MemoryObserveParticipantSelection(
                provider_id=provider_id,
                participant_ordinal=0,
                participant_required=True,
                **_profiles(foreign_dependency),
            )
            with mock.patch.object(
                memory_operation_plans,
                "_resolve_memory_prebinding_runtime_evidence",
                wraps=memory_operation_plans._resolve_memory_prebinding_runtime_evidence,
            ) as prebinding_resolver:
                _assert_unavailable(
                    self,
                    lambda: memory_operation_plans._resolve_memory_runtime_evidence(
                        runtime_snapshot=fixture.runtime,
                        caller_plugin_id=CALLER_PLUGIN_ID,
                        capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
                        contract_identity=contract_identity,
                        selection=foreign_selection,
                        source=source,
                        caller_activation=None,
                    ),
                )

            prebinding_resolver.assert_called_once()
            self.assertEqual(prebinding_resolver.call_args.kwargs["provider_id"], provider_id)
            self.assertNotIn("selection", prebinding_resolver.call_args.kwargs)
            self.assertEqual(_total_calls(fixture), 0)

    def test_provider_prebinding_evidence_excludes_caller_and_generic_validator_is_unchanged(
        self,
    ) -> None:
        validate_caller_source = inspect.getsource(memory_operation_plans._validate_caller)
        self.assertEqual(
            hashlib.sha256(validate_caller_source.encode("utf-8")).hexdigest(),
            "645cda695f2cba5bf7ca6c20c633800a14017882fd8cb0d8096bc911f29a4816",
        )
        self.assertNotIn("profile", validate_caller_source.casefold())

        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            source = memory_operation_plans._source_evidence(
                home=fixture.app_home,
                source_roots=(fixture.source_root,),
            )
            evidence = memory_operation_plans._resolve_memory_provider_prebinding_runtime_evidence(
                runtime_snapshot=fixture.runtime,
                capability_name=MEMORY_RECALL_CAPABILITY_NAME,
                contract_identity=(
                    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
                    MEMORY_RECALL_CONTRACT_ID,
                    MEMORY_RECALL_CONTRACT_DIGEST,
                ),
                provider_id=_provider_id(1, "recall"),
                source=source,
            )

            self.assertEqual(
                tuple(item.name for item in fields(type(evidence))),
                (
                    "provider",
                    "provider_activation",
                    "provider_contract",
                    "provider_load_result",
                    "handler",
                ),
            )
            self.assertFalse(hasattr(evidence, "caller_activation"))
            self.assertEqual(evidence.provider.provider_id, _provider_id(1, "recall"))
            self.assertEqual(_total_calls(fixture), 0)

    def test_exact_sidecar_selection_allows_unrelated_sidecar_and_rejects_wrong_or_duplicate_exact(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            selection = _observe_selection(fixture, provider_number=1, ordinal=1)
            prepared = _prepare_observe_participant(fixture, selection)
            exact = prepared.provider_contract
            unrelated = ProviderContractSidecarResult(
                provider_id=exact.provider_id,
                provider_plugin_id=exact.provider_plugin_id,
                capability_name=exact.capability_name,
                activated_manifest_digest=exact.activated_manifest_digest,
                runtime_artifact_revision=exact.runtime_artifact_revision,
                steward_plugin_id="ai.branespace.fixture.unrelated_contract_steward",
                contract_id="fixture.memory.unrelated.contract.v1",
                contract_digest="sha256:" + "a" * 64,
            )
            runtime_with_unrelated = replace(
                fixture.runtime,
                provider_contract_sidecars=(
                    *fixture.runtime.provider_contract_sidecars,
                    unrelated,
                ),
                plugin_results=tuple(
                    replace(
                        result,
                        provider_contract_sidecars=(
                            *result.provider_contract_sidecars,
                            unrelated,
                        ),
                    )
                    if result == prepared.provider_load_result
                    else result
                    for result in fixture.runtime.plugin_results
                ),
            )

            resolved = _prepare_observe_participant(
                replace(fixture, runtime=runtime_with_unrelated),
                selection,
            )
            self.assertEqual(resolved.provider_contract, exact)

            wrong = replace(exact, contract_digest="sha256:" + "b" * 64)
            wrong_runtime = replace(
                fixture.runtime,
                provider_contract_sidecars=tuple(
                    wrong if sidecar == exact else sidecar
                    for sidecar in fixture.runtime.provider_contract_sidecars
                ),
                plugin_results=tuple(
                    replace(
                        result,
                        provider_contract_sidecars=tuple(
                            wrong if sidecar == exact else sidecar
                            for sidecar in result.provider_contract_sidecars
                        ),
                    )
                    if result == prepared.provider_load_result
                    else result
                    for result in fixture.runtime.plugin_results
                ),
            )
            duplicate_runtime = replace(
                fixture.runtime,
                provider_contract_sidecars=(
                    *fixture.runtime.provider_contract_sidecars,
                    exact,
                ),
            )
            for label, runtime in (
                ("wrong", wrong_runtime),
                ("duplicate exact", duplicate_runtime),
            ):
                with self.subTest(sidecar=label):
                    _assert_unavailable(
                        self,
                        lambda runtime=runtime: _prepare_observe_participant(
                            replace(fixture, runtime=runtime),
                            selection,
                        ),
                    )
            self.assertEqual(_total_calls(fixture), 0)

    def test_prebinding_runtime_evidence_revalidation_rejects_caller_and_handler_drift(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            source = memory_operation_plans._source_evidence(
                home=fixture.app_home,
                source_roots=(fixture.source_root,),
            )
            evidence = memory_operation_plans._resolve_memory_prebinding_runtime_evidence(
                runtime_snapshot=fixture.runtime,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=MEMORY_RECALL_CAPABILITY_NAME,
                contract_identity=(
                    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
                    MEMORY_RECALL_CONTRACT_ID,
                    MEMORY_RECALL_CONTRACT_DIGEST,
                ),
                provider_id=_provider_id(1, "recall"),
                source=source,
                caller_activation=None,
            )

            async def replacement_handler(request, context):
                return {"schema_version": 1, "items": []}

            caller_drift = replace(
                fixture.runtime,
                activated_manifest_digests=tuple(
                    replace(item, manifest_digest="sha256:" + "f" * 64)
                    if item == evidence.caller_activation
                    else item
                    for item in fixture.runtime.activated_manifest_digests
                ),
            )
            handler_drift = replace(
                fixture.runtime,
                provider_handlers=tuple(
                    ProviderHandlerReference(
                        provider_id=item.provider_id,
                        provider_plugin_id=item.provider_plugin_id,
                        capability_name=item.capability_name,
                        handler=replacement_handler,
                    )
                    if item.provider_id == evidence.provider.provider_id
                    else item
                    for item in fixture.runtime.provider_handlers
                ),
            )

            for label, runtime in (
                ("caller activation", caller_drift),
                ("handler callable identity", handler_drift),
            ):
                with self.subTest(drift=label):
                    _assert_unavailable(
                        self,
                        lambda runtime=runtime: (
                            memory_operation_plans._revalidate_memory_prebinding_runtime_evidence(
                                home=fixture.app_home,
                                plugin_source_roots=(fixture.source_root,),
                                runtime_snapshot=runtime,
                                evidence=evidence,
                            )
                        ),
                    )

            self.assertEqual(_total_calls(fixture), 0)

    def test_plan_rejects_duplicate_over_limit_non_tuple_and_mixed_operation_selections(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            first = _observe_selection(fixture, provider_number=1, ordinal=1)
            same_provider = replace(first, participant_ordinal=2)
            second = _observe_selection(fixture, provider_number=2, ordinal=1)
            recall = _recall_selection(fixture, provider_number=1, ordinal=1)
            invalid_cases = (
                (first, same_provider),
                (first, second),
                tuple(first for _ in range(65)),
                [first],
                (recall,),
            )

            for selections in invalid_cases:
                with self.subTest(selections_type=type(selections), count=len(selections)):
                    _assert_unavailable(
                        self,
                        lambda selections=selections: _prepare_observe_plan(
                            fixture,
                            selections,  # type: ignore[arg-type]
                        ),
                    )

            with self.assertRaises(MemoryOperationPlanError):
                MemoryRecallParticipantSelection(
                    provider_id=_provider_id(1, "recall"),
                    participant_ordinal=1,
                    participant_required=True,
                    **_profiles(
                        MemoryDependencyProfile.for_observe(
                            "fixture.memory.dependencies.wrong_operation.v1",
                            _activation(fixture, PROVIDER_ONE_PLUGIN_ID),
                        )
                    ),
                )
            self.assertEqual(_total_calls(fixture), 0)

    def test_current_caller_provider_sidecar_loaded_result_and_handler_drift_fail_closed(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            selection = _observe_selection(fixture, provider_number=1, ordinal=1)
            prepared = _prepare_observe_participant(fixture, selection)
            caller_activation = _activation(fixture, CALLER_PLUGIN_ID)
            selected_handler = prepared.handler

            async def replacement_handler(request, context):
                return {"schema_version": 1, "disposition": "declined"}

            handler_drift = replace(
                fixture.runtime,
                provider_handlers=tuple(
                    ProviderHandlerReference(
                        provider_id=item.provider_id,
                        provider_plugin_id=item.provider_plugin_id,
                        capability_name=item.capability_name,
                        handler=replacement_handler,
                    )
                    if item == selected_handler
                    else item
                    for item in fixture.runtime.provider_handlers
                ),
            )
            invalid_runtimes = (
                replace(
                    fixture.runtime,
                    activated_manifest_digests=tuple(
                        replace(item, manifest_digest="sha256:" + "f" * 64)
                        if item == caller_activation
                        else item
                        for item in fixture.runtime.activated_manifest_digests
                    ),
                ),
                replace(
                    fixture.runtime,
                    active_capabilities=_registry_without_provider(
                        fixture,
                        prepared.provider.provider_id,
                    ),
                ),
                replace(
                    fixture.runtime,
                    provider_contract_sidecars=tuple(
                        item
                        for item in fixture.runtime.provider_contract_sidecars
                        if item != prepared.provider_contract
                    ),
                ),
                replace(
                    fixture.runtime,
                    plugin_results=tuple(
                        item
                        for item in fixture.runtime.plugin_results
                        if item != prepared.provider_load_result
                    ),
                ),
                replace(
                    fixture.runtime,
                    provider_handlers=tuple(
                        item
                        for item in fixture.runtime.provider_handlers
                        if item != prepared.handler
                    ),
                ),
            )
            for runtime in invalid_runtimes:
                with self.subTest(runtime=runtime):
                    _assert_unavailable(
                        self,
                        lambda runtime=runtime: _prepare_observe_participant(
                            replace(fixture, runtime=runtime),
                            selection,
                        ),
                    )
                    _assert_unavailable(
                        self,
                        lambda runtime=runtime: _revalidate_observe(
                            replace(fixture, runtime=runtime),
                            prepared,
                        ),
                    )

            rederived = _rederive_observe(replace(fixture, runtime=handler_drift), prepared)
            self.assertEqual(rederived.binding, prepared.binding)
            self.assertNotEqual(rederived.handler, prepared.handler)
            _assert_unavailable(
                self,
                lambda: _revalidate_observe(
                    replace(fixture, runtime=handler_drift),
                    prepared,
                ),
            )
            self.assertEqual(_total_calls(fixture), 0)

    def test_revalidation_rejects_a_substituted_prepared_handler(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            prepared = _prepare_observe_participant(
                fixture,
                _observe_selection(fixture, provider_number=1, ordinal=1),
            )

            async def substituted_handler(request, context):
                raise AssertionError("substituted handler must never run")

            forged = replace(
                prepared,
                handler=ProviderHandlerReference(
                    provider_id=prepared.provider.provider_id,
                    provider_plugin_id=prepared.provider.provider_plugin_id,
                    capability_name=prepared.provider.capability_name,
                    handler=substituted_handler,
                ),
            )
            self.assertNotEqual(forged.handler, prepared.handler)
            _assert_unavailable(
                self,
                lambda: _revalidate_observe(fixture, forged),
            )
            self.assertEqual(_total_calls(fixture), 0)

    def test_stale_embedding_child_is_rejected_while_model_free_profiles_remain_valid(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            owner = _activation(fixture, PROVIDER_ONE_PLUGIN_ID)
            stale_child = MemoryQueryEmbeddingDependency(_stale_embedding_binding(owner))
            stale_dependency = MemoryDependencyProfile.for_recall(
                "fixture.memory.dependencies.stale_embedding.v1",
                owner,
                query_embedding=stale_child,
            )
            selection = MemoryRecallParticipantSelection(
                provider_id=_provider_id(1, "recall"),
                participant_ordinal=1,
                participant_required=True,
                **_profiles(stale_dependency),
            )

            _assert_unavailable(
                self,
                lambda: _prepare_recall_participant(fixture, selection),
            )
            _prepare_observe_participant(
                fixture,
                _observe_selection(fixture, provider_number=1, ordinal=1),
            )
            _prepare_recall_participant(
                fixture,
                _recall_selection(fixture, provider_number=1, ordinal=1),
            )
            self.assertEqual(_total_calls(fixture), 0)

    def test_prepared_participant_rejects_selection_binding_inconsistency(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            prepared = _prepare_observe_participant(
                fixture,
                _observe_selection(fixture, provider_number=1, ordinal=1),
            )
            changed_selection = replace(
                prepared.selection,
                memory_scope=MemoryScopeProfile("fixture.memory.scope.changed.v1"),
            )

            _assert_unavailable(
                self,
                lambda: replace(prepared, selection=changed_selection),
            )
            _assert_unavailable(
                self,
                lambda: replace(
                    prepared,
                    authority_scope=replace(
                        prepared.authority_scope,
                        payload={
                            **prepared.authority_scope.payload,
                            "binding_digest": "sha256:" + "f" * 64,
                        },
                    ),
                ),
            )
            self.assertEqual(_total_calls(fixture), 0)

    def test_tampered_active_runtime_artifact_stage_fails_current_rederivation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            selection = _observe_selection(fixture, provider_number=1, ordinal=1)
            prepared = _prepare_observe_participant(fixture, selection)
            activation = prepared.provider_activation
            assert activation.runtime_artifact_revision is not None
            staged = verify_plugin_runtime_artifact_stage(
                app_home=fixture.app_home,
                plugin_id=activation.plugin_id,
                runtime_artifact_revision=activation.runtime_artifact_revision,
            )
            artifact_path = staged.root_path / "runtime.py"
            artifact_path.chmod(0o600)
            artifact_path.write_text("tampered active runtime stage\n", encoding="utf-8")

            _assert_unavailable(
                self,
                lambda: _rederive_observe(fixture, prepared),
            )

    def test_plan_types_are_closed_content_free_and_do_not_expose_handlers_in_repr(self) -> None:
        selection_fields = (
            "provider_id",
            "participant_ordinal",
            "participant_required",
            "memory_scope",
            "recipient",
            "downstream_flow",
            "policy",
            "limits",
            "dependency",
        )
        for selection_type in (
            MemoryObserveParticipantSelection,
            MemoryRecallParticipantSelection,
        ):
            self.assertEqual(tuple(item.name for item in fields(selection_type)), selection_fields)

        forbidden = {
            "callback",
            "causal_exclusion",
            "content",
            "database",
            "deadline",
            "idempotency_key",
            "input",
            "mount",
            "path",
            "prompt",
            "request",
            "text",
        }
        prepared_fields = {item.name for item in fields(PreparedMemoryObserveParticipant)}
        self.assertEqual(prepared_fields & forbidden, set())
        handler_field = next(
            item for item in fields(PreparedMemoryObserveParticipant) if item.name == "handler"
        )
        self.assertFalse(handler_field.repr)
        self.assertFalse(handler_field.compare)

        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            prepared = _prepare_observe_participant(
                fixture,
                _observe_selection(fixture, provider_number=1, ordinal=1),
            )
            self.assertNotIn("handler", repr(prepared))
            self.assertNotIn("provider call sentinel", repr(prepared))
            self.assertFalse(hasattr(prepared, "__dict__"))
            self.assertEqual(_total_calls(fixture), 0)


if __name__ == "__main__":
    unittest.main()

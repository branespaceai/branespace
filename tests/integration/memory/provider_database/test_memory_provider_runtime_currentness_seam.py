from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

import branespace.app.services.memory.operation_coordination.plans.currentness as plans_currentness_1
import branespace.app.services.memory.operation_coordination.plans.preparation as plans_preparation_2
from branespace.app.services.extensions.runtime import mount_plugin_runtime
from branespace.app.services.memory.operation_coordination.plans.models import (
    MemoryOperationPlanError,
)
from branespace.app.services.memory.provider_databases import queries
from branespace.app.services.memory.provider_databases.queries import (
    MemoryProviderDatabaseFacetUnavailable,
)
from tests.support.memory.operations.operation_plans import (
    CALLER_PLUGIN_ID,
    _activation,
    _provider_id,
    _recall_selection,
    _total_calls,
)
from tests.support.memory.profiles.profile_routes import (
    _build_model_only_caller_fixture,
    _profile_route_and_provider,
    _recall_contract_identity,
)


class _HostileUnrelatedRouteEntry:
    def __getattribute__(self, _name: str) -> Any:
        raise AssertionError("hostile unrelated runtime noise was not ignored")


class _HostileUnrelatedIdentifier:
    def __eq__(self, _other: object) -> bool:
        raise AssertionError("wrong-type unrelated identifier equality was invoked")


class _LoggedStaticIdentityNoise:
    provider_id = ""
    provider_plugin_id = ""
    capability_name = ""

    def __init__(self, calls: list[str]) -> None:
        object.__setattr__(self, "_calls", calls)

    def __getattribute__(self, field_name: str) -> Any:
        calls = object.__getattribute__(self, "_calls")
        calls.append(field_name)
        return "ai.branespace.fixture.dynamic_noise"


class MemoryProviderRuntimeCurrentnessSeamTests(unittest.TestCase):
    def test_cross_provider_route_seal_substitution_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_model_only_caller_fixture(Path(tmpdir))
            currentness = []
            for provider_number in (1, 2):
                source, evidence = _profile_route_and_provider(
                    fixture,
                    capability_name="memory.recall",
                    contract_identity=_recall_contract_identity(),
                    provider_id=_provider_id(provider_number, "recall"),
                )
                currentness.append(
                    plans_currentness_1._capture_memory_provider_runtime_currentness(
                        home=fixture.app_home,
                        plugin_source_roots=(fixture.source_root,),
                        runtime_snapshot=fixture.runtime,
                        source=source,
                        evidence=evidence,
                    )
                )

            substituted = replace(
                currentness[0],
                _runtime_route=currentness[1]._runtime_route,
            )
            with self.assertRaises(MemoryOperationPlanError):
                plans_currentness_1._revalidate_memory_provider_runtime_currentness(
                    runtime_snapshot=fixture.runtime,
                    currentness=substituted,
                )

            self.assertEqual(_total_calls(fixture), 0)

    def test_profile_helpers_reject_home_or_source_root_substitution(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            fixture = _build_model_only_caller_fixture(root / "selected")
            unrelated = _build_model_only_caller_fixture(root / "unrelated")
            selection = _recall_selection(fixture, provider_number=1, ordinal=0)
            source, evidence = _profile_route_and_provider(
                fixture,
                capability_name="memory.recall",
                contract_identity=_recall_contract_identity(),
                provider_id=selection.provider_id,
            )
            currentness = plans_currentness_1._capture_memory_provider_runtime_currentness(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                runtime_snapshot=fixture.runtime,
                source=source,
                evidence=evidence,
            )
            caller_activation = _activation(fixture, CALLER_PLUGIN_ID)

            substitutions = (
                (unrelated.app_home, (fixture.source_root,)),
                (fixture.app_home, (unrelated.source_root,)),
            )
            for home, roots in substitutions:
                with (
                    self.subTest(home=home, roots=roots),
                    self.assertRaises(MemoryOperationPlanError),
                ):
                    plans_preparation_2._prepare_memory_recall_profile_participant(
                        home=home,
                        plugin_source_roots=roots,
                        runtime_snapshot=fixture.runtime,
                        caller_activation=caller_activation,
                        provider_currentness=currentness,
                        retention_currentness=None,
                        selection=selection,
                        sealed_embedding_binding=None,
                    )

            self.assertEqual(_total_calls(fixture), 0)
            self.assertEqual(_total_calls(unrelated), 0)

    def test_profile_database_rejects_currentness_host_substitution_before_lifecycle(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            fixture = _build_model_only_caller_fixture(root / "selected")
            unrelated = _build_model_only_caller_fixture(root / "unrelated")
            source, evidence = _profile_route_and_provider(
                fixture,
                capability_name="memory.recall",
                contract_identity=_recall_contract_identity(),
                provider_id=_provider_id(1, "recall"),
            )
            currentness = plans_currentness_1._capture_memory_provider_runtime_currentness(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                runtime_snapshot=fixture.runtime,
                source=source,
                evidence=evidence,
            )
            caller_activation = _activation(fixture, CALLER_PLUGIN_ID)
            digest = "sha256:" + ("d" * 64)
            substitutions = (
                (unrelated.app_home, (fixture.source_root,)),
                (fixture.app_home, (unrelated.source_root,)),
            )
            for home, roots in substitutions:
                mounted = mount_plugin_runtime(
                    home=home,
                    loading_result=fixture.runtime,
                    source_roots=roots,
                )
                with (
                    self.subTest(home=home, roots=roots),
                    patch.object(
                        queries,
                        "lifecycle_records_for_home",
                        side_effect=AssertionError("host substitution reached lifecycle"),
                    ) as lifecycle,
                    patch.object(
                        queries,
                        "activation_statuses_for_home",
                        side_effect=AssertionError("host substitution reached activation"),
                    ) as activation,
                    self.assertRaises(MemoryProviderDatabaseFacetUnavailable),
                ):
                    queries._prepare_memory_profile_active_generation_pin_database(
                        home=home,
                        plugin_source_roots=roots,
                        mounted_runtime=mounted,
                        caller_plugin_id=CALLER_PLUGIN_ID,
                        caller_activated_manifest_digest=caller_activation.manifest_digest,
                        provider_currentness=currentness,
                        participant_ordinal=0,
                        participant_required=True,
                        memory_scope_digest=digest,
                        recipient_digest=digest,
                        downstream_flow_digest=digest,
                        policy_digest=digest,
                        limits_digest=digest,
                        operation_nonce="61339dcf-5944-428d-88ba-39777613497e",
                    )
                lifecycle.assert_not_called()
                activation.assert_not_called()

    def test_selected_load_result_requires_the_exact_outer_sidecar_object(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_model_only_caller_fixture(Path(tmpdir))
            source, evidence = _profile_route_and_provider(
                fixture,
                capability_name="memory.recall",
                contract_identity=_recall_contract_identity(),
                provider_id=_provider_id(1, "recall"),
            )
            selected_sidecar = next(
                sidecar
                for sidecar in fixture.runtime.provider_contract_sidecars
                if sidecar.provider_id == evidence.provider.provider_id
                and sidecar.capability_name == evidence.provider.capability_name
                and sidecar.contract_digest == evidence.provider_contract.contract_digest
            )
            selected_load_result = next(
                result
                for result in fixture.runtime.plugin_results
                if result.plugin_id == evidence.provider.provider_plugin_id
            )
            equal_copy = replace(selected_sidecar)
            self.assertEqual(equal_copy, selected_sidecar)
            self.assertIsNot(equal_copy, selected_sidecar)
            altered_load_result = replace(
                selected_load_result,
                provider_contract_sidecars=tuple(
                    equal_copy if sidecar is selected_sidecar else sidecar
                    for sidecar in selected_load_result.provider_contract_sidecars
                ),
            )
            altered_runtime = replace(
                fixture.runtime,
                plugin_results=tuple(
                    altered_load_result if result is selected_load_result else result
                    for result in fixture.runtime.plugin_results
                ),
            )

            with self.assertRaises(MemoryOperationPlanError):
                plans_currentness_1._capture_memory_provider_runtime_currentness(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.source_root,),
                    runtime_snapshot=altered_runtime,
                    source=source,
                    evidence=evidence,
                )

            self.assertEqual(_total_calls(fixture), 0)

    def test_wrong_type_exact_static_identity_fails_without_dynamic_access(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_model_only_caller_fixture(Path(tmpdir))
            source, evidence = _profile_route_and_provider(
                fixture,
                capability_name="memory.recall",
                contract_identity=_recall_contract_identity(),
                provider_id=_provider_id(1, "recall"),
            )
            calls: list[str] = []
            wrong_type = _LoggedStaticIdentityNoise(calls)
            type(wrong_type).provider_id = evidence.provider.provider_id
            type(wrong_type).provider_plugin_id = evidence.provider.provider_plugin_id
            type(wrong_type).capability_name = evidence.provider.capability_name
            noisy_runtime = replace(
                fixture.runtime,
                provider_handlers=(wrong_type, *fixture.runtime.provider_handlers),
            )

            with self.assertRaises(MemoryOperationPlanError):
                plans_currentness_1._capture_memory_provider_runtime_currentness(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.source_root,),
                    runtime_snapshot=noisy_runtime,
                    source=source,
                    evidence=evidence,
                )

            self.assertEqual(calls, [])
            self.assertEqual(_total_calls(fixture), 0)

    def test_hostile_unrelated_runtime_noise_is_ignored_without_callbacks(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_model_only_caller_fixture(Path(tmpdir))
            source, evidence = _profile_route_and_provider(
                fixture,
                capability_name="memory.recall",
                contract_identity=_recall_contract_identity(),
                provider_id=_provider_id(1, "recall"),
            )
            selected_load_result = next(
                result
                for result in fixture.runtime.plugin_results
                if result.plugin_id == evidence.provider.provider_plugin_id
            )
            hostile = _HostileUnrelatedRouteEntry()
            noisy_load_result = replace(
                selected_load_result,
                provider_contract_sidecars=(
                    hostile,
                    *selected_load_result.provider_contract_sidecars,
                ),
            )
            noisy_runtime = replace(
                fixture.runtime,
                activated_manifest_digests=(
                    hostile,
                    *fixture.runtime.activated_manifest_digests,
                ),
                provider_contract_sidecars=(
                    hostile,
                    *fixture.runtime.provider_contract_sidecars,
                ),
                provider_handlers=(hostile, *fixture.runtime.provider_handlers),
                plugin_results=tuple(
                    noisy_load_result if result is selected_load_result else result
                    for result in (hostile, *fixture.runtime.plugin_results)
                ),
            )

            currentness = plans_currentness_1._capture_memory_provider_runtime_currentness(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                runtime_snapshot=noisy_runtime,
                source=source,
                evidence=evidence,
            )
            plans_currentness_1._revalidate_memory_provider_runtime_currentness(
                runtime_snapshot=noisy_runtime,
                currentness=currentness,
            )

            self.assertEqual(_total_calls(fixture), 0)
            self.assertFalse((Path(tmpdir) / "model-only-caller-provider-calls.log").exists())

    def test_wrong_type_unrelated_load_result_ids_are_ignored_without_equality(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_model_only_caller_fixture(Path(tmpdir))
            source, evidence = _profile_route_and_provider(
                fixture,
                capability_name="memory.recall",
                contract_identity=_recall_contract_identity(),
                provider_id=_provider_id(1, "recall"),
            )
            selected_load_result = next(
                result
                for result in fixture.runtime.plugin_results
                if result.plugin_id == evidence.provider.provider_plugin_id
            )
            hostile = _HostileUnrelatedIdentifier()
            noisy_load_result = replace(
                selected_load_result,
                provider_ids=(hostile, *selected_load_result.provider_ids),
                provider_handler_ids=(hostile, *selected_load_result.provider_handler_ids),
            )
            noisy_runtime = replace(
                fixture.runtime,
                plugin_results=tuple(
                    noisy_load_result if result is selected_load_result else result
                    for result in fixture.runtime.plugin_results
                ),
            )

            currentness = plans_currentness_1._capture_memory_provider_runtime_currentness(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                runtime_snapshot=noisy_runtime,
                source=source,
                evidence=evidence,
            )
            plans_currentness_1._revalidate_memory_provider_runtime_currentness(
                runtime_snapshot=noisy_runtime,
                currentness=currentness,
            )

            self.assertEqual(_total_calls(fixture), 0)


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import inspect
import json
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractReferenceDirection,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrantStatus,
)
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)
from tests.system.agents.runs.dynamic_callbacks.controller import (
    DynamicAgentCallbackController,
    DynamicAgentCallbackResult,
    DynamicAgentCallbackUnavailable,
    DynamicAgentProofContext,
    _revoked_host_callback,
)
from tests.system.agents.runs.dynamic_callbacks.operation import (
    DynamicAgentOperationPreparationDenied,
    dynamic_agent_operation_binding_digest,
    grant_dynamic_agent_operation_authorities,
    prepare_fixture_operation,
    revalidate_dynamic_agent_operation,
    revalidate_dynamic_agent_operation_authorities,
    revoke_dynamic_agent_operation_authority,
)
from tests.system.agents.runs.dynamic_callbacks.preparation_fixture import (
    build_dynamic_agent_preparation_fixture,
    build_granted_dynamic_agent_fixture,
)
from tests.system.agents.runs.dynamic_callbacks.proof import (
    invoke_dynamic_agent_callback_proof,
)
from tests.system.agents.runs.dynamic_callbacks.restart_inspection import (
    DynamicAgentCallbackProofAssertions,
)


def callback_result(
    callback_ordinal: int,
    *,
    fatal: bool = False,
) -> DynamicAgentCallbackResult:
    return DynamicAgentCallbackResult(
        callback_ordinal=callback_ordinal,
        value={"accepted": callback_ordinal},
        fatal=fatal,
    )


class DynamicAgentCallbackControllerTests(unittest.TestCase):
    def test_zero_callbacks_freezes_empty_snapshot(self) -> None:
        controller = DynamicAgentCallbackController(
            lambda callback_ordinal, _payload: callback_result(callback_ordinal)
        )
        snapshot = controller.freeze_and_revoke()
        self.assertEqual(snapshot.callback_attempt_count, 0)
        self.assertEqual(snapshot.callback_completed_count, 0)
        self.assertFalse(snapshot.poisoned)
        self.assertEqual(snapshot.results, ())

    def test_one_and_two_sequential_callbacks_complete_on_owner_thread(self) -> None:
        for callback_count in (1, 2):
            with self.subTest(callback_count=callback_count):
                self._assert_sequential_callbacks(callback_count)

    def _assert_sequential_callbacks(self, callback_count: int) -> None:
        observed: list[tuple[int, object]] = []

        def host_callback(
            callback_ordinal: int,
            payload: object,
        ) -> DynamicAgentCallbackResult:
            observed.append((callback_ordinal, payload))
            return callback_result(callback_ordinal)

        controller = DynamicAgentCallbackController(host_callback)
        returned = [controller.invoke({"call": index}) for index in range(callback_count)]
        snapshot = controller.freeze_and_revoke()
        self.assertEqual(
            observed,
            [(index + 1, {"call": index}) for index in range(callback_count)],
        )
        self.assertEqual(
            [result.callback_ordinal for result in returned],
            list(range(1, callback_count + 1)),
        )
        self.assertEqual(snapshot.callback_attempt_count, callback_count)
        self.assertEqual(snapshot.callback_completed_count, callback_count)
        self.assertFalse(snapshot.poisoned)
        self.assertEqual(snapshot.results, tuple(returned))

    def test_one_thousand_sequential_callbacks_have_no_cardinality_failure(self) -> None:
        controller = DynamicAgentCallbackController(
            lambda callback_ordinal, _payload: callback_result(callback_ordinal)
        )
        results = [controller.invoke(None) for _ in range(1_000)]
        snapshot = controller.freeze_and_revoke()

        self.assertEqual(
            [result.callback_ordinal for result in results],
            list(range(1, 1_001)),
        )
        self.assertEqual(snapshot.callback_attempt_count, 1_000)
        self.assertEqual(snapshot.callback_completed_count, 1_000)
        self.assertFalse(snapshot.poisoned)

    def test_constructor_and_state_have_no_resource_policy_concepts(self) -> None:
        parameters = tuple(inspect.signature(DynamicAgentCallbackController).parameters)
        self.assertEqual(parameters, ("host_callback",))

        state_names = {name.removeprefix("_") for name in DynamicAgentCallbackController.__slots__}
        forbidden = {
            "max_moves",
            "move_limit",
            "tokens",
            "token_budget",
            "cost",
            "cost_budget",
            "time",
            "time_budget",
            "time_budget_ms",
            "timeout",
            "timeout_ms",
            "deadline",
            "remaining_budget",
        }

        self.assertTrue(state_names.isdisjoint(forbidden), state_names & forbidden)

    def test_cross_thread_attempt_poisons_and_revokes_without_host_work(self) -> None:
        host_calls = 0

        def host_callback(
            callback_ordinal: int,
            _payload: object,
        ) -> DynamicAgentCallbackResult:
            nonlocal host_calls
            host_calls += 1
            return callback_result(callback_ordinal)

        controller = DynamicAgentCallbackController(host_callback)
        errors: list[BaseException] = []

        def invoke_from_foreign_thread() -> None:
            try:
                controller.invoke(None)
            except BaseException as exc:
                errors.append(exc)

        thread = threading.Thread(target=invoke_from_foreign_thread)
        thread.start()
        thread.join()

        with self.assertRaises(DynamicAgentCallbackUnavailable):
            controller.invoke(None)
        snapshot = controller.freeze_and_revoke()

        self.assertEqual(host_calls, 0)
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], DynamicAgentCallbackUnavailable)
        self.assertEqual(snapshot.callback_attempt_count, 0)
        self.assertEqual(snapshot.callback_completed_count, 0)
        self.assertTrue(snapshot.poisoned)

    def test_reentrant_attempt_poisons_and_revokes_outer_callback(self) -> None:
        controller: DynamicAgentCallbackController
        host_calls = 0

        def host_callback(
            callback_ordinal: int,
            _payload: object,
        ) -> DynamicAgentCallbackResult:
            nonlocal host_calls
            host_calls += 1
            with self.assertRaises(DynamicAgentCallbackUnavailable):
                controller.invoke({"reentrant": True})
            return callback_result(callback_ordinal)

        controller = DynamicAgentCallbackController(host_callback)

        with self.assertRaises(DynamicAgentCallbackUnavailable):
            controller.invoke(None)
        snapshot = controller.freeze_and_revoke()

        self.assertEqual(host_calls, 1)
        self.assertEqual(snapshot.callback_attempt_count, 1)
        self.assertEqual(snapshot.callback_completed_count, 0)
        self.assertTrue(snapshot.poisoned)

    def test_invalid_host_result_poisons_and_revokes(self) -> None:
        host_calls = 0

        def invalid_host_callback(_callback_ordinal: int, _payload: object) -> object:
            nonlocal host_calls
            host_calls += 1
            return object()

        controller = DynamicAgentCallbackController(invalid_host_callback)

        with self.assertRaises(DynamicAgentCallbackUnavailable):
            controller.invoke(None)
        with self.assertRaises(DynamicAgentCallbackUnavailable):
            controller.invoke(None)
        snapshot = controller.freeze_and_revoke()

        self.assertEqual(host_calls, 1)
        self.assertEqual(snapshot.callback_attempt_count, 1)
        self.assertEqual(snapshot.callback_completed_count, 0)
        self.assertTrue(snapshot.poisoned)
        self.assertEqual(snapshot.results, ())

    def test_fatal_child_result_completes_once_then_prevents_later_callbacks(self) -> None:
        host_calls = 0

        def fatal_host_callback(
            callback_ordinal: int,
            _payload: object,
        ) -> DynamicAgentCallbackResult:
            nonlocal host_calls
            host_calls += 1
            return callback_result(callback_ordinal, fatal=True)

        controller = DynamicAgentCallbackController(fatal_host_callback)

        fatal_result = controller.invoke(None)
        with self.assertRaises(DynamicAgentCallbackUnavailable):
            controller.invoke(None)
        snapshot = controller.freeze_and_revoke()

        self.assertTrue(fatal_result.fatal)
        self.assertEqual(host_calls, 1)
        self.assertEqual(snapshot.callback_attempt_count, 1)
        self.assertEqual(snapshot.callback_completed_count, 1)
        self.assertTrue(snapshot.poisoned)
        self.assertEqual(snapshot.results, (fatal_result,))

    def test_freeze_is_idempotent_and_retained_handle_is_denial_only(self) -> None:
        host_calls = 0

        def host_callback(
            callback_ordinal: int,
            _payload: object,
        ) -> DynamicAgentCallbackResult:
            nonlocal host_calls
            host_calls += 1
            return callback_result(callback_ordinal)

        controller = DynamicAgentCallbackController(host_callback)
        result = controller.invoke(None)
        before = controller.freeze_and_revoke()

        with self.assertRaises(DynamicAgentCallbackUnavailable):
            controller.invoke({"retained": True})
        after = controller.freeze_and_revoke()

        self.assertIs(before, after)
        self.assertEqual(host_calls, 1)
        self.assertEqual(after.callback_attempt_count, 1)
        self.assertEqual(after.callback_completed_count, 1)
        self.assertFalse(after.poisoned)
        self.assertEqual(after.results, (result,))

    def test_handler_interruption_revokes_retained_callback(self) -> None:
        retained: list[DynamicAgentProofContext] = []
        interruption = KeyboardInterrupt()

        def interrupt(_request: object, context: DynamicAgentProofContext) -> None:
            retained.append(context)
            raise interruption

        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_granted_dynamic_agent_fixture(Path(tmpdir))
            with self.assertRaises(KeyboardInterrupt) as caught:
                invoke_dynamic_agent_callback_proof(fixture, agent_handler=interrupt)

            self.assertIs(caught.exception, interruption)
            self.assertEqual(len(retained), 1)
            controller = retained[0]._controller
            self.assertFalse(controller._active)
            self.assertIs(controller._host_callback, _revoked_host_callback)
            self.assertIsNotNone(controller._frozen_snapshot)
            self.assertEqual(controller._attempt_count, 0)


class DynamicAgentOperationPreparationTests(DynamicAgentCallbackProofAssertions, unittest.TestCase):
    def test_prepares_exact_selected_intersection_with_two_active_providers(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_dynamic_agent_preparation_fixture(Path(tmpdir))
            grant_dynamic_agent_operation_authorities(fixture)

            prepared = prepare_fixture_operation(fixture)

            active_model_providers = fixture.runtime_snapshot.active_capabilities.descriptors_for(
                "model.infer"
            )
            self.assertEqual(len(active_model_providers), 2)
            self.assertEqual(
                prepared.provider_descriptor.provider_id,
                fixture.model_provider_id,
            )
            self.assertEqual(
                prepared.provider_handler.provider_id,
                fixture.model_provider_id,
            )
            self.assertEqual(
                prepared.provider_authority.provider_id,
                fixture.model_provider_id,
            )
            self.assertEqual(
                prepared.contract_package.contract_digest,
                prepared.selection.contract_digest,
            )
            self.assertIs(
                prepared.agent_contract_reference.direction,
                CapabilityContractReferenceDirection.REQUIRES,
            )
            self.assertIs(
                prepared.provider_contract_reference.direction,
                CapabilityContractReferenceDirection.PROVIDES,
            )
            self.assertTrue(prepared.agent_contract_reference.reference_resolved)
            self.assertTrue(prepared.provider_contract_reference.reference_resolved)
            self.assertEqual(
                prepared.provider_sidecar.runtime_artifact_revision,
                prepared.provider_activation.runtime_artifact_revision,
            )
            self.assertEqual(
                prepared.provider_sidecar.activated_manifest_digest,
                prepared.provider_activation.manifest_digest,
            )
            self.assertEqual(
                prepared.authority_snapshot.caller_operation.status,
                ScopedPermissionGrantStatus.ACTIVE,
            )
            self.assertEqual(
                prepared.authority_snapshot.agent_model.status,
                ScopedPermissionGrantStatus.ACTIVE,
            )

            discovery = discover_source_plugins((fixture.source_root,))
            self.assertGreaterEqual(len(discovery.errors), 1)
            unscoped_catalog = DeclaredCapabilityContractCatalog.from_source_records(
                discovery.records
            )
            self.assertFalse(unscoped_catalog.all_references_resolved())
            self.assert_no_lifecycle_rows(fixture.app_home)

    def test_caller_scope_and_grant_snapshot_contain_no_resource_policy(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_dynamic_agent_preparation_fixture(Path(tmpdir))
            requirements = grant_dynamic_agent_operation_authorities(fixture)
            prepared = prepare_fixture_operation(fixture)

            self.assertEqual(
                set(requirements.caller_operation_scope),
                {
                    "schema_version",
                    "binding_digest",
                    "caller_plugin_id",
                    "agent_plugin_id",
                    "model_provider_id",
                    "model_provider_plugin_id",
                    "model_id",
                },
            )
            self.assertEqual(len(prepared.authority_snapshot.records), 2)
            names = {field_name for field_name in prepared.selection.__dataclass_fields__} | set(
                requirements.caller_operation_scope
            )
            forbidden_terms = (
                "max_moves",
                "move_limit",
                "token",
                "cost",
                "time_budget",
                "timeout",
                "deadline",
                "remaining_budget",
            )
            self.assertFalse(
                any(term in name for name in names for term in forbidden_terms),
                names,
            )

    def test_each_selected_identity_changes_the_private_binding_digest(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_dynamic_agent_preparation_fixture(Path(tmpdir))
            grant_dynamic_agent_operation_authorities(fixture)
            selection = prepare_fixture_operation(fixture).selection
            original = dynamic_agent_operation_binding_digest(selection)

            changed_selections = (
                replace(selection, caller_plugin_id="tests.dynamic_agent_callback.other_caller"),
                replace(selection, agent_plugin_id="tests.dynamic_agent_callback.other_agent"),
                replace(
                    selection,
                    model_provider_id="tests.dynamic_agent_callback.other_provider.default",
                ),
                replace(
                    selection,
                    model_provider_plugin_id="tests.dynamic_agent_callback.other_provider",
                ),
                replace(selection, model_id="tests.dynamic_agent_callback.other_model"),
            )

            self.assertTrue(
                all(
                    dynamic_agent_operation_binding_digest(changed) != original
                    for changed in changed_selections
                )
            )

    def test_missing_or_revoked_exact_grant_denies_before_lifecycle(self) -> None:
        for revoked_grant in (None, "caller", "model"):
            with self.subTest(revoked_grant=revoked_grant), tempfile.TemporaryDirectory() as tmpdir:
                fixture = build_dynamic_agent_preparation_fixture(Path(tmpdir))
                requirements = None
                if revoked_grant is not None:
                    requirements = grant_dynamic_agent_operation_authorities(fixture)
                    selected_grant = (
                        requirements.caller_operation_grant
                        if revoked_grant == "caller"
                        else requirements.agent_model_grant
                    )
                    revoke_dynamic_agent_operation_authority(
                        app_home=fixture.app_home,
                        grant=selected_grant,
                    )

                with self.assertRaises(DynamicAgentOperationPreparationDenied):
                    prepare_fixture_operation(fixture)

                self.assert_no_lifecycle_rows(fixture.app_home)

    def test_missing_duplicate_or_mismatched_runtime_evidence_denies(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_dynamic_agent_preparation_fixture(Path(tmpdir))
            grant_dynamic_agent_operation_authorities(fixture)
            runtime = fixture.runtime_snapshot
            selected_sidecar = next(
                sidecar
                for sidecar in runtime.provider_contract_sidecars
                if sidecar.provider_id == fixture.model_provider_id
            )
            selected_handler = next(
                handler
                for handler in runtime.provider_handlers
                if handler.provider_id == fixture.model_provider_id
            )
            selected_authority = next(
                authority
                for authority in runtime.model_inference_authorities
                if authority.provider_id == fixture.model_provider_id
            )
            selected_activation = next(
                activation
                for activation in runtime.activated_manifest_digests
                if activation.plugin_id == fixture.model_provider_plugin_id
            )
            runtime_variants = (
                replace(
                    runtime,
                    provider_contract_sidecars=tuple(
                        sidecar
                        for sidecar in runtime.provider_contract_sidecars
                        if sidecar.provider_id != fixture.model_provider_id
                    ),
                ),
                replace(
                    runtime,
                    provider_contract_sidecars=(
                        *runtime.provider_contract_sidecars,
                        selected_sidecar,
                    ),
                ),
                replace(
                    runtime,
                    provider_contract_sidecars=tuple(
                        replace(sidecar, contract_digest="sha256:" + ("e" * 64))
                        if sidecar.provider_id == fixture.model_provider_id
                        else sidecar
                        for sidecar in runtime.provider_contract_sidecars
                    ),
                ),
                replace(
                    runtime,
                    provider_handlers=tuple(
                        handler
                        for handler in runtime.provider_handlers
                        if handler.provider_id != fixture.model_provider_id
                    ),
                ),
                replace(
                    runtime,
                    provider_handlers=(*runtime.provider_handlers, selected_handler),
                ),
                replace(
                    runtime,
                    model_inference_authorities=tuple(
                        authority
                        for authority in runtime.model_inference_authorities
                        if authority.provider_id != fixture.model_provider_id
                    ),
                ),
                replace(
                    runtime,
                    model_inference_authorities=(
                        *runtime.model_inference_authorities,
                        selected_authority,
                    ),
                ),
                replace(
                    runtime,
                    activated_manifest_digests=tuple(
                        activation
                        for activation in runtime.activated_manifest_digests
                        if activation.plugin_id != fixture.model_provider_plugin_id
                    ),
                ),
                replace(
                    runtime,
                    activated_manifest_digests=tuple(
                        replace(
                            activation,
                            runtime_artifact_revision="sha256:" + ("d" * 64),
                        )
                        if activation == selected_activation
                        else activation
                        for activation in runtime.activated_manifest_digests
                    ),
                ),
            )

            for runtime_variant in runtime_variants:
                with self.subTest(runtime_variant=runtime_variant):
                    with self.assertRaises(DynamicAgentOperationPreparationDenied):
                        prepare_fixture_operation(
                            fixture,
                            runtime_snapshot=runtime_variant,
                        )
                    self.assert_no_lifecycle_rows(fixture.app_home)

    def test_missing_conflicting_or_stale_selected_source_denies(self) -> None:
        for mutation in ("missing", "conflicting", "stale_contract"):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as tmpdir:
                fixture = build_dynamic_agent_preparation_fixture(Path(tmpdir))
                grant_dynamic_agent_operation_authorities(fixture)
                manifest_path = fixture.model_provider_manifest_path
                original_text = manifest_path.read_text(encoding="utf-8")
                if mutation == "missing":
                    manifest_path.unlink()
                elif mutation == "conflicting":
                    duplicate_dir = fixture.source_root / "selected_provider_duplicate"
                    duplicate_dir.mkdir()
                    (duplicate_dir / "plugin.json").write_text(
                        original_text,
                        encoding="utf-8",
                    )
                else:
                    payload = json.loads(original_text)
                    payload["capabilities"]["provides"][0]["contract_references"][0][
                        "contract_digest"
                    ] = "sha256:" + ("c" * 64)
                    manifest_path.write_text(
                        json.dumps(payload, indent=2) + "\n",
                        encoding="utf-8",
                    )

                with self.assertRaises(DynamicAgentOperationPreparationDenied):
                    prepare_fixture_operation(fixture)
                self.assert_no_lifecycle_rows(fixture.app_home)

    def test_sealed_preparation_survives_source_mutation_but_fresh_prep_detects_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_dynamic_agent_preparation_fixture(Path(tmpdir))
            grant_dynamic_agent_operation_authorities(fixture)
            prepared = prepare_fixture_operation(fixture)
            original_manifest_digest = prepared.provider_activation.manifest_digest

            manifest_path = fixture.model_provider_manifest_path
            payload = json.loads(manifest_path.read_text(encoding="utf-8"))
            payload["version"] = "0.1.1"
            manifest_path.write_text(
                json.dumps(payload, indent=2) + "\n",
                encoding="utf-8",
            )

            revalidated = revalidate_dynamic_agent_operation_authorities(
                app_home=fixture.app_home,
                prepared=prepared,
            )

            self.assertEqual(revalidated.records, prepared.authority_snapshot.records)
            self.assertEqual(prepared.provider_activation.manifest_digest, original_manifest_digest)
            with self.assertRaises(DynamicAgentOperationPreparationDenied):
                prepare_fixture_operation(fixture)
            self.assert_no_lifecycle_rows(fixture.app_home)

    def test_sealed_contract_and_runtime_member_drift_is_denied(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_dynamic_agent_preparation_fixture(Path(tmpdir))
            grant_dynamic_agent_operation_authorities(fixture)
            prepared = prepare_fixture_operation(fixture)
            variants = (
                replace(
                    prepared,
                    contract_package=replace(
                        prepared.contract_package,
                        capability_name="tests.wrong.capability",
                    ),
                ),
                replace(
                    prepared,
                    contract_package=replace(
                        prepared.contract_package,
                        semantic_profile_document="mutated sealed profile",
                    ),
                ),
                replace(
                    prepared,
                    agent_contract_reference=replace(
                        prepared.agent_contract_reference,
                        declared_contract_digest="sha256:" + ("e" * 64),
                    ),
                ),
                replace(
                    prepared,
                    provider_contract_reference=replace(
                        prepared.provider_contract_reference,
                        contract_id="tests.wrong.contract.v1",
                    ),
                ),
                replace(
                    prepared,
                    provider_sidecar=replace(
                        prepared.provider_sidecar,
                        contract_digest="sha256:" + ("d" * 64),
                    ),
                ),
                replace(
                    prepared,
                    provider_descriptor=replace(
                        prepared.provider_descriptor,
                        capability_name="tests.wrong.capability",
                    ),
                ),
            )

            for variant in variants:
                with (
                    self.subTest(variant=variant),
                    self.assertRaises(DynamicAgentOperationPreparationDenied),
                ):
                    revalidate_dynamic_agent_operation(
                        app_home=fixture.app_home,
                        prepared=variant,
                    )
            self.assert_no_lifecycle_rows(fixture.app_home)


if __name__ == "__main__":
    unittest.main()

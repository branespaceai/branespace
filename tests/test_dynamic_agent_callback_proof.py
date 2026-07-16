from __future__ import annotations

import inspect
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import closing, suppress
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.plugin_sources import discover_source_plugins
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.runtime.store import SQLiteRuntimeStore
from branespace.kernel.domain.capability_contracts import CapabilityContractReferenceDirection
from branespace.kernel.domain.scoped_permissions import ScopedPermissionGrantStatus
from branespace.kernel.services.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)
from tests.dynamic_agent_callback_proof import (
    PROOF_COMPLETION_EVENT_TYPE,
    PROOF_FAILURE_EVENT_TYPE,
    PROOF_INTENT_EVENT_TYPE,
    DynamicAgentCallbackController,
    DynamicAgentCallbackResult,
    DynamicAgentCallbackUnavailable,
    DynamicAgentOperationPreparationDenied,
    DynamicAgentProofContext,
    DynamicAgentProofInvocationResult,
    build_dynamic_agent_preparation_fixture,
    dynamic_agent_operation_binding_digest,
    grant_dynamic_agent_operation_authorities,
    invoke_dynamic_agent_callback_proof,
    prepare_fixture_operation,
    revalidate_dynamic_agent_operation,
    revalidate_dynamic_agent_operation_authorities,
    revoke_dynamic_agent_operation_authority,
)
from tests.dynamic_agent_callback_restart_probe import (
    DynamicAgentCallbackInspectionError,
    inspect_database,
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


class DynamicAgentOperationPreparationTests(unittest.TestCase):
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
            self.assert_no_proof_lifecycle(fixture.app_home)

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

                self.assert_no_proof_lifecycle(fixture.app_home)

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
                    self.assert_no_proof_lifecycle(fixture.app_home)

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
                self.assert_no_proof_lifecycle(fixture.app_home)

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
            self.assert_no_proof_lifecycle(fixture.app_home)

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
            self.assert_no_proof_lifecycle(fixture.app_home)

    def assert_no_proof_lifecycle(self, app_home: Path) -> None:
        with closing(connect_database(database_path(app_home))) as connection:
            for table_name in ("jobs", "runs", "moves", "relations"):
                count = connection.execute(f"SELECT COUNT(*) FROM {table_name}").fetchone()[0]
                self.assertEqual(count, 0, table_name)
            proof_event_count = connection.execute(
                "SELECT COUNT(*) FROM events WHERE event_type LIKE 'tests.dynamic_agent_callback.%'"
            ).fetchone()[0]
            self.assertEqual(proof_event_count, 0)


def proof_model_request(text: str) -> dict[str, object]:
    return {
        "schema_version": 1,
        "input": [{"type": "text", "text": text}],
    }


class DynamicAgentCallbackLifecycleProofTests(unittest.TestCase):
    def test_zero_one_two_and_seventeen_callbacks_form_exact_completed_prefixes(self) -> None:
        for callback_count in (0, 1, 2, 17):
            with (
                self.subTest(callback_count=callback_count),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                provider_calls: list[object] = []

                def model_handler(
                    payload: object,
                    provider_calls: list[object] = provider_calls,
                ) -> object:
                    provider_calls.append(payload)
                    return {
                        "schema_version": 1,
                        "output": [
                            {
                                "type": "text",
                                "text": f"transient-reply-{len(provider_calls)}",
                            }
                        ],
                        "stop_reason": "complete",
                        "usage": {},
                    }

                fixture = build_dynamic_agent_preparation_fixture(
                    Path(tmpdir),
                    model_handler=model_handler,
                )
                grant_dynamic_agent_operation_authorities(fixture)
                child_results: list[object] = []

                def agent_handler(
                    _request: object,
                    context: DynamicAgentProofContext,
                    callback_count: int = callback_count,
                    child_results: list[object] = child_results,
                ) -> object:
                    invoke = context.invoke_bound_model_inference
                    for ordinal in range(1, callback_count + 1):
                        child_results.append(
                            invoke(proof_model_request(f"transient-request-{ordinal}"))
                        )
                    return {"status": "completed"}

                result = invoke_dynamic_agent_callback_proof(
                    fixture,
                    agent_handler=agent_handler,
                )
                inspection = self.inspect_result(result)

                self.assertEqual(result.invocation_state, "completed")
                self.assertEqual(result.completed_move_count, callback_count)
                self.assertEqual(len(result.move_ids), callback_count)
                self.assertEqual(len(provider_calls), callback_count)
                self.assertEqual(len(child_results), callback_count)
                self.assertEqual(inspection["job"]["state"], "completed")
                self.assertEqual(inspection["run"]["state"], "completed")
                self.assertEqual(inspection["move_count"], callback_count)
                self.assertEqual(inspection["completed_move_count"], callback_count)
                self.assertEqual(
                    [move["sequence"] for move in inspection["moves"]],
                    list(range(1, callback_count + 1)),
                )
                self.assertTrue(all(move["provenance"] is not None for move in inspection["moves"]))
                self.assertEqual(
                    inspection["closure"]["event_type"],
                    PROOF_COMPLETION_EVENT_TYPE,
                )
                self.assertEqual(
                    inspection["relevant_event_counts"][
                        "tests.dynamic_agent_callback.model_intent"
                    ],
                    callback_count,
                )

    def test_initialization_has_no_move_and_no_core_resource_policy_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_dynamic_agent_preparation_fixture(Path(tmpdir))
            grant_dynamic_agent_operation_authorities(fixture)

            result = invoke_dynamic_agent_callback_proof(
                fixture,
                agent_handler=lambda _request, _context: {"status": "completed"},
            )
            inspection = self.inspect_result(result)

            self.assertEqual(result.invocation_state, "completed")
            self.assertEqual(inspection["move_count"], 0)
            with closing(connect_database(database_path(fixture.app_home))) as connection:
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 1)
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 1)
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM moves").fetchone()[0], 0)
                payload = json.loads(
                    connection.execute(
                        "SELECT payload_json FROM jobs WHERE id = ?",
                        (result.job_id,),
                    ).fetchone()[0]
                )

            self.assertEqual(
                set(payload),
                {
                    "schema_version",
                    "caller_plugin_id",
                    "agent_plugin_id",
                    "model_provider_id",
                    "model_provider_plugin_id",
                    "model_id",
                    "binding_digest",
                    "steward_plugin_id",
                    "contract_id",
                    "contract_digest",
                    "agent_manifest_digest",
                    "model_provider_manifest_digest",
                    "model_provider_runtime_artifact_revision",
                    "provider_class",
                    "data_egress_class",
                    "connection_type_id",
                    "operation_authority_scope_schema_id",
                    "operation_authority_scope_digest",
                    "model_authority_scope_schema_id",
                    "model_authority_scope_digest",
                    "payload_persisted",
                    "response_data_persisted",
                },
            )
            forbidden = {
                "max_moves",
                "move_limit",
                "token_budget",
                "cost_budget",
                "time_budget",
                "time_budget_ms",
                "timeout",
                "timeout_ms",
                "deadline",
                "remaining_budget",
            }
            self.assertTrue(set(payload).isdisjoint(forbidden))
            self.assertTrue(
                set(inspect.signature(invoke_dynamic_agent_callback_proof).parameters).isdisjoint(
                    forbidden
                )
            )

    def test_provider_failure_and_invalid_response_terminalize_one_failed_move(self) -> None:
        for mode, terminal_event_type in (
            ("provider_failed", "kernel.model.invocation.failed"),
            ("response_invalid", "kernel.model.invocation.response_invalid"),
        ):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmpdir:
                provider_call_count = 0

                def model_handler(_payload: object, mode: str = mode) -> object:
                    nonlocal provider_call_count
                    provider_call_count += 1
                    if mode == "provider_failed":
                        raise RuntimeError("private provider detail")
                    return {}

                fixture = build_dynamic_agent_preparation_fixture(
                    Path(tmpdir),
                    model_handler=model_handler,
                )
                grant_dynamic_agent_operation_authorities(fixture)

                def agent_handler(
                    _request: object,
                    context: DynamicAgentProofContext,
                ) -> object:
                    context.invoke_bound_model_inference(
                        proof_model_request("transient provider request")
                    )
                    return {"status": "completed"}

                result = invoke_dynamic_agent_callback_proof(
                    fixture,
                    agent_handler=agent_handler,
                )
                inspection = self.inspect_result(result)

                self.assertEqual(result.invocation_state, "failed")
                self.assertEqual(result.completed_move_count, 0)
                self.assertEqual(provider_call_count, 1)
                self.assertEqual(inspection["job"]["state"], "failed")
                self.assertEqual(inspection["run"]["state"], "failed")
                self.assertEqual(inspection["active_move_state"], "failed")
                self.assertEqual(inspection["moves"][0]["state"], "failed")
                self.assertEqual(
                    inspection["moves"][0]["provenance"]["terminal_event_type"],
                    terminal_event_type,
                )
                self.assertEqual(
                    inspection["closure"]["event_type"],
                    PROOF_FAILURE_EVENT_TYPE,
                )

    def test_handler_failure_and_invalid_final_result_fail_parents_without_retry(self) -> None:
        for mode in ("handler_raised", "invalid_final_result"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmpdir:
                provider_call_count = 0

                def model_handler(_payload: object) -> object:
                    nonlocal provider_call_count
                    provider_call_count += 1
                    return {
                        "schema_version": 1,
                        "output": [{"type": "text", "text": "transient"}],
                        "stop_reason": "complete",
                        "usage": {},
                    }

                fixture = build_dynamic_agent_preparation_fixture(
                    Path(tmpdir),
                    model_handler=model_handler,
                )
                grant_dynamic_agent_operation_authorities(fixture)

                def agent_handler(
                    _request: object,
                    context: DynamicAgentProofContext,
                    mode: str = mode,
                ) -> object:
                    if mode == "handler_raised":
                        raise RuntimeError("private agent detail")
                    context.invoke_bound_model_inference(
                        proof_model_request("transient final-result request")
                    )
                    return {"status": "not-completed"}

                result = invoke_dynamic_agent_callback_proof(
                    fixture,
                    agent_handler=agent_handler,
                )
                inspection = self.inspect_result(result)

                expected_count = 0 if mode == "handler_raised" else 1
                self.assertEqual(result.invocation_state, "failed")
                self.assertEqual(result.completed_move_count, expected_count)
                self.assertEqual(provider_call_count, expected_count)
                self.assertEqual(inspection["job"]["state"], "failed")
                self.assertEqual(inspection["run"]["state"], "failed")
                self.assertEqual(inspection["move_count"], expected_count)
                self.assertEqual(
                    inspection["closure"]["event_type"],
                    PROOF_FAILURE_EVENT_TYPE,
                )

    def test_revocation_before_admission_creates_nothing_and_between_moves_preserves_prefix(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_dynamic_agent_preparation_fixture(Path(tmpdir))
            requirements = grant_dynamic_agent_operation_authorities(fixture)
            prepared = prepare_fixture_operation(fixture)
            revoke_dynamic_agent_operation_authority(
                app_home=fixture.app_home,
                grant=requirements.caller_operation_grant,
            )

            result = invoke_dynamic_agent_callback_proof(
                fixture,
                prepared=prepared,
                agent_handler=lambda _request, _context: {"status": "completed"},
            )

            self.assertEqual(result.invocation_state, "admission_denied")
            self.assertIsNone(result.job_id)
            self.assert_no_lifecycle_rows(fixture.app_home)

        with tempfile.TemporaryDirectory() as tmpdir:
            provider_call_count = 0

            def model_handler(_payload: object) -> object:
                nonlocal provider_call_count
                provider_call_count += 1
                return {
                    "schema_version": 1,
                    "output": [{"type": "text", "text": "transient"}],
                    "stop_reason": "complete",
                    "usage": {},
                }

            fixture = build_dynamic_agent_preparation_fixture(
                Path(tmpdir),
                model_handler=model_handler,
            )
            requirements = grant_dynamic_agent_operation_authorities(fixture)
            prepared = prepare_fixture_operation(fixture)

            def revoking_agent(
                _request: object,
                context: DynamicAgentProofContext,
            ) -> object:
                invoke = context.invoke_bound_model_inference
                invoke(proof_model_request("first transient request"))
                revoke_dynamic_agent_operation_authority(
                    app_home=fixture.app_home,
                    grant=requirements.agent_model_grant,
                )
                invoke(proof_model_request("second transient request"))
                return {"status": "completed"}

            result = invoke_dynamic_agent_callback_proof(
                fixture,
                prepared=prepared,
                agent_handler=revoking_agent,
            )
            inspection = self.inspect_result(result)

            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(result.completed_move_count, 1)
            self.assertEqual(provider_call_count, 1)
            self.assertEqual(inspection["move_count"], 1)
            self.assertEqual(inspection["moves"][0]["state"], "completed")
            self.assertEqual(inspection["job"]["state"], "failed")
            self.assertEqual(inspection["run"]["state"], "failed")

    def test_revocation_after_allocation_and_before_finalization_fails_closed(self) -> None:
        for stage, expected_completed, expected_provenance in (
            ("before_provider", 0, False),
            ("before_finalization", 1, True),
        ):
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as tmpdir:
                provider_call_count = 0

                def model_handler(_payload: object) -> object:
                    nonlocal provider_call_count
                    provider_call_count += 1
                    return {
                        "schema_version": 1,
                        "output": [{"type": "text", "text": "transient"}],
                        "stop_reason": "complete",
                        "usage": {},
                    }

                fixture = build_dynamic_agent_preparation_fixture(
                    Path(tmpdir),
                    model_handler=model_handler,
                )
                requirements = grant_dynamic_agent_operation_authorities(fixture)
                prepared = prepare_fixture_operation(fixture)
                revoked = False

                def fault_hook(
                    candidate: str,
                    _ordinal: int | None,
                    *,
                    stage: str = stage,
                    requirements=requirements,
                    fixture=fixture,
                ) -> None:
                    nonlocal revoked
                    if candidate != stage or revoked:
                        return
                    revoked = True
                    grant = (
                        requirements.agent_model_grant
                        if stage == "before_provider"
                        else requirements.caller_operation_grant
                    )
                    revoke_dynamic_agent_operation_authority(
                        app_home=fixture.app_home,
                        grant=grant,
                    )

                def agent_handler(
                    _request: object,
                    context: DynamicAgentProofContext,
                ) -> object:
                    context.invoke_bound_model_inference(
                        proof_model_request("transient revocation request")
                    )
                    return {"status": "completed"}

                result = invoke_dynamic_agent_callback_proof(
                    fixture,
                    prepared=prepared,
                    agent_handler=agent_handler,
                    fault_hook=fault_hook,
                )
                inspection = self.inspect_result(result)

                self.assertEqual(result.invocation_state, "failed")
                self.assertEqual(result.completed_move_count, expected_completed)
                self.assertEqual(provider_call_count, expected_completed)
                self.assertEqual(inspection["job"]["state"], "failed")
                self.assertEqual(inspection["run"]["state"], "failed")
                self.assertEqual(inspection["move_count"], 1)
                self.assertEqual(
                    inspection["moves"][0]["provenance"] is not None,
                    expected_provenance,
                )

    def test_malformed_callback_and_duplicate_child_facts_fail_without_reinvocation(self) -> None:
        for mode in ("malformed_callback", "duplicate_child"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmpdir:
                provider_call_count = 0

                def model_handler(_payload: object) -> object:
                    nonlocal provider_call_count
                    provider_call_count += 1
                    return {
                        "schema_version": 1,
                        "output": [{"type": "text", "text": "transient"}],
                        "stop_reason": "complete",
                        "usage": {},
                    }

                fixture = build_dynamic_agent_preparation_fixture(
                    Path(tmpdir),
                    model_handler=model_handler,
                )
                grant_dynamic_agent_operation_authorities(fixture)
                duplicated = False

                def fault_hook(
                    candidate: str,
                    _ordinal: int | None,
                    *,
                    mode: str = mode,
                    fixture=fixture,
                ) -> None:
                    nonlocal duplicated
                    if (
                        mode != "duplicate_child"
                        or candidate != "after_child_before_validation"
                        or duplicated
                    ):
                        return
                    duplicated = True
                    with closing(connect_database(database_path(fixture.app_home))) as connection:
                        events = SQLiteEventStore(connection)
                        intent = events.list_events_by_type(event_types=(PROOF_INTENT_EVENT_TYPE,))[
                            -1
                        ]
                        events.append(
                            event_type=intent.event_type,
                            actor_id=intent.actor_id,
                            source=intent.source,
                            payload=dict(intent.payload),
                        )

                def agent_handler(
                    _request: object,
                    context: DynamicAgentProofContext,
                    mode: str = mode,
                ) -> object:
                    payload = (
                        {"schema_version": 1}
                        if mode == "malformed_callback"
                        else proof_model_request("transient duplicate request")
                    )
                    context.invoke_bound_model_inference(payload)
                    return {"status": "completed"}

                result = invoke_dynamic_agent_callback_proof(
                    fixture,
                    agent_handler=agent_handler,
                    fault_hook=fault_hook,
                )
                inspection = self.inspect_result(result)

                self.assertEqual(result.invocation_state, "failed")
                self.assertEqual(result.completed_move_count, 0)
                self.assertEqual(
                    provider_call_count,
                    0 if mode == "malformed_callback" else 1,
                )
                self.assertEqual(inspection["moves"][0]["state"], "failed")
                self.assertIsNone(inspection["moves"][0]["provenance"])
                self.assertEqual(
                    inspection["relevant_event_counts"][PROOF_INTENT_EVENT_TYPE],
                    0 if mode == "malformed_callback" else 2,
                )

    def test_cross_thread_and_reentrant_use_fail_before_move_allocation(self) -> None:
        for mode in ("cross_thread", "reentrant"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmpdir:
                provider_call_count = 0
                retained: dict[str, DynamicAgentProofContext] = {}
                abuse_errors: list[BaseException] = []

                def model_handler(_payload: object) -> object:
                    nonlocal provider_call_count
                    provider_call_count += 1
                    return {
                        "schema_version": 1,
                        "output": [{"type": "text", "text": "transient"}],
                        "stop_reason": "complete",
                        "usage": {},
                    }

                fixture = build_dynamic_agent_preparation_fixture(
                    Path(tmpdir),
                    model_handler=model_handler,
                )
                grant_dynamic_agent_operation_authorities(fixture)
                reentered = False

                def fault_hook(
                    candidate: str,
                    _ordinal: int | None,
                    *,
                    mode: str = mode,
                    retained: dict[str, DynamicAgentProofContext] = retained,
                    abuse_errors: list[BaseException] = abuse_errors,
                ) -> None:
                    nonlocal reentered
                    if mode != "reentrant" or candidate != "before_callback" or reentered:
                        return
                    reentered = True
                    try:
                        retained["context"].invoke_bound_model_inference(
                            proof_model_request("reentrant transient request")
                        )
                    except BaseException as exc:
                        abuse_errors.append(exc)

                def agent_handler(
                    _request: object,
                    context: DynamicAgentProofContext,
                    mode: str = mode,
                    retained: dict[str, DynamicAgentProofContext] = retained,
                    abuse_errors: list[BaseException] = abuse_errors,
                ) -> object:
                    retained["context"] = context
                    if mode == "cross_thread":

                        def foreign_use() -> None:
                            try:
                                context.invoke_bound_model_inference(
                                    proof_model_request("cross-thread transient request")
                                )
                            except BaseException as exc:
                                abuse_errors.append(exc)

                        thread = threading.Thread(target=foreign_use)
                        thread.start()
                        thread.join()
                    else:
                        with suppress(DynamicAgentCallbackUnavailable):
                            context.invoke_bound_model_inference(
                                proof_model_request("outer transient request")
                            )
                    return {"status": "completed"}

                result = invoke_dynamic_agent_callback_proof(
                    fixture,
                    agent_handler=agent_handler,
                    fault_hook=fault_hook,
                )
                inspection = self.inspect_result(result)

                self.assertEqual(result.invocation_state, "failed")
                self.assertEqual(result.completed_move_count, 0)
                self.assertEqual(provider_call_count, 0)
                self.assertEqual(inspection["move_count"], 0)
                self.assertEqual(len(abuse_errors), 1)
                self.assertIsInstance(abuse_errors[0], DynamicAgentCallbackUnavailable)

    def test_retained_context_is_denial_only_after_terminalization(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            provider_call_count = 0
            retained: dict[str, DynamicAgentProofContext] = {}

            def model_handler(_payload: object) -> object:
                nonlocal provider_call_count
                provider_call_count += 1
                return {
                    "schema_version": 1,
                    "output": [{"type": "text", "text": "transient"}],
                    "stop_reason": "complete",
                    "usage": {},
                }

            fixture = build_dynamic_agent_preparation_fixture(
                Path(tmpdir),
                model_handler=model_handler,
            )
            grant_dynamic_agent_operation_authorities(fixture)

            def agent_handler(
                _request: object,
                context: DynamicAgentProofContext,
            ) -> object:
                retained["context"] = context
                context.invoke_bound_model_inference(
                    proof_model_request("in-scope transient request")
                )
                return {"status": "completed"}

            result = invoke_dynamic_agent_callback_proof(
                fixture,
                agent_handler=agent_handler,
            )
            before = self.inspect_result(result)
            retained_context = retained["context"]

            with self.assertRaises(DynamicAgentCallbackUnavailable):
                retained_context.invoke_bound_model_inference(
                    proof_model_request("retained transient request")
                )
            after = self.inspect_result(result)

            self.assertEqual(result.invocation_state, "completed")
            self.assertEqual(provider_call_count, 1)
            self.assertEqual(before, after)

    def test_transaction_body_failures_have_confirmed_rollback_and_known_closure(self) -> None:
        for stage, expected_state, expected_move_count, expected_completed in (
            ("initialize_body", "unavailable", 0, 0),
            ("move_allocation_body", "failed", 0, 0),
            ("relation_body", "failed", 1, 0),
            ("move_transition_body", "failed", 1, 0),
            ("completion_fact_body", "failed", 1, 1),
            ("run_completion_body", "failed", 1, 1),
            ("job_completion_body", "failed", 1, 1),
        ):
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as tmpdir:
                fixture = build_dynamic_agent_preparation_fixture(Path(tmpdir))
                grant_dynamic_agent_operation_authorities(fixture)

                def fault_hook(
                    candidate: str,
                    _ordinal: int | None,
                    stage: str = stage,
                ) -> None:
                    if candidate == stage:
                        raise RuntimeError("injected transaction body fault")

                def agent_handler(
                    _request: object,
                    context: DynamicAgentProofContext,
                ) -> object:
                    context.invoke_bound_model_inference(
                        proof_model_request("transient transaction request")
                    )
                    return {"status": "completed"}

                result = invoke_dynamic_agent_callback_proof(
                    fixture,
                    agent_handler=agent_handler,
                    fault_hook=fault_hook,
                )

                self.assertEqual(result.invocation_state, expected_state)
                self.assertEqual(result.completed_move_count, expected_completed)
                if result.job_id is None:
                    self.assertEqual(stage, "initialize_body")
                    self.assert_no_lifecycle_rows(fixture.app_home)
                    continue
                inspection = self.inspect_result(result)
                self.assertEqual(inspection["job"]["state"], "failed")
                self.assertEqual(inspection["run"]["state"], "failed")
                self.assertEqual(inspection["move_count"], expected_move_count)
                self.assertEqual(
                    inspection["closure"]["event_type"],
                    PROOF_FAILURE_EVENT_TYPE,
                )

    def test_post_commit_uncertainty_is_never_closed_or_retried(self) -> None:
        cases = (
            ("initialize_after_commit", "running", 0, None, "completed"),
            ("move_allocation_after_commit", "running", 1, "running", "completed"),
            ("relation_after_commit", "running", 1, None, "completed"),
            ("success_after_commit", "completed", 1, None, "completed"),
            ("failure_after_commit", "failed", 0, None, "raise"),
        )
        for stage, parent_state, move_count, active_move_state, handler_mode in cases:
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as tmpdir:
                provider_call_count = 0

                def model_handler(_payload: object) -> object:
                    nonlocal provider_call_count
                    provider_call_count += 1
                    return {
                        "schema_version": 1,
                        "output": [{"type": "text", "text": "transient"}],
                        "stop_reason": "complete",
                        "usage": {},
                    }

                fixture = build_dynamic_agent_preparation_fixture(
                    Path(tmpdir),
                    model_handler=model_handler,
                )
                grant_dynamic_agent_operation_authorities(fixture)

                def fault_hook(
                    candidate: str,
                    _ordinal: int | None,
                    stage: str = stage,
                ) -> None:
                    if candidate == stage:
                        raise RuntimeError("injected post-commit uncertainty")

                def agent_handler(
                    _request: object,
                    context: DynamicAgentProofContext,
                    handler_mode: str = handler_mode,
                    stage: str = stage,
                ) -> object:
                    if handler_mode == "raise":
                        raise RuntimeError("agent failed before failure closure")
                    if stage != "initialize_after_commit":
                        context.invoke_bound_model_inference(
                            proof_model_request("transient uncertain request")
                        )
                    return {"status": "completed"}

                result = invoke_dynamic_agent_callback_proof(
                    fixture,
                    agent_handler=agent_handler,
                    fault_hook=fault_hook,
                )
                inspection = self.inspect_result(result)

                self.assertEqual(result.invocation_state, "outcome_unknown")
                self.assertEqual(inspection["job"]["state"], parent_state)
                self.assertEqual(inspection["run"]["state"], parent_state)
                self.assertEqual(inspection["move_count"], move_count)
                self.assertEqual(inspection["active_move_state"], active_move_state)
                self.assertLessEqual(provider_call_count, 1)
                if parent_state == "running":
                    self.assertIsNone(inspection["closure"])

    def test_readback_uncertainty_at_every_atomic_boundary_is_not_compensated(self) -> None:
        cases = (
            ("initialize_readback", "running", 0, None, "completed", 0),
            ("move_allocation_readback", "running", 1, "running", "completed", 0),
            ("relation_readback", "running", 1, None, "completed", 1),
            ("success_readback", "completed", 1, None, "completed", 1),
            ("failure_readback", "failed", 0, None, "raise", 0),
        )
        for (
            stage,
            parent_state,
            move_count,
            active_move_state,
            handler_mode,
            expected_provider_calls,
        ) in cases:
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as tmpdir:
                provider_call_count = 0

                def model_handler(_payload: object) -> object:
                    nonlocal provider_call_count
                    provider_call_count += 1
                    return {
                        "schema_version": 1,
                        "output": [{"type": "text", "text": "transient"}],
                        "stop_reason": "complete",
                        "usage": {},
                    }

                fixture = build_dynamic_agent_preparation_fixture(
                    Path(tmpdir),
                    model_handler=model_handler,
                )
                grant_dynamic_agent_operation_authorities(fixture)

                def fault_hook(
                    candidate: str,
                    _ordinal: int | None,
                    stage: str = stage,
                ) -> None:
                    if candidate == stage:
                        raise RuntimeError("injected readback uncertainty")

                def agent_handler(
                    _request: object,
                    context: DynamicAgentProofContext,
                    handler_mode: str = handler_mode,
                    stage: str = stage,
                ) -> object:
                    if handler_mode == "raise":
                        raise RuntimeError("agent failed before failure closure")
                    if stage != "initialize_readback":
                        context.invoke_bound_model_inference(
                            proof_model_request("transient readback request")
                        )
                    return {"status": "completed"}

                result = invoke_dynamic_agent_callback_proof(
                    fixture,
                    agent_handler=agent_handler,
                    fault_hook=fault_hook,
                )
                inspection = self.inspect_result(result)

                self.assertEqual(result.invocation_state, "outcome_unknown")
                self.assertEqual(provider_call_count, expected_provider_calls)
                self.assertEqual(inspection["job"]["state"], parent_state)
                self.assertEqual(inspection["run"]["state"], parent_state)
                self.assertEqual(inspection["move_count"], move_count)
                self.assertEqual(inspection["active_move_state"], active_move_state)
                if parent_state == "running":
                    self.assertIsNone(inspection["closure"])

    def test_real_post_commit_read_failures_are_outcome_unknown_without_closure(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_dynamic_agent_preparation_fixture(Path(tmpdir))
            grant_dynamic_agent_operation_authorities(fixture)

            with patch.object(
                SQLiteRuntimeStore,
                "list_moves_for_run",
                autospec=True,
                side_effect=RuntimeError("simulated initialization read failure"),
            ):
                result = invoke_dynamic_agent_callback_proof(
                    fixture,
                    agent_handler=lambda _request, _context: {"status": "completed"},
                )

            inspection = self.inspect_result(result)
            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertEqual(inspection["job"]["state"], "running")
            self.assertEqual(inspection["run"]["state"], "running")
            self.assertEqual(inspection["move_count"], 0)
            self.assertIsNone(inspection["closure"])

        for failure_readback, expected_provider_calls, expected_move_state in (
            (1, 0, "running"),
            (2, 1, "completed"),
        ):
            with (
                self.subTest(failure_readback=failure_readback),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                provider_call_count = 0

                def model_handler(_payload: object) -> object:
                    nonlocal provider_call_count
                    provider_call_count += 1
                    return {
                        "schema_version": 1,
                        "output": [{"type": "text", "text": "transient"}],
                        "stop_reason": "complete",
                        "usage": {},
                    }

                fixture = build_dynamic_agent_preparation_fixture(
                    Path(tmpdir),
                    model_handler=model_handler,
                )
                grant_dynamic_agent_operation_authorities(fixture)
                original_get_move = SQLiteRuntimeStore.get_move
                post_commit_read_count = 0

                def fail_selected_readback(
                    store: SQLiteRuntimeStore,
                    move_id: str,
                    *,
                    failure_readback: int = failure_readback,
                    original_get_move: object = original_get_move,
                ) -> object:
                    nonlocal post_commit_read_count
                    if not store._connection.in_transaction:
                        post_commit_read_count += 1
                        if post_commit_read_count == failure_readback:
                            raise RuntimeError("simulated post-commit Move read failure")
                    return original_get_move(store, move_id)  # type: ignore[operator]

                def agent_handler(
                    _request: object,
                    context: DynamicAgentProofContext,
                ) -> object:
                    context.invoke_bound_model_inference(
                        proof_model_request("transient read failure request")
                    )
                    return {"status": "completed"}

                with patch.object(
                    SQLiteRuntimeStore,
                    "get_move",
                    autospec=True,
                    side_effect=fail_selected_readback,
                ):
                    result = invoke_dynamic_agent_callback_proof(
                        fixture,
                        agent_handler=agent_handler,
                    )

                inspection = self.inspect_result(result)
                self.assertEqual(result.invocation_state, "outcome_unknown")
                self.assertEqual(provider_call_count, expected_provider_calls)
                self.assertEqual(inspection["job"]["state"], "running")
                self.assertEqual(inspection["run"]["state"], "running")
                self.assertEqual(inspection["move_count"], 1)
                self.assertEqual(inspection["moves"][0]["state"], expected_move_state)
                self.assertIsNone(inspection["closure"])

    def test_confirmed_failure_closure_body_rollback_does_not_guess_a_retry(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_dynamic_agent_preparation_fixture(Path(tmpdir))
            grant_dynamic_agent_operation_authorities(fixture)

            def fault_hook(stage: str, _ordinal: int | None) -> None:
                if stage == "failure_fact_body":
                    raise RuntimeError("injected failure closure body fault")

            result = invoke_dynamic_agent_callback_proof(
                fixture,
                agent_handler=lambda _request, _context: (_ for _ in ()).throw(
                    RuntimeError("private handler failure")
                ),
                fault_hook=fault_hook,
            )
            inspection = self.inspect_result(result)

            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertEqual(inspection["job"]["state"], "running")
            self.assertEqual(inspection["run"]["state"], "running")
            self.assertEqual(inspection["move_count"], 0)
            self.assertIsNone(inspection["closure"])

    def test_fresh_process_probe_reconstructs_success_failure_and_running_states(self) -> None:
        cases = ("success", "failure", "running")
        for mode in cases:
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmpdir:
                if mode == "failure":

                    def model_handler(_payload: object) -> object:
                        raise RuntimeError("private provider failure")

                else:
                    model_handler = None
                fixture = build_dynamic_agent_preparation_fixture(
                    Path(tmpdir),
                    model_handler=model_handler,
                )
                grant_dynamic_agent_operation_authorities(fixture)

                def fault_hook(
                    stage: str,
                    _ordinal: int | None,
                    mode: str = mode,
                ) -> None:
                    if mode == "running" and stage == "initialize_after_commit":
                        raise RuntimeError("uncertain initialization acknowledgement")

                def agent_handler(
                    _request: object,
                    context: DynamicAgentProofContext,
                    mode: str = mode,
                ) -> object:
                    if mode != "running":
                        context.invoke_bound_model_inference(
                            proof_model_request("fresh-process transient request")
                        )
                    return {"status": "completed"}

                result = invoke_dynamic_agent_callback_proof(
                    fixture,
                    agent_handler=agent_handler,
                    fault_hook=fault_hook,
                )
                output = self.run_restart_probe(result)

                expected_parent_state = {
                    "success": "completed",
                    "failure": "failed",
                    "running": "running",
                }[mode]
                self.assertEqual(output["status"], "ok")
                self.assertEqual(output["job"]["state"], expected_parent_state)
                self.assertEqual(output["run"]["state"], expected_parent_state)

    def test_fresh_process_probe_covers_unbounded_success_and_prefix_failures(self) -> None:
        for callback_count in (0, 1, 2, 17):
            with (
                self.subTest(state="success", callback_count=callback_count),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture = build_dynamic_agent_preparation_fixture(Path(tmpdir))
                grant_dynamic_agent_operation_authorities(fixture)

                def successful_agent(
                    _request: object,
                    context: DynamicAgentProofContext,
                    callback_count: int = callback_count,
                ) -> object:
                    for ordinal in range(callback_count):
                        context.invoke_bound_model_inference(
                            proof_model_request(f"fresh transient request {ordinal}")
                        )
                    return {"status": "completed"}

                result = invoke_dynamic_agent_callback_proof(
                    fixture,
                    agent_handler=successful_agent,
                )
                output = self.run_restart_probe(result)

                self.assertEqual(result.invocation_state, "completed")
                self.assertEqual(output["move_count"], callback_count)
                self.assertEqual(output["completed_move_count"], callback_count)
                self.assertEqual(
                    [move["sequence"] for move in output["moves"]],
                    list(range(1, callback_count + 1)),
                )

        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_dynamic_agent_preparation_fixture(Path(tmpdir))
            grant_dynamic_agent_operation_authorities(fixture)

            def zero_move_failure(
                _request: object,
                _context: DynamicAgentProofContext,
            ) -> object:
                raise RuntimeError("private zero-move failure")

            result = invoke_dynamic_agent_callback_proof(
                fixture,
                agent_handler=zero_move_failure,
            )
            output = self.run_restart_probe(result)

            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(output["move_count"], 0)
            self.assertEqual(output["job"]["state"], "failed")

        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_dynamic_agent_preparation_fixture(Path(tmpdir))
            grant_dynamic_agent_operation_authorities(fixture)

            def prefix_then_failed_active(
                _request: object,
                context: DynamicAgentProofContext,
            ) -> object:
                context.invoke_bound_model_inference(proof_model_request("prefix one"))
                context.invoke_bound_model_inference(proof_model_request("prefix two"))
                context.invoke_bound_model_inference({"schema_version": 1})
                return {"status": "completed"}

            result = invoke_dynamic_agent_callback_proof(
                fixture,
                agent_handler=prefix_then_failed_active,
            )
            output = self.run_restart_probe(result)

            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(output["completed_move_count"], 2)
            self.assertEqual(output["active_move_state"], "failed")
            self.assertEqual(
                [move["state"] for move in output["moves"]],
                ["completed", "completed", "failed"],
            )

        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_dynamic_agent_preparation_fixture(Path(tmpdir))
            grant_dynamic_agent_operation_authorities(fixture)

            def interrupt_third_allocation(stage: str, ordinal: int | None) -> None:
                if stage == "move_allocation_after_commit" and ordinal == 3:
                    raise RuntimeError("lost third allocation acknowledgement")

            def prefix_then_running_active(
                _request: object,
                context: DynamicAgentProofContext,
            ) -> object:
                for ordinal in range(3):
                    context.invoke_bound_model_inference(
                        proof_model_request(f"running prefix {ordinal}")
                    )
                return {"status": "completed"}

            result = invoke_dynamic_agent_callback_proof(
                fixture,
                agent_handler=prefix_then_running_active,
                fault_hook=interrupt_third_allocation,
            )
            output = self.run_restart_probe(result)

            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertEqual(output["completed_move_count"], 2)
            self.assertEqual(output["active_move_state"], "running")
            self.assertEqual(
                [move["state"] for move in output["moves"]],
                ["completed", "completed", "running"],
            )

    def test_fresh_process_inspector_rejects_exact_evidence_tampering(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_dynamic_agent_preparation_fixture(Path(tmpdir) / "baseline")
            grant_dynamic_agent_operation_authorities(fixture)

            def two_move_agent(
                _request: object,
                context: DynamicAgentProofContext,
            ) -> object:
                context.invoke_bound_model_inference(proof_model_request("first"))
                context.invoke_bound_model_inference(proof_model_request("second"))
                return {"status": "completed"}

            result = invoke_dynamic_agent_callback_proof(
                fixture,
                agent_handler=two_move_agent,
            )
            clean_inspection = self.inspect_result(result)
            source_database = database_path(result.app_home)
            closure = clean_inspection["closure"]
            self.assertIsInstance(closure, dict)
            self.assertEqual(len(result.move_ids), 2)

            tamper_cases = (
                ("job_shape", "jobs", result.job_id, "unexpected", True),
                (
                    "move_binding",
                    "moves",
                    result.move_ids[0],
                    "binding_digest",
                    "sha256:" + ("f" * 64),
                ),
                ("move_ordinal", "moves", result.move_ids[1], "callback_ordinal", 7),
                ("closure_shape", "events", closure["event_id"], "unexpected", True),
                (
                    "closure_reason",
                    "events",
                    closure["event_id"],
                    "reason",
                    "tampered closure reason",
                ),
            )
            for label, table_name, row_id, field_name, field_value in tamper_cases:
                with self.subTest(label=label):
                    tampered_database = Path(tmpdir) / f"{label}.sqlite3"
                    shutil.copyfile(source_database, tampered_database)
                    with closing(connect_database(tampered_database)) as connection:
                        if table_name == "events":
                            connection.execute("DROP TRIGGER events_no_update")
                        row = connection.execute(
                            f"SELECT payload_json FROM {table_name} WHERE id = ?",
                            (row_id,),
                        ).fetchone()
                        self.assertIsNotNone(row)
                        payload = json.loads(row["payload_json"])
                        payload[field_name] = field_value
                        connection.execute(
                            f"UPDATE {table_name} SET payload_json = ? WHERE id = ?",
                            (json.dumps(payload, sort_keys=True), row_id),
                        )

                    with self.assertRaises(DynamicAgentCallbackInspectionError) as caught:
                        inspect_database(
                            tampered_database,
                            job_id=result.job_id,
                            run_id=result.run_id,
                        )
                    self.assertEqual(
                        str(caught.exception),
                        "dynamic callback inspection invalid.",
                    )

    def test_transient_request_response_and_test_fixture_identity_are_excluded(self) -> None:
        request_secret = "PRIVATE-DYNAMIC-REQUEST-4b5f8b09"
        response_secret = "PRIVATE-DYNAMIC-RESPONSE-9dd18e73"
        with tempfile.TemporaryDirectory() as tmpdir:

            def model_handler(_payload: object) -> object:
                return {
                    "schema_version": 1,
                    "output": [{"type": "text", "text": response_secret}],
                    "stop_reason": "complete",
                    "usage": {},
                }

            fixture = build_dynamic_agent_preparation_fixture(
                Path(tmpdir),
                model_handler=model_handler,
            )
            grant_dynamic_agent_operation_authorities(fixture)

            def agent_handler(
                _request: object,
                context: DynamicAgentProofContext,
            ) -> object:
                context.invoke_bound_model_inference(proof_model_request(request_secret))
                return {"status": "completed"}

            result = invoke_dynamic_agent_callback_proof(
                fixture,
                agent_handler=agent_handler,
            )

            self.assertEqual(result.invocation_state, "completed")
            durable_bytes = b"".join(
                path.read_bytes() for path in fixture.app_home.rglob("*") if path.is_file()
            )
            self.assertNotIn(request_secret.encode(), durable_bytes)
            self.assertNotIn(response_secret.encode(), durable_bytes)

        project_root = Path(__file__).resolve().parents[1]
        for production_path in (project_root / "branespace").rglob("*.py"):
            source = production_path.read_text(encoding="utf-8")
            self.assertNotIn("tests.dynamic_agent_callback", source, production_path)
            self.assertNotIn("DynamicAgentProof", source, production_path)

    def test_recursive_durable_content_and_policy_exclusion(self) -> None:
        markers = {
            "goal": "PRIVATE-DYNAMIC-GOAL-7d45cfd1",
            "prompt": "PRIVATE-DYNAMIC-PROMPT-612b2679",
            "output": "PRIVATE-DYNAMIC-OUTPUT-900c52ff",
            "provider_error": "PRIVATE-DYNAMIC-PROVIDER-ERROR-e245a9c8",
            "connection": "PRIVATE-DYNAMIC-CONNECTION-62ad0b92",
            "secret": "PRIVATE-DYNAMIC-SECRET-cd01df08",
            "control": "PRIVATE-DYNAMIC-CONTROL-b01529dc",
            "policy_value": "PRIVATE-DYNAMIC-POLICY-6b89227c",
        }
        forbidden_policy_keys = {
            "max_moves",
            "move_limit",
            "token_budget",
            "cost_budget",
            "time_budget",
            "time_budget_ms",
            "timeout",
            "timeout_ms",
            "deadline",
            "remaining_budget",
        }

        with tempfile.TemporaryDirectory() as tmpdir:

            def successful_model(_payload: object) -> object:
                return {
                    "schema_version": 1,
                    "output": [{"type": "text", "text": markers["output"]}],
                    "stop_reason": "complete",
                    "usage": {},
                }

            fixture = build_dynamic_agent_preparation_fixture(
                Path(tmpdir),
                model_handler=successful_model,
            )
            grant_dynamic_agent_operation_authorities(fixture)

            def successful_agent(
                _request: object,
                context: DynamicAgentProofContext,
            ) -> object:
                context.invoke_bound_model_inference(
                    {
                        "schema_version": 1,
                        "input": [{"type": "text", "text": markers["prompt"]}],
                        "generation": {"max_output_tokens": 987_654_321},
                    }
                )
                return {"status": "completed"}

            result = invoke_dynamic_agent_callback_proof(
                fixture,
                request={
                    "goal": markers["goal"],
                    "control": markers["control"],
                    "secret": markers["secret"],
                    "plugin_policy": {
                        "max_moves": markers["policy_value"],
                    },
                },
                agent_handler=successful_agent,
            )
            documents = self.read_durable_json_documents(fixture.app_home)
            probe_output = json.dumps(self.run_restart_probe(result), sort_keys=True)
            durable_bytes = b"".join(
                path.read_bytes() for path in fixture.app_home.rglob("*") if path.is_file()
            )

            self.assertEqual(result.invocation_state, "completed")
            self.assertTrue(self.recursive_keys(documents).isdisjoint(forbidden_policy_keys))
            self.assertNotIn("987654321", json.dumps(documents, sort_keys=True))
            for marker in markers.values():
                self.assertNotIn(marker, probe_output)
                self.assertNotIn(marker.encode(), durable_bytes)

        with tempfile.TemporaryDirectory() as tmpdir:

            def failing_model(_payload: object) -> object:
                raise RuntimeError(
                    " | ".join(
                        (
                            markers["provider_error"],
                            markers["connection"],
                            markers["secret"],
                        )
                    )
                )

            fixture = build_dynamic_agent_preparation_fixture(
                Path(tmpdir),
                model_handler=failing_model,
            )
            grant_dynamic_agent_operation_authorities(fixture)

            result = invoke_dynamic_agent_callback_proof(
                fixture,
                request={"goal": markers["goal"]},
                agent_handler=lambda _request, context: (
                    context.invoke_bound_model_inference(proof_model_request(markers["prompt"])),
                    {"status": "completed"},
                )[-1],
            )
            documents = self.read_durable_json_documents(fixture.app_home)
            probe_output = json.dumps(self.run_restart_probe(result), sort_keys=True)
            durable_bytes = b"".join(
                path.read_bytes() for path in fixture.app_home.rglob("*") if path.is_file()
            )

            self.assertEqual(result.invocation_state, "failed")
            self.assertTrue(self.recursive_keys(documents).isdisjoint(forbidden_policy_keys))
            for marker in markers.values():
                self.assertNotIn(marker, probe_output)
                self.assertNotIn(marker.encode(), durable_bytes)

    def inspect_result(
        self,
        result: DynamicAgentProofInvocationResult,
    ) -> dict[str, object]:
        job_id = result.job_id
        run_id = result.run_id
        self.assertIsInstance(job_id, str)
        self.assertIsInstance(run_id, str)
        return dict(
            inspect_database(
                database_path(result.app_home),
                job_id=job_id,
                run_id=run_id,
            )
        )

    def run_restart_probe(
        self,
        result: DynamicAgentProofInvocationResult,
    ) -> dict[str, object]:
        job_id = result.job_id
        run_id = result.run_id
        self.assertIsInstance(job_id, str)
        self.assertIsInstance(run_id, str)
        probe_path = Path(__file__).with_name("dynamic_agent_callback_restart_probe.py")
        completed = subprocess.run(
            (
                sys.executable,
                str(probe_path),
                "--database",
                str(database_path(result.app_home)),
                "--job-id",
                job_id,
                "--run-id",
                run_id,
            ),
            cwd=Path(__file__).resolve().parents[1],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr or completed.stdout)
        return json.loads(completed.stdout)

    def assert_no_lifecycle_rows(self, app_home: Path) -> None:
        with closing(connect_database(database_path(app_home))) as connection:
            for table_name in ("jobs", "runs", "moves", "relations"):
                self.assertEqual(
                    connection.execute(f"SELECT COUNT(*) FROM {table_name}").fetchone()[0],
                    0,
                    table_name,
                )

    def read_durable_json_documents(self, app_home: Path) -> list[object]:
        with closing(connect_database(database_path(app_home))) as connection:
            documents = [
                json.loads(row[0])
                for table_name in ("jobs", "moves", "events")
                for row in connection.execute(
                    f"SELECT payload_json FROM {table_name} ORDER BY rowid"
                ).fetchall()
            ]
            documents.extend(
                {
                    "relation_type": row[0],
                    "source_event_id": row[1],
                    "weight": row[2],
                    "schema_version": row[3],
                }
                for row in connection.execute(
                    """
                    SELECT relation_type, source_event_id, weight, schema_version
                    FROM relations
                    ORDER BY id
                    """
                ).fetchall()
            )
            documents.extend(
                {
                    "position": row[0],
                    "role": row[1],
                    "target_type": row[2],
                    "target_id": row[3],
                }
                for row in connection.execute(
                    """
                    SELECT position, role, target_type, target_id
                    FROM relation_participants
                    ORDER BY relation_id, position
                    """
                ).fetchall()
            )
        return documents

    def recursive_keys(self, value: object) -> set[str]:
        if isinstance(value, dict):
            return set(value) | {
                nested_key
                for nested_value in value.values()
                for nested_key in self.recursive_keys(nested_value)
            }
        if isinstance(value, list | tuple):
            return {
                nested_key
                for nested_value in value
                for nested_key in self.recursive_keys(nested_value)
            }
        return set()


if __name__ == "__main__":
    unittest.main()

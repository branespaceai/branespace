from __future__ import annotations

import json
import sys
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from typing import Any
from unittest.mock import patch

from branespace.app.services.extensions.runtime.loading import commands, queries, runtime_loading
from branespace.app.services.extensions.runtime.loading.dtos import PluginRuntimeLoadState
from branespace.app.services.governance.capabilities.admissions import inspect_capability_admission
from branespace.app.services.governance.capabilities.invocation_preflights import (
    inspect_capability_invocation_preflight,
)
from branespace.app.services.governance.capabilities.invocations import invoke_capability_provider
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from tests.support.extensions.contract_sidecars import (
    CALLER_PLUGIN_ID,
    CAPABILITY_NAME,
    CONTRACT_ID,
    PROFILE_BODY_MARKER,
    PROVIDER_ID,
    PROVIDER_PLUGIN_ID,
    REQUEST_SCHEMA_MARKER,
    RESPONSE_SCHEMA_MARKER,
    RUNTIME_BYTES_MARKER,
    STEWARD_PLUGIN_ID,
    WRONG_DIGEST,
    IdentityValue,
    RuntimeFixture,
    duplicate_handler_runtime_source,
    duplicate_provider_runtime_source,
    forged_claim_runtime_source,
    fresh_process_inspection,
    leaking_entrypoint_runtime_source,
    leaking_host_import_exception_source,
    leaking_host_registration_exception_source,
    legacy_runtime_source,
    malformed_claim_runtime_source,
    missing_handler_runtime_source,
    missing_provider_runtime_source,
    out_of_stage_entrypoint_source,
    out_of_stage_lifecycle_handler_source,
    out_of_stage_provider_handler_source,
    path_spoofing_provider_handler_source,
    plugin_result_for,
    provider_registration_source,
    runtime_source_prelude,
    stage_mutating_runtime_source,
    subclass_claim_runtime_source,
    valid_runtime_source,
)
from tests.support.substrate.home import sqlite_storage_provider


class PluginRuntimeContractSidecarIntegrationTests(unittest.TestCase):
    def test_staged_handler_lazy_import_uses_activated_artifact_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = RuntimeFixture(Path(tmpdir))
            installed = fixture.install_provider(
                runtime_path="runtime_pkg/runtime.py",
                entrypoint="runtime_pkg.runtime:register",
                runtime_artifacts=(
                    "runtime_pkg/__init__.py",
                    "runtime_pkg/runtime.py",
                    "runtime_pkg/helper.py",
                ),
                additional_artifacts={
                    "runtime_pkg/__init__.py": "",
                    "runtime_pkg/helper.py": "VALUE = 'staged-value'\n",
                },
                runtime_source="\n".join(
                    (
                        "def handle(_request):",
                        "    from .helper import VALUE",
                        "    return VALUE",
                        "",
                        "def register(context):",
                        "    context.provide_capability(",
                        f"        provider_id={PROVIDER_ID!r},",
                        f"        capability_name={CAPABILITY_NAME!r},",
                        "        risk_class='low',",
                        "        handler=handle,",
                        "    )",
                        "    context.declare_provider_contract(",
                        f"        provider_id={PROVIDER_ID!r},",
                        f"        steward_plugin_id={STEWARD_PLUGIN_ID!r},",
                        f"        contract_id={CONTRACT_ID!r},",
                        f"        contract_digest={fixture.contract_digest!r},",
                        "    )",
                        "",
                    )
                ),
            )
            (installed.manifest_path.parent / "runtime_pkg" / "helper.py").write_text(
                "VALUE = 'mutable-source-value'\n",
                encoding="utf-8",
            )

            result = fixture.load()
            handler_result = result.provider_handlers[0].handler(object())

            self.assert_single_loaded_provider(result, provider_id=PROVIDER_ID)
            self.assertEqual(handler_result, "staged-value")
            self.assertNotIn("runtime_pkg", sys.modules)
            self.assertNotIn("runtime_pkg.helper", sys.modules)

    def test_exact_claim_publishes_host_enriched_sidecar(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = RuntimeFixture(Path(tmpdir))
            installed = fixture.install_provider(
                runtime_source=valid_runtime_source(fixture.contract_digest)
            )

            result = fixture.load()

            self.assert_single_loaded_provider(result, provider_id=PROVIDER_ID)
            self.assertEqual(result.provider_contract_sidecar_count, 1)
            sidecar = result.provider_contract_sidecars[0]
            self.assertEqual(
                asdict(sidecar),
                {
                    "provider_id": PROVIDER_ID,
                    "provider_plugin_id": PROVIDER_PLUGIN_ID,
                    "capability_name": CAPABILITY_NAME,
                    "activated_manifest_digest": manifest_contract_digest(installed.manifest),
                    "runtime_artifact_revision": installed.runtime_artifact_revision,
                    "steward_plugin_id": STEWARD_PLUGIN_ID,
                    "contract_id": CONTRACT_ID,
                    "contract_digest": fixture.contract_digest,
                },
            )
            self.assertEqual(
                plugin_result_for(result, PROVIDER_PLUGIN_ID).provider_contract_sidecars,
                result.provider_contract_sidecars,
            )

    def test_claim_fails_closed_for_missing_or_duplicate_provider_and_duplicate_handler(
        self,
    ) -> None:
        cases = (
            (
                "missing provider",
                missing_provider_runtime_source,
                "python runtime registration failed validation.",
            ),
            (
                "duplicate provider",
                duplicate_provider_runtime_source,
                "python runtime registration failed validation.",
            ),
            (
                "duplicate handler",
                duplicate_handler_runtime_source,
                "provider handler is already registered",
            ),
        )
        for name, source_builder, expected_detail in cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmpdir:
                fixture = RuntimeFixture(Path(tmpdir))
                fixture.install_provider(runtime_source=source_builder(fixture.contract_digest))

                result = fixture.load()

                self.assert_failed_without_publication(result, expected_detail=expected_detail)

    def test_contract_sidecar_identity_does_not_require_handler_readiness(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = RuntimeFixture(Path(tmpdir))
            fixture.install_provider(
                runtime_source=missing_handler_runtime_source(fixture.contract_digest)
            )

            result = fixture.load()

            plugin_result = plugin_result_for(result, PROVIDER_PLUGIN_ID)
            self.assertIs(plugin_result.state, PluginRuntimeLoadState.LOADED)
            self.assertEqual(result.provider_contract_sidecar_count, 1)
            self.assertEqual(result.provider_handlers, ())
            self.assertEqual(
                tuple(item.provider_id for item in result.active_capabilities.descriptors()),
                (PROVIDER_ID,),
            )

    def test_claim_fails_closed_for_wrong_absent_or_unresolved_source_reference(self) -> None:
        cases = (
            {
                "name": "claim differs from manifest reference",
                "include_steward": True,
                "include_reference": True,
                "reference_digest": None,
                "claim_digest": WRONG_DIGEST,
                "expected": "no exact activated provided-capability reference",
            },
            {
                "name": "manifest reference absent",
                "include_steward": True,
                "include_reference": False,
                "reference_digest": None,
                "claim_digest": None,
                "expected": "no exact activated provided-capability reference",
            },
            {
                "name": "steward source absent",
                "include_steward": False,
                "include_reference": True,
                "reference_digest": None,
                "claim_digest": None,
                "expected": "source reference is unresolved: missing_contract",
            },
            {
                "name": "source digest unresolved",
                "include_steward": True,
                "include_reference": True,
                "reference_digest": WRONG_DIGEST,
                "claim_digest": WRONG_DIGEST,
                "expected": "source reference is unresolved: contract_digest_mismatch",
            },
        )
        for case in cases:
            with self.subTest(name=case["name"]), tempfile.TemporaryDirectory() as tmpdir:
                fixture = RuntimeFixture(
                    Path(tmpdir),
                    include_steward=bool(case["include_steward"]),
                )
                claim_digest = case["claim_digest"] or fixture.contract_digest
                fixture.install_provider(
                    runtime_source=valid_runtime_source(claim_digest),
                    include_contract_reference=bool(case["include_reference"]),
                    reference_digest=case["reference_digest"],
                )

                result = fixture.load()

                self.assert_failed_without_publication(
                    result,
                    expected_detail=str(case["expected"]),
                )

    def test_claim_without_declared_runtime_artifacts_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = RuntimeFixture(Path(tmpdir))
            fixture.install_provider(
                runtime_source=valid_runtime_source(fixture.contract_digest),
                runtime_artifacts=None,
            )

            result = fixture.load()

            self.assert_failed_without_publication(
                result,
                expected_detail="claims require a declared runtime artifact set",
            )

    def test_exact_source_reference_and_artifacts_do_not_infer_a_runtime_sidecar(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = RuntimeFixture(Path(tmpdir))
            fixture.install_provider(
                runtime_source=runtime_source_prelude() + provider_registration_source()
            )

            result = fixture.load()

            self.assert_single_loaded_provider(result, provider_id=PROVIDER_ID)
            self.assertEqual(result.provider_contract_sidecars, ())

    def test_nested_runtime_package_requires_declared_parent_initializer(self) -> None:
        with self.subTest(name="complete package"), tempfile.TemporaryDirectory() as tmpdir:
            fixture = RuntimeFixture(Path(tmpdir))
            fixture.install_provider(
                runtime_source=valid_runtime_source(fixture.contract_digest),
                runtime_path="package/runtime.py",
                entrypoint="package.runtime:register",
                runtime_artifacts=("package/__init__.py", "package/runtime.py"),
                additional_artifacts={"package/__init__.py": ""},
            )

            result = fixture.load()

            self.assert_single_loaded_provider(result, provider_id=PROVIDER_ID)
            self.assertEqual(result.provider_contract_sidecar_count, 1)

        with self.subTest(name="missing initializer"), tempfile.TemporaryDirectory() as tmpdir:
            fixture = RuntimeFixture(Path(tmpdir))
            fixture.install_provider(
                runtime_source=valid_runtime_source(fixture.contract_digest),
                runtime_path="package/runtime.py",
                entrypoint="package.runtime:register",
                runtime_artifacts=("package/runtime.py",),
            )

            result = fixture.load()

            self.assert_failed_import_without_publication(result, "parent package")

    def test_missing_or_tampered_runtime_stage_fails_before_publication(self) -> None:
        with self.subTest(name="missing stage"), tempfile.TemporaryDirectory() as tmpdir:
            fixture = RuntimeFixture(Path(tmpdir))
            installed = fixture.install_provider(
                runtime_source=valid_runtime_source(fixture.contract_digest)
            )
            self.assert_single_loaded_provider(fixture.load(), provider_id=PROVIDER_ID)
            assert installed.staged_root is not None
            installed.staged_root.rename(
                installed.staged_root.with_name(installed.staged_root.name + ".unavailable")
            )

            result = fixture.load()

            self.assert_failed_import_without_publication(result, "runtime artifact stage")

        with self.subTest(name="tampered stage"), tempfile.TemporaryDirectory() as tmpdir:
            fixture = RuntimeFixture(Path(tmpdir))
            installed = fixture.install_provider(
                runtime_source=valid_runtime_source(fixture.contract_digest)
            )
            self.assert_single_loaded_provider(fixture.load(), provider_id=PROVIDER_ID)
            assert installed.staged_root is not None
            staged_runtime = installed.staged_root / "runtime.py"
            staged_runtime.chmod(0o600)
            staged_runtime.write_text("TAMPERED = True\n", encoding="utf-8")

            result = fixture.load()

            self.assert_failed_import_without_publication(result, "runtime artifact")

    def test_stage_mutated_during_entrypoint_fails_before_publication(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = RuntimeFixture(Path(tmpdir))
            fixture.install_provider(
                runtime_source=stage_mutating_runtime_source(fixture.contract_digest)
            )

            result = fixture.load()

            self.assert_failed_import_without_publication(result, "runtime artifact")

    def test_transient_path_mutation_cannot_change_snapshot_loaded_code(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            fixture = RuntimeFixture(root)
            installed = fixture.install_provider(
                runtime_source=valid_runtime_source(fixture.contract_digest)
            )
            assert installed.staged_root is not None
            staged_runtime = installed.staged_root / "runtime.py"
            original_bytes = staged_runtime.read_bytes()
            executed_marker = root / "transient-code-executed"
            transient_bytes = (
                "from pathlib import Path\n"
                f"Path({str(executed_marker)!r}).write_text('executed', encoding='utf-8')\n"
                "def register(context):\n"
                "    pass\n"
            ).encode()
            original_runner = commands.run_runtime_entrypoint

            def run_with_transient_stage(*args: Any, **kwargs: Any):
                staged_runtime.chmod(0o600)
                staged_runtime.write_bytes(transient_bytes)
                try:
                    return original_runner(*args, **kwargs)
                finally:
                    staged_runtime.write_bytes(original_bytes)
                    staged_runtime.chmod(0o400)

            with patch.object(
                runtime_loading,
                "run_runtime_entrypoint",
                side_effect=run_with_transient_stage,
            ):
                result = fixture.load()

            self.assert_single_loaded_provider(result, provider_id=PROVIDER_ID)
            self.assertFalse(executed_marker.exists())

    def test_runtime_entrypoint_callable_must_originate_from_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = RuntimeFixture(Path(tmpdir))
            fixture.install_provider(runtime_source=out_of_stage_entrypoint_source())

            result = fixture.load()

            self.assert_failed_without_publication(
                result,
                expected_detail=(
                    "runtime entrypoint must originate from the loaded plugin runtime artifact"
                ),
            )

    def test_plugin_exception_text_is_not_exposed_by_runtime_inspection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = RuntimeFixture(Path(tmpdir))
            fixture.install_provider(runtime_source=leaking_entrypoint_runtime_source())

            result = fixture.load()
            plugin_result = plugin_result_for(result, PROVIDER_PLUGIN_ID)

            self.assertIs(plugin_result.state, PluginRuntimeLoadState.FAILED_ENTRYPOINT)
            self.assertEqual(plugin_result.detail, "python runtime entrypoint failed.")
            self.assertNotIn(RUNTIME_BYTES_MARKER, repr(result))

    def test_plugin_cannot_leak_text_through_host_exception_classes(self) -> None:
        cases = (
            (
                "registration",
                leaking_host_registration_exception_source(),
                PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                "python runtime registration failed validation.",
            ),
            (
                "import",
                leaking_host_import_exception_source(),
                PluginRuntimeLoadState.FAILED_IMPORT,
                "python runtime entrypoint import failed.",
            ),
        )
        for name, runtime_source, expected_state, expected_detail in cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmpdir:
                fixture = RuntimeFixture(Path(tmpdir))
                fixture.install_provider(runtime_source=runtime_source)

                result = fixture.load()
                plugin_result = plugin_result_for(result, PROVIDER_PLUGIN_ID)

                self.assertIs(plugin_result.state, expected_state)
                self.assertEqual(plugin_result.detail, expected_detail)
                self.assertNotIn(RUNTIME_BYTES_MARKER, repr(result))

    def test_provider_and_lifecycle_handlers_must_originate_from_staged_artifact(self) -> None:
        cases = (
            (
                "provider handler",
                out_of_stage_provider_handler_source,
                "provider handler must originate from the loaded plugin runtime artifact",
            ),
            (
                "lifecycle handler",
                out_of_stage_lifecycle_handler_source,
                "app lifecycle handler must originate from the loaded plugin runtime artifact",
            ),
        )
        for name, source_builder, expected_detail in cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmpdir:
                fixture = RuntimeFixture(Path(tmpdir))
                fixture.install_provider(runtime_source=source_builder(fixture.contract_digest))

                result = fixture.load()

                self.assert_failed_without_publication(result, expected_detail=expected_detail)

    def test_handler_origin_cannot_be_spoofed_by_replacing_source_with_stage_symlink(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            fixture = RuntimeFixture(root)
            external_root = root / "external"
            external_root.mkdir()
            external_module = external_root / "spoofed_external_handler.py"
            external_module.write_text(
                "def handle(request):\n    return {'external': True}\n",
                encoding="utf-8",
            )
            fixture.install_provider(
                runtime_source=path_spoofing_provider_handler_source(fixture.contract_digest)
            )

            with patch.object(sys, "path", [str(external_root), *sys.path]):
                try:
                    result = fixture.load()
                finally:
                    sys.modules.pop("spoofed_external_handler", None)

            self.assert_failed_without_publication(
                result,
                expected_detail=(
                    "provider handler must originate from the loaded plugin runtime artifact"
                ),
            )

    def test_malformed_and_forged_claims_fail_closed(self) -> None:
        cases = (
            (
                "untyped object",
                malformed_claim_runtime_source,
                "malformed provider contract claim at index 0",
            ),
            (
                "subclass",
                subclass_claim_runtime_source,
                "malformed provider contract claim at index 0",
            ),
            (
                "constructor bypass",
                forged_claim_runtime_source,
                "no exact activated provided-capability reference",
            ),
        )
        for name, source_builder, expected_detail in cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmpdir:
                fixture = RuntimeFixture(Path(tmpdir))
                fixture.install_provider(runtime_source=source_builder(fixture.contract_digest))

                result = fixture.load()

                self.assert_failed_without_publication(result, expected_detail=expected_detail)

    def test_invalid_sidecar_plugin_fails_atomically_while_legacy_plugin_publishes(self) -> None:
        legacy_plugin_id = "ai.branespace.fixture.legacy_provider"
        legacy_provider_id = "fixture.legacy_provider"
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = RuntimeFixture(Path(tmpdir))
            fixture.install_provider(
                runtime_source=missing_provider_runtime_source(fixture.contract_digest)
            )
            fixture.install_provider(
                plugin_id=legacy_plugin_id,
                provider_id=legacy_provider_id,
                runtime_source=legacy_runtime_source(legacy_provider_id),
                include_contract_reference=False,
                runtime_artifacts=None,
            )

            result = fixture.load()

            results_by_plugin = {item.plugin_id: item for item in result.plugin_results}
            self.assertIs(
                results_by_plugin[PROVIDER_PLUGIN_ID].state,
                PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
            )
            self.assertIs(
                results_by_plugin[legacy_plugin_id].state,
                PluginRuntimeLoadState.LOADED,
            )
            self.assertEqual(result.provider_contract_sidecars, ())
            self.assertEqual(
                tuple(
                    descriptor.provider_id
                    for descriptor in result.active_capabilities.descriptors()
                ),
                (legacy_provider_id,),
            )
            self.assertEqual(
                tuple(handler.provider_id for handler in result.provider_handlers),
                (legacy_provider_id,),
            )

    def test_invalid_sidecar_is_contained_during_admission_preflight_and_invocation(
        self,
    ) -> None:
        legacy_plugin_id = "ai.branespace.fixture.legacy_provider"
        legacy_provider_id = "fixture.legacy_provider"
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = RuntimeFixture(Path(tmpdir))
            fixture.install_provider(
                runtime_source=missing_provider_runtime_source(fixture.contract_digest)
            )
            fixture.install_provider(
                plugin_id=legacy_plugin_id,
                provider_id=legacy_provider_id,
                runtime_source=legacy_runtime_source(legacy_provider_id),
                include_contract_reference=False,
                runtime_artifacts=None,
            )
            fixture.install_caller()
            runtime = fixture.load()

            admission = inspect_capability_admission(
                home=fixture.app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                provider_id=legacy_provider_id,
                plugin_source_roots=(fixture.plugin_root,),
                runtime_loading_result=runtime,
            )
            preflight = inspect_capability_invocation_preflight(
                home=fixture.app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                provider_id=legacy_provider_id,
                plugin_source_roots=(fixture.plugin_root,),
                runtime_loading_result=runtime,
            )
            invocation = invoke_capability_provider(
                storage_provider=sqlite_storage_provider(fixture.app_home),
                home=fixture.app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                provider_id=legacy_provider_id,
                plugin_source_roots=(fixture.plugin_root,),
                runtime_loading_result=runtime,
            )
            failed_caller = inspect_capability_admission(
                home=fixture.app_home,
                caller_plugin_id=PROVIDER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                provider_id=legacy_provider_id,
                plugin_source_roots=(fixture.plugin_root,),
                runtime_loading_result=runtime,
            )

            self.assertEqual(admission.admission_state, "admitted")
            self.assertEqual(admission.runtime_failed_provider_validation_count, 1)
            self.assertEqual(preflight.preflight_state, "ready")
            self.assertEqual(invocation.invocation_state, "succeeded")
            self.assertEqual(failed_caller.admission_state, "unavailable")

    def test_fresh_process_restart_inspection_is_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = RuntimeFixture(Path(tmpdir))
            fixture.install_provider(runtime_source=valid_runtime_source(fixture.contract_digest))

            first = fresh_process_inspection(fixture)
            second = fresh_process_inspection(fixture)

            self.assertEqual(first, second)
            payload = json.loads(first)
            self.assertEqual(payload["loaded_plugin_count"], 1)
            self.assertEqual(payload["failed_provider_validation_count"], 0)
            self.assertEqual(payload["sidecars"][0]["provider_id"], PROVIDER_ID)
            self.assertEqual(
                payload["sidecars"][0]["contract_digest"],
                fixture.contract_digest,
            )

    def test_inspection_exposes_only_contract_and_runtime_identities(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = RuntimeFixture(Path(tmpdir))
            fixture.install_provider(runtime_source=valid_runtime_source(fixture.contract_digest))

            inspection = fixture.inspect()

            self.assertEqual(inspection.provider_contract_sidecar_count, 1)
            sidecar_payload = asdict(inspection.provider_contract_sidecars[0])
            self.assertTrue(
                all(not result.provider_contract_sidecars for result in inspection.plugin_results)
            )
            self.assertEqual(
                set(sidecar_payload),
                {
                    "provider_id",
                    "provider_plugin_id",
                    "capability_name",
                    "activated_manifest_digest",
                    "runtime_artifact_revision",
                    "steward_plugin_id",
                    "contract_id",
                    "contract_digest",
                },
            )
            serialized_inspection = repr(inspection)
            for secret_body in (
                RUNTIME_BYTES_MARKER,
                PROFILE_BODY_MARKER,
                REQUEST_SCHEMA_MARKER,
                RESPONSE_SCHEMA_MARKER,
            ):
                self.assertNotIn(secret_body, serialized_inspection)
                self.assertNotIn(secret_body, json.dumps(sidecar_payload, sort_keys=True))
            for forbidden_field in (
                "artifact_bytes",
                "semantic_profile_document",
                "request_schema",
                "response_schema",
            ):
                self.assertNotIn(forbidden_field, sidecar_payload)

    def test_runtime_identity_inspection_enforces_record_and_byte_budgets(self) -> None:
        exact_records = tuple(
            IdentityValue("x") for _ in range(queries.RUNTIME_INSPECTION_IDENTITY_RECORD_LIMIT)
        )
        selected, omitted = queries.bounded_runtime_identity_records(
            exact_records,
            field_names=("value",),
        )
        self.assertEqual(len(selected), len(exact_records))
        self.assertEqual(omitted, 0)

        selected, omitted = queries.bounded_runtime_identity_records(
            (*exact_records, IdentityValue("x")),
            field_names=("value",),
        )
        self.assertEqual(len(selected), len(exact_records))
        self.assertEqual(omitted, 1)

        byte_limit = queries.RUNTIME_INSPECTION_IDENTITY_BYTE_LIMIT
        selected, omitted = queries.bounded_runtime_identity_records(
            (IdentityValue("a" * byte_limit), IdentityValue("b")),
            field_names=("value",),
        )
        self.assertEqual(selected, (IdentityValue("a" * byte_limit),))
        self.assertEqual(omitted, 1)

        selected, omitted = queries.bounded_runtime_identity_records(
            (IdentityValue("a" * (byte_limit + 1)), IdentityValue("b")),
            field_names=("value",),
        )
        self.assertEqual(selected, (IdentityValue("b"),))
        self.assertEqual(omitted, 1)

    def assert_single_loaded_provider(self, result: Any, *, provider_id: str) -> None:
        plugin_result = plugin_result_for(result, PROVIDER_PLUGIN_ID)
        self.assertIs(plugin_result.state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(
            tuple(item.provider_id for item in result.active_capabilities.descriptors()),
            (provider_id,),
        )
        self.assertEqual(
            tuple(handler.provider_id for handler in result.provider_handlers),
            (provider_id,),
        )

    def assert_failed_without_publication(
        self,
        result: Any,
        *,
        expected_detail: str,
    ) -> None:
        plugin_result = plugin_result_for(result, PROVIDER_PLUGIN_ID)
        self.assertIs(plugin_result.state, PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION)
        self.assertIn(expected_detail, plugin_result.detail)
        self.assertEqual(plugin_result.provider_contract_sidecars, ())
        self.assertEqual(result.provider_contract_sidecars, ())
        self.assertEqual(result.provider_handlers, ())
        self.assertEqual(result.active_capabilities.descriptors(), ())

    def assert_failed_import_without_publication(
        self,
        result: Any,
        expected_detail: str,
    ) -> None:
        plugin_result = plugin_result_for(result, PROVIDER_PLUGIN_ID)
        self.assertIs(plugin_result.state, PluginRuntimeLoadState.FAILED_IMPORT)
        self.assertIn(expected_detail, plugin_result.detail)
        self.assertEqual(result.provider_contract_sidecars, ())
        self.assertEqual(result.provider_handlers, ())
        self.assertEqual(result.active_capabilities.descriptors(), ())


if __name__ == "__main__":
    unittest.main()

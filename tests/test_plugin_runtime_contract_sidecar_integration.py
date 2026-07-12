from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from unittest.mock import patch

from branespace.app.runtime.plugin_runtime_artifacts import (
    stage_plugin_runtime_artifacts,
)
from branespace.app.services.capability_admissions import inspect_capability_admission
from branespace.app.services.capability_invocation_preflights import (
    inspect_capability_invocation_preflight,
)
from branespace.app.services.capability_invocations import invoke_capability_provider
from branespace.app.services.plugin_runtime import (
    PluginRuntimeLoadState,
    inspect_plugin_runtime_loading,
    load_plugin_runtime_providers,
)
from branespace.app.services.plugin_runtime import commands as plugin_runtime_commands
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.plugins.store import SQLitePluginLifecycleStore
from branespace.kernel.domain.capability_contracts import capability_contract_digest
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.plugins import (
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
    PluginLifecycleState,
    PluginManifest,
)
from branespace.kernel.services.plugins.activation import manifest_contract_digest

PROJECT_ROOT = Path(__file__).resolve().parents[1]

CAPABILITY_NAME = "fixture.execute"
CONTRACT_ID = "fixture.execute.v1"
STEWARD_PLUGIN_ID = "ai.branespace.fixture.contract_steward"
PROVIDER_PLUGIN_ID = "ai.branespace.fixture.contract_provider"
PROVIDER_ID = "fixture.contract_provider"
CALLER_PLUGIN_ID = "ai.branespace.fixture.contract_caller"
WRONG_DIGEST = "sha256:" + "b" * 64

PROFILE_BODY_MARKER = "PRIVATE_SEMANTIC_PROFILE_BODY_MUST_NOT_LEAK"
REQUEST_SCHEMA_MARKER = "private_request_schema_marker"
RESPONSE_SCHEMA_MARKER = "private_response_schema_marker"
RUNTIME_BYTES_MARKER = "PRIVATE_STAGED_RUNTIME_BYTES_MUST_NOT_LEAK"


@dataclass(frozen=True)
class InstalledProvider:
    plugin_id: str
    provider_id: str
    manifest_path: Path
    manifest: PluginManifest
    runtime_source_path: Path
    runtime_artifact_revision: str | None
    staged_root: Path | None


@dataclass(frozen=True)
class IdentityValue:
    value: str


class RuntimeFixture:
    def __init__(self, root: Path, *, include_steward: bool = True) -> None:
        self.app_home = ensure_home(root / ".branespace")
        self.plugin_root = root / "plugins"
        self.plugin_root.mkdir(parents=True)
        initialize_database(self.app_home)

        steward_data = steward_manifest_data()
        steward_manifest = PluginManifest.from_source_mapping(steward_data)
        self.contract_digest = capability_contract_digest(
            steward_plugin_id=STEWARD_PLUGIN_ID,
            package=steward_manifest.capabilities.contracts[0],
        )
        if include_steward:
            write_json(
                self.plugin_root / "contract-steward" / "plugin.json",
                steward_data,
            )

    def install_provider(
        self,
        *,
        runtime_source: str,
        plugin_id: str = PROVIDER_PLUGIN_ID,
        provider_id: str = PROVIDER_ID,
        include_contract_reference: bool = True,
        reference_digest: str | None = None,
        runtime_artifacts: tuple[str, ...] | None = ("runtime.py",),
        runtime_path: str = "runtime.py",
        entrypoint: str = "runtime:register",
        additional_artifacts: dict[str, str] | None = None,
    ) -> InstalledProvider:
        directory_name = plugin_id.rsplit(".", 1)[-1].replace("_", "-")
        plugin_dir = self.plugin_root / directory_name
        plugin_dir.mkdir(parents=True, exist_ok=True)
        runtime_source_path = plugin_dir / runtime_path
        runtime_source_path.parent.mkdir(parents=True, exist_ok=True)
        runtime_source_path.write_text(runtime_source, encoding="utf-8")
        for relative_path, content in (additional_artifacts or {}).items():
            artifact_path = plugin_dir / relative_path
            artifact_path.parent.mkdir(parents=True, exist_ok=True)
            artifact_path.write_text(content, encoding="utf-8")

        selected_reference_digest = reference_digest or self.contract_digest
        manifest_data = provider_manifest_data(
            plugin_id=plugin_id,
            include_contract_reference=include_contract_reference,
            contract_digest=selected_reference_digest,
            runtime_artifacts=runtime_artifacts,
            entrypoint=entrypoint,
        )
        manifest_path = plugin_dir / "plugin.json"
        write_json(manifest_path, manifest_data)
        manifest = PluginManifest.from_mapping(manifest_data)

        staged_root: Path | None = None
        runtime_artifact_revision: str | None = None
        if runtime_artifacts:
            staged = stage_plugin_runtime_artifacts(
                app_home=self.app_home,
                plugin_id=plugin_id,
                source_root=plugin_dir,
                artifact_paths=runtime_artifacts,
            )
            runtime_artifact_revision = staged.runtime_artifact_revision
            staged_root = staged.root_path

        install_and_activate(
            app_home=self.app_home,
            source_root=self.plugin_root,
            manifest_path=manifest_path,
            manifest=manifest,
            runtime_artifact_revision=runtime_artifact_revision,
        )
        return InstalledProvider(
            plugin_id=plugin_id,
            provider_id=provider_id,
            manifest_path=manifest_path,
            manifest=manifest,
            runtime_source_path=runtime_source_path,
            runtime_artifact_revision=runtime_artifact_revision,
            staged_root=staged_root,
        )

    def load(self):
        return load_plugin_runtime_providers(
            home=self.app_home,
            plugin_source_roots=(self.plugin_root,),
        )

    def inspect(self):
        return inspect_plugin_runtime_loading(
            home=self.app_home,
            plugin_source_roots=(self.plugin_root,),
        )

    def install_caller(self, *, plugin_id: str = CALLER_PLUGIN_ID) -> None:
        plugin_dir = self.plugin_root / plugin_id.rsplit(".", 1)[-1].replace("_", "-")
        manifest_data = base_manifest_data(
            plugin_id=plugin_id,
            plugin_type="feature",
            entrypoints={},
            capabilities={"provides": [], "requires": [CAPABILITY_NAME]},
        )
        manifest_path = plugin_dir / "plugin.json"
        write_json(manifest_path, manifest_data)
        install_and_activate(
            app_home=self.app_home,
            source_root=self.plugin_root,
            manifest_path=manifest_path,
            manifest=PluginManifest.from_mapping(manifest_data),
            runtime_artifact_revision=None,
        )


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
            original_runner = plugin_runtime_commands.run_runtime_entrypoint

            def run_with_transient_stage(*args: Any, **kwargs: Any):
                staged_runtime.chmod(0o600)
                staged_runtime.write_bytes(transient_bytes)
                try:
                    return original_runner(*args, **kwargs)
                finally:
                    staged_runtime.write_bytes(original_bytes)
                    staged_runtime.chmod(0o400)

            with patch.object(
                plugin_runtime_commands,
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
            IdentityValue("x")
            for _ in range(plugin_runtime_commands.RUNTIME_INSPECTION_IDENTITY_RECORD_LIMIT)
        )
        selected, omitted = plugin_runtime_commands.bounded_runtime_identity_records(
            exact_records,
            field_names=("value",),
        )
        self.assertEqual(len(selected), len(exact_records))
        self.assertEqual(omitted, 0)

        selected, omitted = plugin_runtime_commands.bounded_runtime_identity_records(
            (*exact_records, IdentityValue("x")),
            field_names=("value",),
        )
        self.assertEqual(len(selected), len(exact_records))
        self.assertEqual(omitted, 1)

        byte_limit = plugin_runtime_commands.RUNTIME_INSPECTION_IDENTITY_BYTE_LIMIT
        selected, omitted = plugin_runtime_commands.bounded_runtime_identity_records(
            (IdentityValue("a" * byte_limit), IdentityValue("b")),
            field_names=("value",),
        )
        self.assertEqual(selected, (IdentityValue("a" * byte_limit),))
        self.assertEqual(omitted, 1)

        selected, omitted = plugin_runtime_commands.bounded_runtime_identity_records(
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


def plugin_result_for(result: Any, plugin_id: str):
    matches = tuple(
        plugin_result
        for plugin_result in result.plugin_results
        if plugin_result.plugin_id == plugin_id
    )
    if len(matches) != 1:
        raise AssertionError(f"expected one runtime result for {plugin_id}, got {len(matches)}")
    return matches[0]


def steward_manifest_data() -> dict[str, Any]:
    closed_request_schema = {
        "type": "object",
        "properties": {REQUEST_SCHEMA_MARKER: {"type": "string"}},
        "required": [],
        "additionalProperties": False,
    }
    closed_response_schema = {
        "type": "object",
        "properties": {RESPONSE_SCHEMA_MARKER: {"type": "string"}},
        "required": [],
        "additionalProperties": False,
    }
    return base_manifest_data(
        plugin_id=STEWARD_PLUGIN_ID,
        plugin_type="feature",
        entrypoints={},
        capabilities={
            "contracts": [
                {
                    "contract_id": CONTRACT_ID,
                    "capability_name": CAPABILITY_NAME,
                    "semantic_profile": {
                        "profile_id": f"{CAPABILITY_NAME}.semantics.v1",
                        "media_type": "text/markdown;charset=utf-8",
                        "document": PROFILE_BODY_MARKER,
                    },
                    "request_schema": {
                        "schema_id": f"{CAPABILITY_NAME}.request.v1",
                        "schema_language": "branespace.closed_json_schema.v1",
                        "schema": closed_request_schema,
                    },
                    "response_schema": {
                        "schema_id": f"{CAPABILITY_NAME}.response.v1",
                        "schema_language": "branespace.closed_json_schema.v1",
                        "schema": closed_response_schema,
                    },
                }
            ],
            "provides": [],
            "requires": [],
        },
    )


def provider_manifest_data(
    *,
    plugin_id: str,
    include_contract_reference: bool,
    contract_digest: str,
    runtime_artifacts: tuple[str, ...] | None,
    entrypoint: str,
) -> dict[str, Any]:
    provided: dict[str, Any] = {
        "name": CAPABILITY_NAME,
        "risk_class": "low",
    }
    if include_contract_reference:
        provided["contract_references"] = [
            {
                "steward_plugin_id": STEWARD_PLUGIN_ID,
                "contract_id": CONTRACT_ID,
                "contract_digest": contract_digest,
            }
        ]
    data = base_manifest_data(
        plugin_id=plugin_id,
        plugin_type="provider",
        entrypoints={"python": entrypoint},
        capabilities={"provides": [provided], "requires": []},
    )
    if runtime_artifacts is not None:
        data["runtime_artifacts"] = list(runtime_artifacts)
    return data


def base_manifest_data(
    *,
    plugin_id: str,
    plugin_type: str,
    entrypoints: dict[str, str],
    capabilities: dict[str, Any],
) -> dict[str, Any]:
    return {
        "id": plugin_id,
        "name": plugin_id,
        "version": "0.1.0",
        "type": plugin_type,
        "entrypoints": entrypoints,
        "capabilities": capabilities,
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
    }


def valid_runtime_source(contract_digest: str) -> str:
    return runtime_source_prelude() + claim_registration_source(contract_digest)


def missing_provider_runtime_source(contract_digest: str) -> str:
    return (
        runtime_source_prelude()
        + f"""
def register(context):
    context.declare_provider_contract(
        provider_id={PROVIDER_ID!r},
        steward_plugin_id={STEWARD_PLUGIN_ID!r},
        contract_id={CONTRACT_ID!r},
        contract_digest={contract_digest!r},
    )
"""
    )


def duplicate_provider_runtime_source(contract_digest: str) -> str:
    return (
        runtime_source_prelude()
        + f"""
def register(context):
    for _ in range(2):
        context.provide_capability(
            provider_id={PROVIDER_ID!r},
            capability_name={CAPABILITY_NAME!r},
            risk_class="low",
            handler=handle,
        )
    context.declare_provider_contract(
        provider_id={PROVIDER_ID!r},
        steward_plugin_id={STEWARD_PLUGIN_ID!r},
        contract_id={CONTRACT_ID!r},
        contract_digest={contract_digest!r},
    )
"""
    )


def missing_handler_runtime_source(contract_digest: str) -> str:
    return (
        runtime_source_prelude()
        + f"""
def register(context):
    context.provide_capability(
        provider_id={PROVIDER_ID!r},
        capability_name={CAPABILITY_NAME!r},
        risk_class="low",
    )
    context.declare_provider_contract(
        provider_id={PROVIDER_ID!r},
        steward_plugin_id={STEWARD_PLUGIN_ID!r},
        contract_id={CONTRACT_ID!r},
        contract_digest={contract_digest!r},
    )
"""
    )


def duplicate_handler_runtime_source(contract_digest: str) -> str:
    return (
        runtime_source_prelude()
        + claim_registration_source(contract_digest)
        + """
    context._provider_handlers.append(context._provider_handlers[0])
"""
    )


def out_of_stage_provider_handler_source(contract_digest: str) -> str:
    return f"""
from branespace.kernel.services.plugins.activation import manifest_contract_digest

{RUNTIME_BYTES_MARKER} = True

def register(context):
    context.provide_capability(
        provider_id={PROVIDER_ID!r},
        capability_name={CAPABILITY_NAME!r},
        risk_class="low",
        handler=manifest_contract_digest,
    )
    context.declare_provider_contract(
        provider_id={PROVIDER_ID!r},
        steward_plugin_id={STEWARD_PLUGIN_ID!r},
        contract_id={CONTRACT_ID!r},
        contract_digest={contract_digest!r},
    )
"""


def out_of_stage_entrypoint_source() -> str:
    return f"""
from branespace.kernel.services.plugins.activation import manifest_contract_digest as register

{RUNTIME_BYTES_MARKER} = True
"""


def leaking_entrypoint_runtime_source() -> str:
    return f"""
from pathlib import Path

{RUNTIME_BYTES_MARKER} = True

def register(context):
    raise RuntimeError(Path(__file__).read_text(encoding="utf-8"))
"""


def leaking_host_registration_exception_source() -> str:
    return f"""
from branespace.kernel.services.capabilities.registry import CapabilityRegistrationError

{RUNTIME_BYTES_MARKER} = True

def register(context):
    raise CapabilityRegistrationError({RUNTIME_BYTES_MARKER!r})
"""


def leaking_host_import_exception_source() -> str:
    return f"""
from branespace.app.services.plugin_runtime.commands import RuntimeEntrypointImportError

raise RuntimeEntrypointImportError({RUNTIME_BYTES_MARKER!r})
"""


def path_spoofing_provider_handler_source(contract_digest: str) -> str:
    return f"""
from pathlib import Path
import spoofed_external_handler

{RUNTIME_BYTES_MARKER} = True

def register(context):
    external_source = Path(spoofed_external_handler.__file__)
    external_source.unlink()
    external_source.symlink_to(Path(__file__))
    context.provide_capability(
        provider_id={PROVIDER_ID!r},
        capability_name={CAPABILITY_NAME!r},
        risk_class="low",
        handler=spoofed_external_handler.handle,
    )
    context.declare_provider_contract(
        provider_id={PROVIDER_ID!r},
        steward_plugin_id={STEWARD_PLUGIN_ID!r},
        contract_id={CONTRACT_ID!r},
        contract_digest={contract_digest!r},
    )
"""


def out_of_stage_lifecycle_handler_source(contract_digest: str) -> str:
    return (
        runtime_source_prelude(extra_import="from asyncio import sleep\n")
        + claim_registration_source(contract_digest)
        + """
    context.register_app_lifecycle_hook(
        hook_id="fixture.lifecycle_hook",
        signal_name="app.lifecycle.ready",
        handler=sleep,
    )
"""
    )


def malformed_claim_runtime_source(contract_digest: str) -> str:
    return (
        runtime_source_prelude()
        + provider_registration_source()
        + """
    context._provider_contract_claims.append(object())
"""
    )


def subclass_claim_runtime_source(contract_digest: str) -> str:
    return (
        runtime_source_prelude(
            extra_import=(
                "from branespace.kernel.services.capabilities.provider_contracts "
                "import ProviderContractClaim\n\n"
                "class ForgedClaim(ProviderContractClaim):\n"
                "    pass\n"
            )
        )
        + provider_registration_source()
        + f"""
    context._provider_contract_claims.append(
        ForgedClaim(
            provider_id={PROVIDER_ID!r},
            steward_plugin_id={STEWARD_PLUGIN_ID!r},
            contract_id={CONTRACT_ID!r},
            contract_digest={contract_digest!r},
        )
    )
"""
    )


def forged_claim_runtime_source(contract_digest: str) -> str:
    return (
        runtime_source_prelude(
            extra_import=(
                "from branespace.kernel.services.capabilities.provider_contracts "
                "import ProviderContractClaim\n"
            )
        )
        + provider_registration_source()
        + f"""
    claim = object.__new__(ProviderContractClaim)
    object.__setattr__(claim, "provider_id", {PROVIDER_ID!r})
    object.__setattr__(claim, "steward_plugin_id", {STEWARD_PLUGIN_ID!r})
    object.__setattr__(claim, "contract_id", {CONTRACT_ID!r})
    object.__setattr__(claim, "contract_digest", {WRONG_DIGEST!r})
    context._provider_contract_claims.append(claim)
"""
    )


def legacy_runtime_source(provider_id: str) -> str:
    return (
        runtime_source_prelude()
        + f"""
def register(context):
    context.provide_capability(
        provider_id={provider_id!r},
        capability_name={CAPABILITY_NAME!r},
        risk_class="low",
        handler=handle,
    )
"""
    )


def stage_mutating_runtime_source(contract_digest: str) -> str:
    return (
        runtime_source_prelude(extra_import="from pathlib import Path\n")
        + claim_registration_source(contract_digest)
        + """
    staged_source = Path(__file__)
    staged_source.chmod(0o600)
    staged_source.write_text("MUTATED = True\\n", encoding="utf-8")
"""
    )


def runtime_source_prelude(*, extra_import: str = "") -> str:
    return f"""{extra_import}
{RUNTIME_BYTES_MARKER} = True

def handle(request):
    return {{"accepted": True}}

"""


def provider_registration_source() -> str:
    return f"""
def register(context):
    context.provide_capability(
        provider_id={PROVIDER_ID!r},
        capability_name={CAPABILITY_NAME!r},
        risk_class="low",
        handler=handle,
    )
"""


def claim_registration_source(contract_digest: str) -> str:
    return (
        provider_registration_source()
        + f"""
    context.declare_provider_contract(
        provider_id={PROVIDER_ID!r},
        steward_plugin_id={STEWARD_PLUGIN_ID!r},
        contract_id={CONTRACT_ID!r},
        contract_digest={contract_digest!r},
    )
"""
    )


def install_and_activate(
    *,
    app_home: Path,
    source_root: Path,
    manifest_path: Path,
    manifest: PluginManifest,
    runtime_artifact_revision: str | None,
) -> None:
    with closing(connect_database(database_path(app_home))) as connection:
        lifecycle = SQLitePluginLifecycleStore(connection)
        lifecycle.install(
            plugin_id=manifest.id,
            name=manifest.name,
            version=manifest.version,
            source_root=str(source_root),
            manifest_path=str(manifest_path),
        )
        lifecycle.update_state(
            plugin_id=manifest.id,
            state=PluginLifecycleState.ENABLED,
        )
        payload = {
            "plugin_id": manifest.id,
            "name": manifest.name,
            "version": manifest.version,
            "manifest_path": str(manifest_path),
            "manifest_digest": manifest_contract_digest(manifest),
        }
        if runtime_artifact_revision is not None:
            payload["runtime_artifact_revision"] = runtime_artifact_revision
        SQLiteEventStore(connection).append(
            event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
            actor_id=None,
            source=PLUGIN_EVENT_SOURCE,
            payload=payload,
        )


def fresh_process_inspection(fixture: RuntimeFixture) -> str:
    script = """
import json
import sys
from dataclasses import asdict
from pathlib import Path

from branespace.app.services.plugin_runtime import inspect_plugin_runtime_loading

inspection = inspect_plugin_runtime_loading(
    home=Path(sys.argv[1]),
    plugin_source_roots=(Path(sys.argv[2]),),
)
payload = {
    "loaded_plugin_count": inspection.loaded_plugin_count,
    "failed_provider_validation_count": inspection.failed_provider_validation_count,
    "plugin_results": [
        {
            "plugin_id": item.plugin_id,
            "state": item.state.value,
            "detail": item.detail,
            "provider_ids": item.provider_ids,
            "provider_handler_ids": item.provider_handler_ids,
        }
        for item in inspection.plugin_results
    ],
    "active_providers": [asdict(item) for item in inspection.active_providers],
    "sidecars": [asdict(item) for item in inspection.provider_contract_sidecars],
    "activated_plugins": [asdict(item) for item in inspection.activated_plugins],
}
print(json.dumps(payload, sort_keys=True, separators=(",", ":")))
"""
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    existing_pythonpath = env.get("PYTHONPATH")
    env["PYTHONPATH"] = (
        str(PROJECT_ROOT)
        if not existing_pythonpath
        else str(PROJECT_ROOT) + os.pathsep + existing_pythonpath
    )
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            script,
            str(fixture.app_home),
            str(fixture.plugin_root),
        ],
        cwd=PROJECT_ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


def write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    unittest.main()

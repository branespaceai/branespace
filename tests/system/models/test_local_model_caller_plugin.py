from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadState,
    load_plugin_runtime_providers,
)
from branespace.app.services.models.inference import (
    grant_model_inference_authority,
    invoke_local_model_inference,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from tests.support.models.scoped_authority import (
    SCOPED_MODEL_DATA_EGRESS_CLASS,
    SCOPED_MODEL_PROVIDER_CLASS,
    SCOPED_MODEL_PROVIDER_ID,
    SCOPED_MODEL_PROVIDER_PLUGIN_ID,
    write_scoped_model_provider_fixture,
)
from tests.support.plugins.catalog import conformance_plugin_directory
from tests.support.plugins.lifecycle import (
    LOCAL_MODEL_CALLER_PLUGIN_ID,
    install_enable_activate_plugin,
)
from tests.support.substrate.home import initialized_home

LOCAL_MODEL_CALLER_PLUGIN_DIR = conformance_plugin_directory("core.local_model_caller")


class LocalModelCallerPluginTests(unittest.TestCase):
    def test_repo_manifest_is_source_only_model_caller_contract(self) -> None:
        manifest_path = LOCAL_MODEL_CALLER_PLUGIN_DIR / "plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

        self.assertEqual(
            sorted(path.name for path in LOCAL_MODEL_CALLER_PLUGIN_DIR.iterdir()),
            ["plugin.json"],
        )
        self.assertEqual(manifest["id"], LOCAL_MODEL_CALLER_PLUGIN_ID)
        self.assertEqual(manifest["name"], "Local Model Caller")
        self.assertEqual(manifest["version"], "0.1.0")
        self.assertEqual(manifest["type"], "feature")
        self.assertEqual(manifest["entrypoints"], {})
        self.assertEqual(manifest["capabilities"]["provides"], [])
        self.assertEqual(manifest["capabilities"]["requires"], [MODEL_INFER_CAPABILITY_NAME])
        self.assertEqual(manifest["brane_types"], [])
        self.assertEqual(manifest["relation_types"], [])
        self.assertEqual(manifest["event_types"], [])
        self.assertEqual(manifest["projections"], [])
        self.assertEqual(manifest["streams"], [])
        self.assertEqual(manifest["migrations"], [])
        self.assertEqual(manifest["settings_schema"], {})
        self.assertNotIn("connection_types", manifest)

    def test_activated_source_only_caller_contributes_model_infer_requirement(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = local_model_caller_scoped_fixture(root)

            runtime = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_source_root,),
            )
            caller_result = next(
                result
                for result in runtime.plugin_results
                if result.plugin_id == LOCAL_MODEL_CALLER_PLUGIN_ID
            )

            self.assertEqual(
                caller_result.state,
                PluginRuntimeLoadState.SKIPPED_NO_RUNTIME_ENTRYPOINT,
            )
            self.assertTrue(runtime.active_capabilities.has_plugin(LOCAL_MODEL_CALLER_PLUGIN_ID))
            self.assertTrue(
                runtime.active_capabilities.plugin_requires(
                    LOCAL_MODEL_CALLER_PLUGIN_ID,
                    MODEL_INFER_CAPABILITY_NAME,
                )
            )
            self.assertEqual(
                runtime.active_capabilities.required_by_plugin(LOCAL_MODEL_CALLER_PLUGIN_ID),
                (MODEL_INFER_CAPABILITY_NAME,),
            )

    def test_source_only_caller_does_not_contribute_runtime_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = local_model_caller_scoped_fixture(root)

            runtime = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(
                runtime.active_capabilities.provided_by_plugin(LOCAL_MODEL_CALLER_PLUGIN_ID),
                (),
            )
            self.assertFalse(
                any(
                    handler.provider_plugin_id == LOCAL_MODEL_CALLER_PLUGIN_ID
                    for handler in runtime.provider_handlers
                )
            )
            self.assertFalse(
                any(
                    authority.provider_plugin_id == LOCAL_MODEL_CALLER_PLUGIN_ID
                    for authority in runtime.model_inference_authorities
                )
            )
            self.assertFalse(
                any(
                    hook.hook_plugin_id == LOCAL_MODEL_CALLER_PLUGIN_ID
                    for hook in runtime.app_lifecycle_hooks
                )
            )
            self.assertFalse(
                any(
                    hook_handler.hook_plugin_id == LOCAL_MODEL_CALLER_PLUGIN_ID
                    for hook_handler in runtime.app_lifecycle_hook_handlers
                )
            )

    def test_model_authority_grant_accepts_source_only_local_model_caller(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = local_model_caller_scoped_fixture(root)

            result = grant_model_inference_authority(
                storage_provider=select_core_storage(app_home).conversation_storage(),
                home=app_home,
                caller_plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(result.operation, "grant")
            self.assertEqual(result.status, "active")
            self.assertEqual(result.caller_plugin_id, LOCAL_MODEL_CALLER_PLUGIN_ID)
            self.assertEqual(result.provider_id, SCOPED_MODEL_PROVIDER_ID)
            self.assertEqual(result.provider_plugin_id, SCOPED_MODEL_PROVIDER_PLUGIN_ID)
            self.assertEqual(result.provider_class, SCOPED_MODEL_PROVIDER_CLASS)
            self.assertEqual(result.data_egress_class, SCOPED_MODEL_DATA_EGRESS_CLASS)
            self.assertEqual(result.model_id, "deterministic.echo")
            self.assertFalse(result.already_granted)
            self.assertFalse(result.reactivated)

    def test_local_model_caller_invocation_requires_exact_model_authority(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, call_log_path = local_model_caller_scoped_fixture(root)

            invocation = invoke_local_model_inference(
                home=app_home,
                caller_plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                input_text="blocked",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(invocation.invocation_state, "admission_denied")
            self.assertEqual(invocation.invocation_reason, "scoped model authority grant required")
            self.assertFalse(call_log_path.exists())

    def test_exact_authority_allows_local_model_caller_invocation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, call_log_path = local_model_caller_scoped_fixture(root)
            grant_model_inference_authority(
                storage_provider=select_core_storage(app_home).conversation_storage(),
                home=app_home,
                caller_plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )

            invocation = invoke_local_model_inference(
                home=app_home,
                caller_plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                input_text="hello local caller",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(invocation.invocation_state, "succeeded")
            self.assertEqual(invocation.text_outputs, ("scoped: hello local caller",))
            self.assertEqual(call_log_path.read_text(encoding="utf-8"), "called\n")


def write_local_model_caller_manifest(source_root: Path) -> Path:
    plugin_dir = source_root / "core.local_model_caller"
    plugin_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "id": LOCAL_MODEL_CALLER_PLUGIN_ID,
        "name": "Local Model Caller",
        "version": "0.1.0",
        "type": "feature",
        "entrypoints": {},
        "capabilities": {
            "provides": [],
            "requires": [MODEL_INFER_CAPABILITY_NAME],
        },
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
    }
    manifest_path = plugin_dir / "plugin.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest_path


def local_model_caller_scoped_fixture(root: Path) -> tuple[Path, Path, Path]:
    app_home = initialized_home(root)
    plugin_source_root = root / "plugins"
    call_log_path = root / "local-model-caller-provider-calls.log"
    write_scoped_model_provider_fixture(
        plugin_source_root,
        call_log_path=call_log_path,
    )
    write_local_model_caller_manifest(plugin_source_root)
    install_enable_activate_plugin(
        app_home,
        SCOPED_MODEL_PROVIDER_PLUGIN_ID,
        plugin_source_root,
    )
    install_enable_activate_plugin(
        app_home,
        LOCAL_MODEL_CALLER_PLUGIN_ID,
        plugin_source_root,
    )
    return app_home, plugin_source_root, call_log_path


if __name__ == "__main__":
    unittest.main()

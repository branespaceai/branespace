from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.models.inference import (
    ModelInferenceAuthorityCommandError,
    grant_model_inference_authority,
    invoke_local_model_inference,
    revoke_model_inference_authority,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from tests.support.models.scoped_authority import (
    SCOPED_MODEL_CALLER_PLUGIN_ID,
    SCOPED_MODEL_CONNECTION_TYPE_ID,
    SCOPED_MODEL_DATA_EGRESS_CLASS,
    SCOPED_MODEL_PROVIDER_CLASS,
    SCOPED_MODEL_PROVIDER_ID,
    SCOPED_MODEL_PROVIDER_PLUGIN_ID,
    scoped_fixture,
)
from tests.support.plugins.lifecycle import (
    install_enable_activate_plugin,
    write_manifest,
)

NON_MODEL_CALLER_PLUGIN_ID = "ai.branespace.fixture.non_model_caller"


class ModelInferenceAuthorityCommandTests(unittest.TestCase):
    def test_grant_derives_scope_and_authorizes_matching_model(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, call_log_path = scoped_fixture(root)

            result = grant_model_inference_authority(
                storage_provider=select_core_storage(app_home).conversation_storage(),
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
                actor_id="local-user",
            )

            self.assertEqual(result.operation, "grant")
            self.assertEqual(result.caller_plugin_id, SCOPED_MODEL_CALLER_PLUGIN_ID)
            self.assertEqual(result.capability_name, MODEL_INFER_CAPABILITY_NAME)
            self.assertEqual(result.risk_class, "high")
            self.assertEqual(result.provider_id, SCOPED_MODEL_PROVIDER_ID)
            self.assertEqual(result.provider_plugin_id, SCOPED_MODEL_PROVIDER_PLUGIN_ID)
            self.assertEqual(result.provider_class, SCOPED_MODEL_PROVIDER_CLASS)
            self.assertEqual(result.model_id, "deterministic.echo")
            self.assertEqual(result.data_egress_class, SCOPED_MODEL_DATA_EGRESS_CLASS)
            self.assertEqual(result.connection_type_id, SCOPED_MODEL_CONNECTION_TYPE_ID)
            self.assertEqual(result.authority_scope_schema_id, "model.infer.authority_scope.v1")
            self.assertTrue(result.authority_scope_digest.startswith("sha256:"))
            self.assertEqual(result.status, "active")
            self.assertFalse(result.already_granted)
            self.assertFalse(result.reactivated)
            self.assertFalse(call_log_path.exists())

            invocation = invoke_local_model_inference(
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                input_text="authorized",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(invocation.invocation_state, "succeeded")
            self.assertEqual(invocation.text_outputs, ("scoped: authorized",))
            self.assertEqual(call_log_path.read_text(encoding="utf-8"), "called\n")

    def test_grant_is_model_exact_and_does_not_authorize_another_model(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, call_log_path = scoped_fixture(root)
            grant_model_inference_authority(
                storage_provider=select_core_storage(app_home).conversation_storage(),
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )

            invocation = invoke_local_model_inference(
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.other",
                input_text="blocked",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(invocation.invocation_state, "admission_denied")
            self.assertEqual(invocation.invocation_reason, "scoped model authority grant required")
            self.assertFalse(call_log_path.exists())

    def test_grant_is_idempotent_and_reactivates_revoked_authority(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)

            first = grant_model_inference_authority(
                storage_provider=select_core_storage(app_home).conversation_storage(),
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )
            second = grant_model_inference_authority(
                storage_provider=select_core_storage(app_home).conversation_storage(),
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )
            revoked = revoke_model_inference_authority(
                storage_provider=select_core_storage(app_home).conversation_storage(),
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )
            third = grant_model_inference_authority(
                storage_provider=select_core_storage(app_home).conversation_storage(),
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertFalse(first.already_granted)
            self.assertFalse(first.reactivated)
            self.assertTrue(second.already_granted)
            self.assertFalse(second.reactivated)
            self.assertTrue(revoked.grant_found)
            self.assertFalse(revoked.already_revoked)
            self.assertFalse(third.already_granted)
            self.assertTrue(third.reactivated)

    def test_revoke_derives_same_scope_and_blocks_future_invocation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, call_log_path = scoped_fixture(root)
            granted = grant_model_inference_authority(
                storage_provider=select_core_storage(app_home).conversation_storage(),
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )

            revoked = revoke_model_inference_authority(
                storage_provider=select_core_storage(app_home).conversation_storage(),
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
                actor_id="local-user",
            )

            self.assertEqual(revoked.operation, "revoke")
            self.assertEqual(revoked.authority_scope_digest, granted.authority_scope_digest)
            self.assertEqual(revoked.status, "revoked")
            self.assertTrue(revoked.grant_found)
            self.assertFalse(revoked.already_revoked)
            self.assertFalse(call_log_path.exists())

            invocation = invoke_local_model_inference(
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                input_text="blocked after revoke",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(invocation.invocation_state, "admission_denied")
            self.assertEqual(invocation.invocation_reason, "scoped model authority grant required")
            self.assertFalse(call_log_path.exists())

    def test_revoke_missing_authority_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)

            result = revoke_model_inference_authority(
                storage_provider=select_core_storage(app_home).conversation_storage(),
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(result.status, "revoked")
            self.assertFalse(result.grant_found)
            self.assertTrue(result.already_revoked)

    def test_grant_requires_active_caller_that_declares_model_infer(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)
            write_non_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, NON_MODEL_CALLER_PLUGIN_ID, plugin_source_root)

            with self.assertRaisesRegex(
                ModelInferenceAuthorityCommandError,
                "caller plugin does not require model.infer",
            ):
                grant_model_inference_authority(
                    storage_provider=select_core_storage(app_home).conversation_storage(),
                    home=app_home,
                    caller_plugin_id=NON_MODEL_CALLER_PLUGIN_ID,
                    provider_id=SCOPED_MODEL_PROVIDER_ID,
                    model_id="deterministic.echo",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=(plugin_source_root,),
                )

            with self.assertRaisesRegex(
                ModelInferenceAuthorityCommandError,
                "caller plugin is not active",
            ):
                grant_model_inference_authority(
                    storage_provider=select_core_storage(app_home).conversation_storage(),
                    home=app_home,
                    caller_plugin_id="ai.branespace.fixture.missing_caller",
                    provider_id=SCOPED_MODEL_PROVIDER_ID,
                    model_id="deterministic.echo",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=(plugin_source_root,),
                )

    def test_grant_rejects_missing_and_unscoped_model_providers(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)

            with self.assertRaisesRegex(
                ModelInferenceAuthorityCommandError,
                "model provider is not active for model.infer",
            ):
                grant_model_inference_authority(
                    storage_provider=select_core_storage(app_home).conversation_storage(),
                    home=app_home,
                    caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                    provider_id="ai.branespace.fixture.missing_provider.default",
                    model_id="deterministic.echo",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=(plugin_source_root,),
                )

            provider_id = "ai.branespace.fixture.no_authority_provider.default"
            plugin_id = "ai.branespace.fixture.no_authority_provider"
            write_model_provider_without_authority(plugin_source_root, plugin_id, provider_id)
            install_enable_activate_plugin(app_home, plugin_id, plugin_source_root)

            with self.assertRaisesRegex(
                ModelInferenceAuthorityCommandError,
                "model provider is not active for model.infer",
            ):
                grant_model_inference_authority(
                    storage_provider=select_core_storage(app_home).conversation_storage(),
                    home=app_home,
                    caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                    provider_id=provider_id,
                    model_id="deterministic.echo",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=(plugin_source_root,),
                )

    def test_grant_rejects_non_local_cli_command_origin(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)

            with self.assertRaises(ModelInferenceAuthorityCommandError):
                grant_model_inference_authority(
                    storage_provider=select_core_storage(app_home).conversation_storage(),
                    home=app_home,
                    caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                    provider_id=SCOPED_MODEL_PROVIDER_ID,
                    model_id="deterministic.echo",
                    command_origin="local.http",
                    plugin_source_roots=(plugin_source_root,),
                )


def write_non_model_caller_fixture(source_root: Path) -> Path:
    module_name = NON_MODEL_CALLER_PLUGIN_ID.rsplit(".", 1)[-1]
    plugin_dir = source_root / module_name
    write_manifest(
        plugin_dir,
        plugin_id=NON_MODEL_CALLER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[],
        requires=[],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "",
                "def register(context):",
                "    return None",
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


def write_model_provider_without_authority(
    source_root: Path,
    plugin_id: str,
    provider_id: str,
) -> Path:
    module_name = plugin_id.rsplit(".", 1)[-1]
    plugin_dir = source_root / module_name
    write_manifest(
        plugin_dir,
        plugin_id=plugin_id,
        entrypoint=f"{module_name}:register",
        provides=[{"name": MODEL_INFER_CAPABILITY_NAME, "risk_class": "high"}],
        requires=[],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME",
                "",
                "",
                "def handle_model_infer(request):",
                "    return {'ok': True}",
                "",
                "",
                "def register(context):",
                "    context.provide_capability(",
                f"        provider_id={provider_id!r},",
                "        capability_name=MODEL_INFER_CAPABILITY_NAME,",
                "        risk_class='high',",
                "        handler=handle_model_infer,",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


if __name__ == "__main__":
    unittest.main()

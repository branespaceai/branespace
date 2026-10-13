from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.governance.capabilities.invocation_traces import (
    list_capability_invocation_traces,
)
from branespace.app.services.governance.permissions.commands import grant_permission
from branespace.app.services.models.inference import (
    invoke_model_inference_with_trace,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
)
from tests.support.models.inference_provider import (
    DOWNSTREAM_MODEL_PROVIDER_ID,
    DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
    MODEL_CALLER_PLUGIN_ID,
    MODEL_PROVIDER_ID,
    MODEL_PROVIDER_PLUGIN_ID,
    grant_model_infer,
    grant_scoped_model_infer,
    model_request,
    write_model_caller_fixture,
    write_model_provider_fixture,
)
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import initialized_home, sqlite_storage_provider

DELEGATED_MODEL_INFERENCE_RELATION_TYPE = "core.model_invocation.delegated_model_inference"


class ModelInferenceInvocationTests(unittest.TestCase):
    def test_bound_model_delegation_requires_downstream_binding(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            primary_call_log_path = root / "primary-model-provider-calls.log"
            downstream_call_log_path = root / "downstream-model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=primary_call_log_path,
                delegate_to_bound_model=True,
                requires_model_infer=True,
            )
            write_model_provider_fixture(
                plugin_source_root,
                plugin_dir_name="downstream_model_provider",
                plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                call_log_path=downstream_call_log_path,
            )
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_model_infer(app_home)
            grant_model_infer(app_home, caller_plugin_id=MODEL_PROVIDER_PLUGIN_ID)

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("no downstream"),
                provider_id=MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )
            primary_call_log_exists = primary_call_log_path.exists()
            downstream_call_log_exists = downstream_call_log_path.exists()

        self.assertEqual(traced.invocation_result.invocation_state, "not_routed")
        self.assertEqual(
            traced.invocation_result.invocation_reason,
            "required downstream provider must be selected explicitly by the host.",
        )
        self.assertFalse(primary_call_log_exists)
        self.assertFalse(downstream_call_log_exists)

    def test_bound_model_delegation_rejects_provider_override_argument(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            primary_call_log_path = root / "primary-model-provider-calls.log"
            downstream_call_log_path = root / "downstream-model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=primary_call_log_path,
                delegate_with_provider_override=True,
                requires_model_infer=True,
            )
            write_model_provider_fixture(
                plugin_source_root,
                plugin_dir_name="downstream_model_provider",
                plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                call_log_path=downstream_call_log_path,
            )
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_model_infer(app_home)
            grant_model_infer(app_home, caller_plugin_id=MODEL_PROVIDER_PLUGIN_ID)

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("override denied"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )
            primary_call_log_text = primary_call_log_path.read_text(encoding="utf-8")
            downstream_call_log_exists = downstream_call_log_path.exists()

        self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
        self.assertEqual(primary_call_log_text, "called\n")
        self.assertFalse(downstream_call_log_exists)

    def test_bound_model_delegation_rejects_child_model_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            primary_call_log_path = root / "primary-model-provider-calls.log"
            downstream_call_log_path = root / "downstream-model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=primary_call_log_path,
                delegate_with_model_override=True,
                requires_model_infer=True,
            )
            write_model_provider_fixture(
                plugin_source_root,
                plugin_dir_name="downstream_model_provider",
                plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                call_log_path=downstream_call_log_path,
            )
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                MODEL_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                MODEL_CALLER_PLUGIN_ID,
                plugin_source_root,
            )
            grant_model_infer(app_home)
            grant_model_infer(
                app_home,
                caller_plugin_id=MODEL_PROVIDER_PLUGIN_ID,
            )

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("model override denied"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
            self.assertEqual(
                primary_call_log_path.read_text(encoding="utf-8"),
                "called\n",
            )
            self.assertFalse(downstream_call_log_path.exists())

    def test_original_caller_requires_exact_downstream_model_authority(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            primary_call_log_path = root / "primary-model-provider-calls.log"
            downstream_call_log_path = root / "downstream-model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=primary_call_log_path,
                delegate_to_bound_model=True,
                requires_model_infer=True,
            )
            write_model_provider_fixture(
                plugin_source_root,
                plugin_dir_name="downstream_model_provider",
                plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                call_log_path=downstream_call_log_path,
            )
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                MODEL_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                MODEL_CALLER_PLUGIN_ID,
                plugin_source_root,
            )
            grant_permission(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            grant_scoped_model_infer(
                app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                provider_id=MODEL_PROVIDER_ID,
                provider_plugin_id=MODEL_PROVIDER_PLUGIN_ID,
                provider_class="composite_model",
                data_egress_class="delegated",
                connection_type_id=None,
            )
            grant_model_infer(
                app_home,
                caller_plugin_id=MODEL_PROVIDER_PLUGIN_ID,
            )

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("original caller lacks downstream grant"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(traced.invocation_result.invocation_state, "admission_denied")
            self.assertEqual(
                traced.invocation_result.invocation_reason,
                "scoped model authority grant required",
            )
            self.assertFalse(primary_call_log_path.exists())
            self.assertFalse(downstream_call_log_path.exists())

    def test_bound_model_delegation_checks_delegator_model_authority(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            primary_call_log_path = root / "primary-model-provider-calls.log"
            downstream_call_log_path = root / "downstream-model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=primary_call_log_path,
                delegate_to_bound_model=True,
                requires_model_infer=True,
            )
            write_model_provider_fixture(
                plugin_source_root,
                plugin_dir_name="downstream_model_provider",
                plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                call_log_path=downstream_call_log_path,
            )
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_model_infer(app_home)

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("delegator lacks grant"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )
            traces = list_capability_invocation_traces(
                storage_provider=sqlite_storage_provider(app_home), home=app_home
            ).traces
            primary_call_log_text = primary_call_log_path.read_text(encoding="utf-8")
            downstream_call_log_exists = downstream_call_log_path.exists()

        invocation = traced.invocation_result
        self.assertEqual(invocation.invocation_state, "provider_failed")
        self.assertIsNone(invocation.response_envelope)
        self.assertEqual(primary_call_log_text, "called\n")
        self.assertFalse(downstream_call_log_exists)
        self.assertEqual(traces[-2].caller_plugin_id, MODEL_PROVIDER_PLUGIN_ID)
        self.assertEqual(traces[-2].selected_provider_id, DOWNSTREAM_MODEL_PROVIDER_ID)
        self.assertEqual(traces[-2].invocation_state, "admission_denied")

    def test_bound_model_delegation_rejects_nested_delegation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            primary_call_log_path = root / "primary-model-provider-calls.log"
            downstream_call_log_path = root / "downstream-model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=primary_call_log_path,
                delegate_to_bound_model=True,
                requires_model_infer=True,
            )
            write_model_provider_fixture(
                plugin_source_root,
                plugin_dir_name="downstream_model_provider",
                plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                call_log_path=downstream_call_log_path,
                delegate_to_bound_model=True,
                requires_model_infer=True,
            )
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_model_infer(app_home)
            grant_model_infer(app_home, caller_plugin_id=MODEL_PROVIDER_PLUGIN_ID)
            grant_model_infer(
                app_home,
                caller_plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
            )

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("nested denied"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )
            primary_call_log_text = primary_call_log_path.read_text(encoding="utf-8")
            downstream_call_log_exists = downstream_call_log_path.exists()

        invocation = traced.invocation_result
        self.assertEqual(invocation.invocation_state, "provider_failed")
        self.assertIsNone(invocation.response_envelope)
        self.assertEqual(primary_call_log_text, "called\n")
        self.assertFalse(downstream_call_log_exists)


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from branespace.app.services.capability_invocation_traces import (
    list_capability_invocation_traces,
)
from branespace.app.services.model_inference import (
    MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE,
    MODEL_INFER_PRIMARY_PROVIDER_ROLE,
    ModelInferenceDownstreamProviderRequirementDeclaration,
    ModelInferenceProviderBindingContext,
    ModelInferenceProviderBindingContextBinding,
    invoke_model_inference_with_trace,
    invoke_prepared_model_inference_provider,
    prepare_model_inference_provider_invocation,
)
from branespace.app.services.permissions.commands import grant_permission
from branespace.app.services.plugins.commands import disable_plugin
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_REQUEST_SCHEMA_ID,
    MODEL_INFER_RESPONSE_SCHEMA_ID,
)
from tests.test_capability_admission_inspection import (
    initialized_home,
    install_enable_activate_plugin,
    write_manifest,
)

MODEL_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.model_provider"
MODEL_PROVIDER_ID = "ai.branespace.fixture.model_provider.default"
DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.downstream_model_provider"
DOWNSTREAM_MODEL_PROVIDER_ID = "ai.branespace.fixture.downstream_model_provider.default"
MODEL_CALLER_PLUGIN_ID = "ai.branespace.fixture.model_caller"


def model_request(text: str = "hello") -> dict[str, object]:
    return {
        "schema_version": 1,
        "input": [
            {
                "type": "text",
                "text": text,
            },
        ],
        "generation": {
            "max_output_tokens": 64,
        },
        "model": {
            "requested_model_id": "deterministic.echo",
        },
        "metadata": {},
    }


class ModelInferenceInvocationTests(unittest.TestCase):
    def test_denies_high_risk_model_infer_before_grant(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            write_model_provider_fixture(plugin_source_root, call_log_path=call_log_path)
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("blocked"),
                provider_id=MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(traced.invocation_result.invocation_state, "admission_denied")
            self.assertEqual(traced.trace_state, "recorded")
            self.assertFalse(call_log_path.exists())

    def test_invalid_model_infer_payload_without_grant_keeps_generic_admission_denial(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            write_model_provider_fixture(plugin_source_root, call_log_path=call_log_path)
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            payload = {
                "schema_version": 1,
                "input": [
                    {
                        "type": "image",
                        "text": "secret-token-123",
                    },
                ],
            }

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=payload,
                provider_id=MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            invocation = traced.invocation_result
            self.assertEqual(invocation.invocation_state, "admission_denied")
            self.assertNotEqual(invocation.invocation_state, "payload_invalid")
            self.assertEqual(
                invocation.invocation_reason,
                "risk class high requires an explicit grant.",
            )
            self.assertEqual(traced.trace_state, "recorded")
            self.assertFalse(call_log_path.exists())

    def test_valid_model_infer_request_invokes_provider_and_records_trace(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            write_model_provider_fixture(plugin_source_root, call_log_path=call_log_path)
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_model_infer(app_home)

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("hello model"),
                provider_id=MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            invocation = traced.invocation_result
            self.assertEqual(traced.trace_state, "recorded")
            self.assertEqual(invocation.invocation_state, "succeeded")
            self.assertEqual(invocation.capability_name, MODEL_INFER_CAPABILITY_NAME)
            self.assertIsNotNone(invocation.response_envelope)
            assert invocation.response_envelope is not None
            self.assertEqual(
                invocation.response_envelope.data["output"][0]["text"],
                "deterministic: hello model",
            )
            self.assertEqual(
                invocation.response_envelope.data["provider_trace"],
                {
                    "provider_id": MODEL_PROVIDER_ID,
                    "provider_plugin_id": MODEL_PROVIDER_PLUGIN_ID,
                    "request_schema": MODEL_INFER_REQUEST_SCHEMA_ID,
                    "response_schema": MODEL_INFER_RESPONSE_SCHEMA_ID,
                },
            )
            self.assertEqual(call_log_path.read_text(encoding="utf-8"), "called\n")

            traces = list_capability_invocation_traces(home=app_home)
            self.assertEqual(traces.database_error, None)
            self.assertEqual(traces.invalid_trace_count, 0)
            trace = traces.traces[-1]
            self.assertEqual(trace.capability_name, MODEL_INFER_CAPABILITY_NAME)
            self.assertEqual(trace.invocation_state, "succeeded")
            self.assertFalse(trace.payload_persisted)
            self.assertFalse(trace.response_data_persisted)

    def test_context_aware_model_provider_receives_host_binding_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            downstream_call_log_path = root / "downstream-model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=call_log_path,
                context_aware_binding_context=True,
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
                payload=model_request("hello context"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                downstream_requirement_declarations=(
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=MODEL_PROVIDER_ID,
                    ),
                ),
                plugin_source_roots=(plugin_source_root,),
            )
            call_log_text = call_log_path.read_text(encoding="utf-8")
            downstream_call_log_exists = downstream_call_log_path.exists()

        invocation = traced.invocation_result
        self.assertEqual(invocation.invocation_state, "succeeded")
        self.assertIsNotNone(invocation.response_envelope)
        assert invocation.response_envelope is not None
        self.assertEqual(
            invocation.response_envelope.data["output"][0]["text"],
            (
                "binding-context: ready; downstream_required=True; "
                "binding_count=2; "
                f"primary={MODEL_PROVIDER_ID}; downstream={DOWNSTREAM_MODEL_PROVIDER_ID}"
            ),
        )
        self.assertEqual(call_log_text, "called\n")
        self.assertFalse(downstream_call_log_exists)

    def test_context_aware_provider_invokes_bound_downstream_model_inference(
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
            grant_model_infer(app_home, caller_plugin_id=MODEL_PROVIDER_PLUGIN_ID)

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("delegated hello"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                downstream_requirement_declarations=(
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=MODEL_PROVIDER_ID,
                    ),
                ),
                plugin_source_roots=(plugin_source_root,),
            )
            traces = list_capability_invocation_traces(home=app_home).traces
            primary_call_log_text = primary_call_log_path.read_text(encoding="utf-8")
            downstream_call_log_text = downstream_call_log_path.read_text(encoding="utf-8")

        invocation = traced.invocation_result
        self.assertEqual(invocation.invocation_state, "succeeded")
        self.assertIsNotNone(invocation.response_envelope)
        assert invocation.response_envelope is not None
        self.assertEqual(
            invocation.response_envelope.data["output"][0]["text"],
            ("delegated: deterministic: delegated hello; state=succeeded; trace=recorded"),
        )
        self.assertEqual(primary_call_log_text, "called\n")
        self.assertEqual(downstream_call_log_text, "called\n")
        self.assertEqual(traced.trace_state, "recorded")
        self.assertEqual(
            [(trace.caller_plugin_id, trace.selected_provider_id) for trace in traces[-2:]],
            [
                (MODEL_PROVIDER_PLUGIN_ID, DOWNSTREAM_MODEL_PROVIDER_ID),
                (MODEL_CALLER_PLUGIN_ID, MODEL_PROVIDER_ID),
            ],
        )
        for trace in traces[-2:]:
            self.assertFalse(trace.payload_persisted)
            self.assertFalse(trace.response_data_persisted)

    def test_bound_model_delegation_result_hides_host_internals(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            primary_call_log_path = root / "primary-model-provider-calls.log"
            downstream_call_log_path = root / "downstream-model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=primary_call_log_path,
                delegate_inspect_result_surface=True,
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
                payload=model_request("delegated surface"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                downstream_requirement_declarations=(
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=MODEL_PROVIDER_ID,
                    ),
                ),
                plugin_source_roots=(plugin_source_root,),
            )
            primary_call_log_text = primary_call_log_path.read_text(encoding="utf-8")
            downstream_call_log_text = downstream_call_log_path.read_text(encoding="utf-8")

        invocation = traced.invocation_result
        self.assertEqual(invocation.invocation_state, "succeeded")
        self.assertIsNotNone(invocation.response_envelope)
        assert invocation.response_envelope is not None
        self.assertEqual(
            invocation.response_envelope.data["output"][0]["text"],
            "delegated surface: clean; state=succeeded; trace=recorded",
        )
        self.assertEqual(primary_call_log_text, "called\n")
        self.assertEqual(downstream_call_log_text, "called\n")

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
            primary_call_log_text = primary_call_log_path.read_text(encoding="utf-8")
            downstream_call_log_exists = downstream_call_log_path.exists()

        self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
        self.assertEqual(primary_call_log_text, "called\n")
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
                downstream_requirement_declarations=(
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=MODEL_PROVIDER_ID,
                    ),
                ),
                plugin_source_roots=(plugin_source_root,),
            )
            primary_call_log_text = primary_call_log_path.read_text(encoding="utf-8")
            downstream_call_log_exists = downstream_call_log_path.exists()

        self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
        self.assertEqual(primary_call_log_text, "called\n")
        self.assertFalse(downstream_call_log_exists)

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
                downstream_requirement_declarations=(
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=MODEL_PROVIDER_ID,
                    ),
                ),
                plugin_source_roots=(plugin_source_root,),
            )
            traces = list_capability_invocation_traces(home=app_home).traces
            primary_call_log_text = primary_call_log_path.read_text(encoding="utf-8")
            downstream_call_log_exists = downstream_call_log_path.exists()

        invocation = traced.invocation_result
        self.assertEqual(invocation.invocation_state, "succeeded")
        self.assertIsNotNone(invocation.response_envelope)
        assert invocation.response_envelope is not None
        self.assertEqual(
            invocation.response_envelope.data["output"][0]["text"],
            "delegated: state=admission_denied; trace=recorded",
        )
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
                downstream_requirement_declarations=(
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=MODEL_PROVIDER_ID,
                    ),
                ),
                plugin_source_roots=(plugin_source_root,),
            )
            primary_call_log_text = primary_call_log_path.read_text(encoding="utf-8")
            downstream_call_log_text = downstream_call_log_path.read_text(encoding="utf-8")

        invocation = traced.invocation_result
        self.assertEqual(invocation.invocation_state, "succeeded")
        self.assertIsNotNone(invocation.response_envelope)
        assert invocation.response_envelope is not None
        self.assertEqual(
            invocation.response_envelope.data["output"][0]["text"],
            "delegated: state=provider_failed; trace=recorded",
        )
        self.assertEqual(primary_call_log_text, "called\n")
        self.assertEqual(downstream_call_log_text, "called\n")

    def test_prepared_model_invocation_revalidates_downstream_binding_context(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            downstream_call_log_path = root / "downstream-model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=call_log_path,
                context_aware_binding_context=True,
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
            prepared = prepare_model_inference_provider_invocation(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("hello context"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                downstream_requirement_declarations=(
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=MODEL_PROVIDER_ID,
                    ),
                ),
                plugin_source_roots=(plugin_source_root,),
            )

            disable_plugin(
                home=app_home,
                plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            result = invoke_prepared_model_inference_provider(prepared)

            self.assertEqual(result.invocation_state, "not_routed")
            self.assertEqual(
                result.invocation_reason,
                "prepared model invocation no longer matches current capability admission.",
            )
            self.assertFalse(call_log_path.exists())
            self.assertFalse(downstream_call_log_path.exists())

    def test_prepared_model_invocation_rejects_handlerless_downstream_binding(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            downstream_call_log_path = root / "downstream-model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=call_log_path,
                context_aware_binding_context=True,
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
            prepared = prepare_model_inference_provider_invocation(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("hello context"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                downstream_requirement_declarations=(
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=MODEL_PROVIDER_ID,
                    ),
                ),
                plugin_source_roots=(plugin_source_root,),
            )

            write_model_provider_fixture(
                plugin_source_root,
                plugin_dir_name="downstream_model_provider",
                plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                call_log_path=downstream_call_log_path,
                handlerless=True,
            )
            result = invoke_prepared_model_inference_provider(prepared)

            self.assertEqual(result.invocation_state, "not_routed")
            self.assertEqual(
                result.invocation_reason,
                "prepared model invocation no longer matches current capability admission.",
            )
            self.assertFalse(call_log_path.exists())
            self.assertFalse(downstream_call_log_path.exists())

    def test_downstream_binding_requires_context_aware_primary_handler(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            downstream_call_log_path = root / "downstream-model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=call_log_path,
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
                payload=model_request("hello context"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                downstream_requirement_declarations=(
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=MODEL_PROVIDER_ID,
                    ),
                ),
                plugin_source_roots=(plugin_source_root,),
            )

            invocation = traced.invocation_result
            self.assertEqual(invocation.invocation_state, "not_routed")
            self.assertEqual(
                invocation.invocation_reason,
                "selected provider handler cannot receive model inference binding context.",
            )
            self.assertFalse(call_log_path.exists())
            self.assertFalse(downstream_call_log_path.exists())

    def test_prepared_model_invocation_rejects_legacy_primary_binding_context(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            downstream_call_log_path = root / "downstream-model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=call_log_path,
                context_aware_binding_context=True,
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
            prepared = prepare_model_inference_provider_invocation(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("hello context"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                downstream_requirement_declarations=(
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=MODEL_PROVIDER_ID,
                    ),
                ),
                plugin_source_roots=(plugin_source_root,),
            )

            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=call_log_path,
            )
            result = invoke_prepared_model_inference_provider(prepared)

            self.assertEqual(result.invocation_state, "not_routed")
            self.assertEqual(
                result.invocation_reason,
                "prepared model invocation no longer matches current capability admission.",
            )
            self.assertFalse(call_log_path.exists())
            self.assertFalse(downstream_call_log_path.exists())

    def test_prepared_model_invocation_rejects_mismatched_binding_primary(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            downstream_call_log_path = root / "downstream-model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=call_log_path,
                context_aware_binding_context=True,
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
            prepared = prepare_model_inference_provider_invocation(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("hello context"),
                provider_id=MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )
            forged_primary = ModelInferenceProviderBindingContextBinding(
                role=MODEL_INFER_PRIMARY_PROVIDER_ROLE,
                provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                provider_plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class="high",
            )
            forged_prepared = replace(
                prepared,
                operation_binding_context=ModelInferenceProviderBindingContext(
                    state="ready",
                    downstream_required=False,
                    primary=forged_primary,
                    downstream=None,
                    bindings=(forged_primary,),
                ),
            )

            result = invoke_prepared_model_inference_provider(forged_prepared)

            self.assertEqual(result.invocation_state, "not_routed")
            self.assertEqual(
                result.invocation_reason,
                "prepared model invocation no longer matches current capability admission.",
            )
            self.assertFalse(call_log_path.exists())
            self.assertFalse(downstream_call_log_path.exists())

    def test_prepared_model_invocation_rejects_self_recursive_binding_context(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=call_log_path,
                context_aware_binding_context=True,
            )
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_model_infer(app_home)
            prepared = prepare_model_inference_provider_invocation(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("hello context"),
                provider_id=MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )
            primary = ModelInferenceProviderBindingContextBinding(
                role=MODEL_INFER_PRIMARY_PROVIDER_ROLE,
                provider_id=MODEL_PROVIDER_ID,
                provider_plugin_id=MODEL_PROVIDER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class="high",
            )
            downstream = ModelInferenceProviderBindingContextBinding(
                role=MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE,
                provider_id=MODEL_PROVIDER_ID,
                provider_plugin_id=MODEL_PROVIDER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class="high",
            )
            forged_prepared = replace(
                prepared,
                operation_binding_context=ModelInferenceProviderBindingContext(
                    state="ready",
                    downstream_required=True,
                    primary=primary,
                    downstream=downstream,
                    bindings=(primary, downstream),
                ),
            )

            result = invoke_prepared_model_inference_provider(forged_prepared)

            self.assertEqual(result.invocation_state, "not_routed")
            self.assertEqual(
                result.invocation_reason,
                "prepared model invocation no longer matches current capability admission.",
            )
            self.assertFalse(call_log_path.exists())

    def test_explicit_undeclared_downstream_binding_fails_before_provider(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            downstream_call_log_path = root / "downstream-model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=call_log_path,
                context_aware_binding_context=True,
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
                payload=model_request("hello context"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                downstream_requirement_declarations=(),
                plugin_source_roots=(plugin_source_root,),
            )

            invocation = traced.invocation_result
            self.assertEqual(invocation.invocation_state, "not_routed")
            self.assertEqual(
                invocation.invocation_reason,
                "downstream provider binding is not declared for primary provider.",
            )
            self.assertFalse(call_log_path.exists())
            self.assertFalse(downstream_call_log_path.exists())

    def test_handlerless_downstream_binding_fails_before_provider(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            downstream_call_log_path = root / "downstream-model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=call_log_path,
                context_aware_binding_context=True,
            )
            write_model_provider_fixture(
                plugin_source_root,
                plugin_dir_name="downstream_model_provider",
                plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                call_log_path=downstream_call_log_path,
                handlerless=True,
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
                payload=model_request("hello context"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                downstream_requirement_declarations=(
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=MODEL_PROVIDER_ID,
                    ),
                ),
                plugin_source_roots=(plugin_source_root,),
            )

            invocation = traced.invocation_result
            self.assertEqual(invocation.invocation_state, "not_routed")
            self.assertEqual(
                invocation.invocation_reason,
                "one or more model inference provider roles could not be bound.",
            )
            self.assertFalse(call_log_path.exists())
            self.assertFalse(downstream_call_log_path.exists())

    def test_invalid_model_infer_payload_short_circuits_before_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            write_model_provider_fixture(plugin_source_root, call_log_path=call_log_path)
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_model_infer(app_home)
            payload = {
                "schema_version": 1,
                "input": [
                    {
                        "type": "image",
                        "text": "secret-token-123",
                    },
                ],
            }

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=payload,
                provider_id=MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            invocation = traced.invocation_result
            self.assertEqual(invocation.invocation_state, "payload_invalid")
            self.assertEqual(traced.trace_state, "skipped")
            self.assertIsNone(invocation.response_envelope)
            self.assertFalse(call_log_path.exists())
            self.assertNotIn("secret-token-123", invocation.invocation_reason)

    def test_invalid_model_infer_response_maps_to_response_invalid_without_secret_leakage(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=call_log_path,
                invalid_response=True,
            )
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_model_infer(app_home)

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("hello model"),
                provider_id=MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            invocation = traced.invocation_result
            self.assertEqual(invocation.invocation_state, "response_invalid")
            self.assertEqual(traced.trace_state, "recorded")
            self.assertEqual(call_log_path.read_text(encoding="utf-8"), "called\n")
            self.assertIsNone(invocation.response_envelope)
            self.assertIsNotNone(invocation.response_error)
            self.assertNotIn("secret-token-123", invocation.invocation_reason)
            self.assertNotIn("secret-token-123", invocation.response_error or "")
            traces = list_capability_invocation_traces(home=app_home)
            trace = traces.traces[-1]
            self.assertEqual(trace.invocation_state, "response_invalid")
            self.assertNotIn("secret-token-123", trace.response_error or "")
            self.assertFalse(trace.payload_persisted)
            self.assertFalse(trace.response_data_persisted)


def grant_model_infer(
    app_home: Path,
    *,
    caller_plugin_id: str = MODEL_CALLER_PLUGIN_ID,
) -> None:
    grant_permission(
        home=app_home,
        caller_plugin_id=caller_plugin_id,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        risk_class="high",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


def write_model_provider_fixture(
    source_root: Path,
    *,
    plugin_dir_name: str = "model_provider",
    plugin_id: str = MODEL_PROVIDER_PLUGIN_ID,
    provider_id: str = MODEL_PROVIDER_ID,
    call_log_path: Path,
    invalid_response: bool = False,
    context_aware_binding_context: bool = False,
    delegate_to_bound_model: bool = False,
    delegate_inspect_result_surface: bool = False,
    delegate_with_provider_override: bool = False,
    handlerless: bool = False,
    requires_model_infer: bool = False,
) -> Path:
    plugin_dir = source_root / plugin_dir_name
    module_name = plugin_dir_name
    write_manifest(
        plugin_dir,
        plugin_id=plugin_id,
        entrypoint=f"{module_name}:register",
        provides=[{"name": MODEL_INFER_CAPABILITY_NAME, "risk_class": "high"}],
        requires=([MODEL_INFER_CAPABILITY_NAME] if requires_model_infer else []),
    )
    if invalid_response:
        response_lines = (
            "    return {",
            "        'schema_version': 1,",
            "        'output': [{'type': 'text', 'text': 'secret-token-123'}],",
            "        'raw_secret': 'secret-token-123',",
            "    }",
        )
    else:
        response_lines = (
            "    input_text = ' '.join(block['text'] for block in request.payload['input'])",
            "    return {",
            "        'schema_version': 1,",
            "        'output': [{'type': 'text', 'text': f'deterministic: {input_text}'}],",
            "        'stop_reason': 'complete',",
            "        'provider_trace': {",
            "            'provider_id': request.selected_provider_id,",
            "            'provider_plugin_id': request.selected_provider_plugin_id,",
            f"            'request_schema': {MODEL_INFER_REQUEST_SCHEMA_ID!r},",
            f"            'response_schema': {MODEL_INFER_RESPONSE_SCHEMA_ID!r},",
            "        },",
            "    }",
        )
    if context_aware_binding_context:
        response_lines = (
            "    binding_context = context.operation_binding_context",
            "    downstream = binding_context.downstream",
            "    output_text = (",
            "        f'binding-context: {binding_context.state}; '",
            "        f'downstream_required={binding_context.downstream_required}; '",
            "        f'binding_count={binding_context.binding_count}; '",
            "        f'primary={binding_context.primary.provider_id}; '",
            "        f'downstream={None if downstream is None else downstream.provider_id}'",
            "    )",
            "    return {",
            "        'schema_version': 1,",
            "        'output': [{'type': 'text', 'text': output_text}],",
            "        'stop_reason': 'complete',",
            "        'provider_trace': {",
            "            'provider_id': request.selected_provider_id,",
            "            'provider_plugin_id': request.selected_provider_plugin_id,",
            f"            'request_schema': {MODEL_INFER_REQUEST_SCHEMA_ID!r},",
            f"            'response_schema': {MODEL_INFER_RESPONSE_SCHEMA_ID!r},",
            "        },",
            "    }",
        )
    if delegate_to_bound_model:
        response_lines = (
            "    child = context.invoke_bound_model_inference(request.payload)",
            "    if child.response_envelope is None:",
            "        output_text = (",
            "            f'delegated: state={child.invocation_state}; '",
            "            f'trace={child.trace_state}'",
            "        )",
            "    else:",
            "        downstream_text = child.response_envelope.data['output'][0]['text']",
            "        output_text = (",
            "            f'delegated: {downstream_text}; '",
            "            f'state={child.invocation_state}; '",
            "            f'trace={child.trace_state}'",
            "        )",
            "    return {",
            "        'schema_version': 1,",
            "        'output': [{'type': 'text', 'text': output_text}],",
            "        'stop_reason': 'complete',",
            "        'provider_trace': {",
            "            'provider_id': request.selected_provider_id,",
            "            'provider_plugin_id': request.selected_provider_plugin_id,",
            f"            'request_schema': {MODEL_INFER_REQUEST_SCHEMA_ID!r},",
            f"            'response_schema': {MODEL_INFER_RESPONSE_SCHEMA_ID!r},",
            "        },",
            "    }",
        )
    if delegate_inspect_result_surface:
        response_lines = (
            "    child = context.invoke_bound_model_inference(request.payload)",
            "    hidden_attrs = tuple(",
            "        name",
            "        for name in (",
            "            'invocation_result',",
            "            'preparation',",
            "            'request_envelope',",
            "            'app_home',",
            "            'plugin_source_roots',",
            "        )",
            "        if hasattr(child, name)",
            "    )",
            "    surface = 'clean' if not hidden_attrs else 'leaked:' + ','.join(hidden_attrs)",
            "    output_text = (",
            "        f'delegated surface: {surface}; '",
            "        f'state={child.invocation_state}; '",
            "        f'trace={child.trace_state}'",
            "    )",
            "    return {",
            "        'schema_version': 1,",
            "        'output': [{'type': 'text', 'text': output_text}],",
            "        'stop_reason': 'complete',",
            "        'provider_trace': {",
            "            'provider_id': request.selected_provider_id,",
            "            'provider_plugin_id': request.selected_provider_plugin_id,",
            f"            'request_schema': {MODEL_INFER_REQUEST_SCHEMA_ID!r},",
            f"            'response_schema': {MODEL_INFER_RESPONSE_SCHEMA_ID!r},",
            "        },",
            "    }",
        )
    if delegate_with_provider_override:
        response_lines = (
            "    context.invoke_bound_model_inference(",
            "        request.payload,",
            "        provider_id='ai.branespace.fixture.unbound_provider',",
            "    )",
            "    return {",
            "        'schema_version': 1,",
            "        'output': [{'type': 'text', 'text': 'unexpected'}],",
            "        'stop_reason': 'complete',",
            "    }",
        )
    if handlerless:
        module_lines = (
            "from __future__ import annotations",
            "",
            "",
            "def register(context):",
            "    context.provide_capability(",
            f"        provider_id={provider_id!r},",
            f"        capability_name={MODEL_INFER_CAPABILITY_NAME!r},",
            "        risk_class='high',",
            "    )",
            "",
        )
    else:
        uses_context = (
            context_aware_binding_context
            or delegate_to_bound_model
            or delegate_inspect_result_surface
            or delegate_with_provider_override
        )
        handler_signature = "request, context" if uses_context else "request"
        module_lines = (
            "from __future__ import annotations",
            "",
            f"CALL_LOG_PATH = {str(call_log_path)!r}",
            "",
            "",
            f"def handle({handler_signature}):",
            "    with open(CALL_LOG_PATH, 'a', encoding='utf-8') as call_log:",
            "        call_log.write('called\\n')",
            *response_lines,
            "",
            "",
            "def register(context):",
            "    context.provide_capability(",
            f"        provider_id={provider_id!r},",
            f"        capability_name={MODEL_INFER_CAPABILITY_NAME!r},",
            "        risk_class='high',",
            "        handler=handle,",
            "    )",
            "",
        )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(module_lines),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


def write_model_caller_fixture(source_root: Path) -> Path:
    plugin_dir = source_root / "model_caller"
    module_name = "model_caller"
    write_manifest(
        plugin_dir,
        plugin_id=MODEL_CALLER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[],
        requires=[MODEL_INFER_CAPABILITY_NAME],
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


if __name__ == "__main__":
    unittest.main()

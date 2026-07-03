from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.capability_invocation_traces import (
    list_capability_invocation_traces,
)
from branespace.app.services.model_inference import invoke_model_inference_with_trace
from branespace.app.services.permissions.commands import grant_permission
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


def grant_model_infer(app_home: Path) -> None:
    grant_permission(
        home=app_home,
        caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        risk_class="high",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


def write_model_provider_fixture(
    source_root: Path,
    *,
    call_log_path: Path,
    invalid_response: bool = False,
) -> Path:
    plugin_dir = source_root / "model_provider"
    module_name = "model_provider"
    write_manifest(
        plugin_dir,
        plugin_id=MODEL_PROVIDER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[{"name": MODEL_INFER_CAPABILITY_NAME, "risk_class": "high"}],
        requires=[],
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
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                f"CALL_LOG_PATH = {str(call_log_path)!r}",
                "",
                "",
                "def handle(request):",
                "    with open(CALL_LOG_PATH, 'a', encoding='utf-8') as call_log:",
                "        call_log.write('called\\n')",
                *response_lines,
                "",
                "",
                "def register(context):",
                "    context.provide_capability(",
                f"        provider_id={MODEL_PROVIDER_ID!r},",
                f"        capability_name={MODEL_INFER_CAPABILITY_NAME!r},",
                "        risk_class='high',",
                "        handler=handle,",
                "    )",
                "",
            )
        ),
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

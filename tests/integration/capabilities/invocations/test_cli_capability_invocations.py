from __future__ import annotations

import tempfile
import unittest
from json import dumps
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.governance.capabilities.invocation_traces import (
    CapabilityProviderTracedInvocationResult,
)
from branespace.app.services.governance.capabilities.invocations.dtos import (
    CapabilityProviderInvocationResult,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
    CapabilityInvocationResponseEnvelope,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from tests.support.models.inference_provider import model_request
from tests.support.models.scoped_authority import (
    SCOPED_MODEL_CALLER_PLUGIN_ID,
    SCOPED_MODEL_PROVIDER_ID,
    scoped_fixture,
)
from tests.support.substrate.cli import (
    PERMISSION_GATE_CALLER_PLUGIN_ID,
    PERMISSION_GATE_CAPABILITY_NAME,
    PERMISSION_GATE_PROVIDER_ID,
    LocalCliTestCase,
    lifecycle_records_and_event_types,
)
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT


class BranespaceCliTests(LocalCliTestCase):
    def test_capability_invocations_help_describes_preflight_and_local_invoke(
        self,
    ) -> None:
        code, stdout, stderr = self.run_cli(["capability-invocations", "--help"])

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn(
            "Inspect capability invocation preflight and run trusted local invocations.",
            stdout,
        )
        self.assertIn("preflight", stdout)
        self.assertIn("invoke", stdout)

    def test_capability_invocations_invoke_reports_success_response(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = PROJECT_ROOT / "plugins"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.provider_probe",
                plugin_source_root,
            )
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.caller_probe",
                plugin_source_root,
            )

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--payload-json",
                    "{}",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Capability invocation: succeeded", stdout)
            self.assertIn("reason: provider handler returned a JSON object.", stdout)
            self.assertIn("command_origin: local.cli", stdout)
            self.assertIn(
                "selected_provider_id: ai.branespace.system.provider_probe.default",
                stdout,
            )
            self.assertIn("provider_error_type: none", stdout)
            self.assertIn("response_error: none", stdout)
            self.assertIn('response_data_json: {"probe":"system.provider_probe"}', stdout)
            self.assertIn("trace_state: recorded", stdout)
            self.assertIn("trace_reason: trace event recorded.", stdout)
            self.assertRegex(stdout, r"trace_event_id: [0-9a-f-]{36}")
            self.assertRegex(stdout, r"(?m)^trace_event_sequence: [1-9][0-9]*$")
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(event_types[-1], CAPABILITY_INVOCATION_TRACED_EVENT_TYPE)

    def test_capability_invocations_invoke_model_infer_declared_authority_denies_generic_grant(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, call_log_path = scoped_fixture(root)
            grant_code, grant_stdout, grant_stderr = self.run_cli(
                [
                    "permission-grants",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--capability-name",
                    MODEL_INFER_CAPABILITY_NAME,
                    "--risk-class",
                    "high",
                ]
            )
            self.assertEqual(grant_code, 0, grant_stdout + grant_stderr)
            self.assertEqual(grant_stderr, "")

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--capability-name",
                    MODEL_INFER_CAPABILITY_NAME,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--payload-json",
                    dumps(model_request("blocked cli")),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Capability invocation: admission_denied", stdout)
            self.assertIn("scoped model authority grant required", stdout)
            self.assertIn(f"selected_provider_id: {SCOPED_MODEL_PROVIDER_ID}", stdout)
            self.assertIn("trace_state: recorded", stdout)
            self.assertFalse(call_log_path.exists())

    def test_capability_invocations_invoke_permission_gate_denies_before_grant_with_trace(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = PROJECT_ROOT / "plugins"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate_permission_gate_plugins(app_home, plugin_source_root)

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    PERMISSION_GATE_CALLER_PLUGIN_ID,
                    "--capability-name",
                    PERMISSION_GATE_CAPABILITY_NAME,
                    "--provider-id",
                    PERMISSION_GATE_PROVIDER_ID,
                    "--payload-json",
                    "{}",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Capability invocation: admission_denied", stdout)
            self.assertIn(f"selected_provider_id: {PERMISSION_GATE_PROVIDER_ID}", stdout)
            self.assertIn("selected_risk_class: high", stdout)
            self.assertIn("risk class high requires an explicit grant.", stdout)
            self.assertIn("trace_state: recorded", stdout)
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertIn(CAPABILITY_INVOCATION_TRACED_EVENT_TYPE, event_types)

    def test_capability_invocations_invoke_permission_gate_succeeds_after_cli_grant(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = PROJECT_ROOT / "plugins"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate_permission_gate_plugins(app_home, plugin_source_root)

            grant_code, grant_stdout, grant_stderr = self.run_cli(
                [
                    "permission-grants",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    PERMISSION_GATE_CALLER_PLUGIN_ID,
                    "--capability-name",
                    PERMISSION_GATE_CAPABILITY_NAME,
                    "--risk-class",
                    "high",
                ]
            )
            self.assertEqual(grant_code, 0, grant_stdout + grant_stderr)
            self.assertEqual(grant_stderr, "")
            self.assertIn("Granted permission", grant_stdout)
            self.assertIn("already_granted: no", grant_stdout)

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    PERMISSION_GATE_CALLER_PLUGIN_ID,
                    "--capability-name",
                    PERMISSION_GATE_CAPABILITY_NAME,
                    "--provider-id",
                    PERMISSION_GATE_PROVIDER_ID,
                    "--payload-json",
                    "{}",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Capability invocation: succeeded", stdout)
            self.assertIn("selected_risk_class: high", stdout)
            self.assertIn(f"selected_provider_id: {PERMISSION_GATE_PROVIDER_ID}", stdout)
            self.assertIn("response_data_json:", stdout)
            self.assertIn('"permission_gate":"granted"', stdout)
            self.assertIn('"probe":"system.permission_gate_probe"', stdout)
            self.assertIn("trace_state: recorded", stdout)
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertIn(CAPABILITY_INVOCATION_TRACED_EVENT_TYPE, event_types)

    def test_capability_invocations_invoke_permission_gate_denies_after_revoke_with_trace(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = PROJECT_ROOT / "plugins"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate_permission_gate_plugins(app_home, plugin_source_root)

            grant_code, grant_stdout, grant_stderr = self.run_cli(
                [
                    "permission-grants",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    PERMISSION_GATE_CALLER_PLUGIN_ID,
                    "--capability-name",
                    PERMISSION_GATE_CAPABILITY_NAME,
                    "--risk-class",
                    "high",
                ]
            )
            self.assertEqual(grant_code, 0, grant_stdout + grant_stderr)
            self.assertEqual(grant_stderr, "")

            revoke_code, revoke_stdout, revoke_stderr = self.run_cli(
                [
                    "permission-grants",
                    "revoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    PERMISSION_GATE_CALLER_PLUGIN_ID,
                    "--capability-name",
                    PERMISSION_GATE_CAPABILITY_NAME,
                    "--risk-class",
                    "high",
                    "--actor-id",
                    "local-user",
                ]
            )
            self.assertEqual(revoke_code, 0, revoke_stdout + revoke_stderr)
            self.assertEqual(revoke_stderr, "")

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    PERMISSION_GATE_CALLER_PLUGIN_ID,
                    "--capability-name",
                    PERMISSION_GATE_CAPABILITY_NAME,
                    "--provider-id",
                    PERMISSION_GATE_PROVIDER_ID,
                    "--payload-json",
                    "{}",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Capability invocation: admission_denied", stdout)
            self.assertIn("selected_risk_class: high", stdout)
            self.assertIn("trace_state: recorded", stdout)
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(event_types.count("kernel.permission.revoked"), 1)
            self.assertIn(CAPABILITY_INVOCATION_TRACED_EVENT_TYPE, event_types)

    def test_capability_invocations_invoke_rejects_invalid_json_before_home_creation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--payload-json",
                    "{invalid",
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("payload_json must be valid JSON.", stderr)
            self.assertFalse(app_home.exists())

    def test_construction_only_transform_rejects_before_cli_payload_json_handling(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            secret_payload = '{"private":"must-not-be-parsed-or-rendered"'

            with (
                patch(
                    "branespace.app.cli.commands.agentic.capabilities.json.loads",
                    side_effect=AssertionError("payload JSON must not be parsed"),
                ) as parse_payload,
                patch(
                    "branespace.app.cli.commands.agentic.capabilities.plugin_source_roots_from_args",
                    side_effect=AssertionError("plugin roots must not be inspected"),
                ) as source_roots,
                patch(
                    "branespace.app.services.governance.capabilities.invocation_traces.commands."
                    "invoke_capability_provider"
                ) as invoke,
                patch(
                    "branespace.app.services.governance.capabilities.invocation_traces.commands."
                    "trace_capability_provider_invocation_result"
                ) as trace,
            ):
                code, stdout, stderr = self.run_cli(
                    [
                        "capability-invocations",
                        "invoke",
                        "--home",
                        str(app_home),
                        "--caller-plugin-id",
                        "ai.example.caller",
                        "--capability-name",
                        AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME,
                        "--provider-id",
                        "ai.example.transform",
                        "--payload-json",
                        secret_payload,
                        "--plugin-source-root",
                        str(Path(tmpdir) / "must-not-be-inspected"),
                    ]
                )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Capability invocation: command_denied", stdout)
            self.assertIn(
                "agent.run.sequential.response.transform is not available through generic "
                "capability invocation.",
                stdout,
            )
            self.assertIn("trace_state: skipped", stdout)
            self.assertIn("response_data_json: none", stdout)
            self.assertNotIn("must-not-be-parsed-or-rendered", stdout)
            self.assertFalse(app_home.exists())
            parse_payload.assert_not_called()
            source_roots.assert_not_called()
            invoke.assert_not_called()
            trace.assert_not_called()

    def test_capability_invocations_invoke_rejects_oversized_integer_before_home_creation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            payload_json = '{"n":' + ("9" * 5_000) + "}"

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--payload-json",
                    payload_json,
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("payload_json must be valid JSON.", stderr)
            self.assertNotIn("99999999999999999999", stderr)
            self.assertFalse(app_home.exists())

    def test_capability_invocations_invoke_rejects_duplicate_json_members(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--payload-json",
                    '{"api_key":"raw-secret","api_key":{"$secret_ref":"os:test"}}',
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("payload_json must be valid JSON.", stderr)
            self.assertNotIn("raw-secret", stderr)
            self.assertFalse(app_home.exists())

    def test_capability_invocations_invoke_rejects_non_object_json_before_home_creation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--payload-json",
                    "[]",
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Capability invocation: payload_invalid", stdout)
            self.assertIn("reason: payload must be a JSON object.", stdout)
            self.assertIn("response_data_json: none", stdout)
            self.assertIn("trace_state: skipped", stdout)
            self.assertIn("trace_reason: invocation was not trace-eligible.", stdout)
            self.assertIn("trace_event_id: none", stdout)
            self.assertIn("trace_event_sequence: none", stdout)
            self.assertFalse(app_home.exists())

    def test_capability_invocations_invoke_returns_nonzero_for_trace_failure(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            traced_result = CapabilityProviderTracedInvocationResult(
                invocation_result=CapabilityProviderInvocationResult(
                    app_home=app_home,
                    command_name="branespace capability-invocations invoke",
                    command_origin="local.cli",
                    command_allowed=True,
                    command_reason="command origin allowed.",
                    caller_plugin_id="ai.branespace.system.caller_probe",
                    capability_name="system.provider_probe.observe",
                    requested_provider_id=None,
                    invocation_state="succeeded",
                    invocation_reason="provider handler returned a JSON object.",
                    preparation=None,
                    request_envelope=CapabilityInvocationRequestEnvelope(
                        invocation_id="trace-failure-success",
                        command_name="branespace capability-invocations invoke",
                        command_origin="local.cli",
                        caller_plugin_id="ai.branespace.system.caller_probe",
                        capability_name="system.provider_probe.observe",
                        requested_provider_id=None,
                        selected_provider_id="ai.branespace.system.provider_probe.default",
                        selected_provider_plugin_id="ai.branespace.system.provider_probe",
                        selected_capability_name="system.provider_probe.observe",
                        selected_risk_class="low",
                        payload={},
                    ),
                    response_envelope=CapabilityInvocationResponseEnvelope(
                        invocation_id="trace-failure-success",
                        provider_id="ai.branespace.system.provider_probe.default",
                        provider_plugin_id="ai.branespace.system.provider_probe",
                        capability_name="system.provider_probe.observe",
                        data={"probe": "system.provider_probe"},
                    ),
                    provider_error_type=None,
                    provider_error_reason=None,
                    response_error=None,
                ),
                trace_state="failed",
                trace_reason="trace event could not be recorded.",
                trace_event_id=None,
                trace_event_sequence=None,
            )

            with patch(
                "branespace.app.cli.commands.agentic.capabilities.invoke_capability_provider_with_trace",
                return_value=traced_result,
            ):
                code, stdout, stderr = self.run_cli(
                    [
                        "capability-invocations",
                        "invoke",
                        "--home",
                        str(app_home),
                        "--caller-plugin-id",
                        "ai.branespace.system.caller_probe",
                        "--capability-name",
                        "system.provider_probe.observe",
                        "--payload-json",
                        "{}",
                    ]
                )

            self.assertEqual(code, 1)
            self.assertEqual(stderr, "")
            self.assertIn("Capability invocation: succeeded", stdout)
            self.assertIn("reason: provider handler returned a JSON object.", stdout)
            self.assertIn("provider_error_type: none", stdout)
            self.assertIn("provider_error_reason: none", stdout)
            self.assertIn("response_error: none", stdout)
            self.assertIn('response_data_json: {"probe":"system.provider_probe"}', stdout)
            self.assertIn("trace_state: failed", stdout)
            self.assertIn("trace_reason: trace event could not be recorded.", stdout)
            self.assertIn("trace_event_id: none", stdout)
            self.assertIn("trace_event_sequence: none", stdout)

    def test_capability_invocations_invoke_does_not_accept_command_origin(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--payload-json",
                    "{}",
                    "--command-origin",
                    "local.http",
                ]
            )

            self.assertEqual(code, 2)
            self.assertEqual(stdout, "")
            self.assertIn("unrecognized arguments: --command-origin local.http", stderr)
            self.assertFalse(app_home.exists())


if __name__ == "__main__":
    unittest.main()

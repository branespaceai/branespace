from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.models.inference import LocalModelInferenceInvocationResult
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from tests.support.models.scoped_authority import (
    SCOPED_MODEL_CALLER_PLUGIN_ID,
    SCOPED_MODEL_CONNECTION_TYPE_ID,
    SCOPED_MODEL_DATA_EGRESS_CLASS,
    SCOPED_MODEL_PROVIDER_CLASS,
    SCOPED_MODEL_PROVIDER_ID,
    SCOPED_MODEL_PROVIDER_PLUGIN_ID,
    grant_scoped_model_infer,
    scoped_fixture,
)
from tests.support.substrate.cli import (
    LocalCliTestCase,
)


class BranespaceCliTests(LocalCliTestCase):
    def test_model_inference_help_describes_local_invoke(self) -> None:
        code, stdout, stderr = self.run_cli(["model-inference", "--help"])

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("Invoke models through trusted local model inference commands.", stdout)
        self.assertIn("invoke", stdout)

    def test_model_inference_authority_help_describes_grant_and_revoke(self) -> None:
        code, stdout, stderr = self.run_cli(["model-inference", "authority", "--help"])

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("grant", stdout)
        self.assertIn("revoke", stdout)

    def test_model_inference_authority_grant_authorizes_matching_model_invoke(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, call_log_path = scoped_fixture(root)
            module = plugin_source_root / "scoped_model_provider" / "scoped_model_provider.py"
            module.write_text(
                module.read_text().replace(
                    "def handle(request):",
                    "def handle(request, context):\n"
                    "    context.record_native_stats({'ai.tokens.input': 3, 'ai.tokens.output': 2})",
                )
            )

            grant_code, grant_stdout, grant_stderr = self.run_cli(
                [
                    "model-inference",
                    "authority",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--actor-id",
                    "local-user",
                ]
            )

            self.assertEqual(grant_code, 0, grant_stdout + grant_stderr)
            self.assertEqual(grant_stderr, "")
            self.assertEqual(grant_stdout.splitlines()[0], "Model authority grant: active")
            self.assertIn(f"app_home: {app_home}", grant_stdout)
            self.assertIn(f"caller_plugin_id: {SCOPED_MODEL_CALLER_PLUGIN_ID}", grant_stdout)
            self.assertIn(f"capability_name: {MODEL_INFER_CAPABILITY_NAME}", grant_stdout)
            self.assertIn("risk_class: high", grant_stdout)
            self.assertIn(f"provider_id: {SCOPED_MODEL_PROVIDER_ID}", grant_stdout)
            self.assertIn(
                f"provider_plugin_id: {SCOPED_MODEL_PROVIDER_PLUGIN_ID}",
                grant_stdout,
            )
            self.assertIn(f"provider_class: {SCOPED_MODEL_PROVIDER_CLASS}", grant_stdout)
            self.assertIn("model_id: deterministic.echo", grant_stdout)
            self.assertIn(
                f"data_egress_class: {SCOPED_MODEL_DATA_EGRESS_CLASS}",
                grant_stdout,
            )
            self.assertIn(
                f"connection_type_id: {SCOPED_MODEL_CONNECTION_TYPE_ID}",
                grant_stdout,
            )
            self.assertIn(
                "authority_scope_schema_id: model.infer.authority_scope.v1",
                grant_stdout,
            )
            self.assertRegex(
                grant_stdout,
                r"(?m)^authority_scope_digest: sha256:[0-9a-f]{64}$",
            )
            self.assertIn("already_granted: no", grant_stdout)
            self.assertIn("reactivated: no", grant_stdout)
            self.assertNotIn("grant_found:", grant_stdout)
            self.assertNotIn("already_revoked:", grant_stdout)
            self.assertFalse(call_log_path.exists())

            code, stdout, stderr = self.run_cli(
                [
                    "model-inference",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--input-text",
                    "authorized by cli authority",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            self.assertIn("Model inference: succeeded", stdout)
            self.assertIn("scoped: authorized by cli authority", stdout)
            self.assertEqual(call_log_path.read_text(encoding="utf-8"), "called\n")
            from datetime import UTC, datetime

            from branespace.app.runtime.storage.selection import select_core_storage
            from branespace.kernel.services.substrate.events.token_usage import token_usage_summary

            summary = token_usage_summary(
                select_core_storage(app_home).native_statistics_repository(),
                days=30,
                today=datetime.now(UTC).date(),
            )
            self.assertEqual(summary.total_tokens, 5)
            self.assertEqual(summary.reported_calls, 1)

    def test_model_inference_authority_regrant_reports_already_granted(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)
            base_args = [
                "model-inference",
                "authority",
                "grant",
                "--home",
                str(app_home),
                "--caller-plugin-id",
                SCOPED_MODEL_CALLER_PLUGIN_ID,
                "--provider-id",
                SCOPED_MODEL_PROVIDER_ID,
                "--model-id",
                "deterministic.echo",
                "--plugin-source-root",
                str(plugin_source_root),
            ]

            first_code, first_stdout, first_stderr = self.run_cli(base_args)
            second_code, second_stdout, second_stderr = self.run_cli(base_args)

            self.assertEqual(first_code, 0, first_stdout + first_stderr)
            self.assertEqual(first_stderr, "")
            self.assertEqual(first_stdout.splitlines()[0], "Model authority grant: active")
            self.assertIn("already_granted: no", first_stdout)
            self.assertIn("reactivated: no", first_stdout)
            self.assertNotIn("grant_found:", first_stdout)
            self.assertNotIn("already_revoked:", first_stdout)
            self.assertEqual(second_code, 0, second_stdout + second_stderr)
            self.assertEqual(second_stderr, "")
            self.assertEqual(second_stdout.splitlines()[0], "Model authority grant: active")
            self.assertIn("already_granted: yes", second_stdout)
            self.assertIn("reactivated: no", second_stdout)
            self.assertNotIn("grant_found:", second_stdout)
            self.assertNotIn("already_revoked:", second_stdout)

    def test_model_inference_authority_revoke_blocks_future_invocation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, call_log_path = scoped_fixture(root)
            grant_code, grant_stdout, grant_stderr = self.run_cli(
                [
                    "model-inference",
                    "authority",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )
            self.assertEqual(grant_code, 0, grant_stdout + grant_stderr)
            self.assertEqual(grant_stderr, "")

            revoke_args = [
                "model-inference",
                "authority",
                "revoke",
                "--home",
                str(app_home),
                "--caller-plugin-id",
                SCOPED_MODEL_CALLER_PLUGIN_ID,
                "--provider-id",
                SCOPED_MODEL_PROVIDER_ID,
                "--model-id",
                "deterministic.echo",
                "--plugin-source-root",
                str(plugin_source_root),
                "--actor-id",
                "local-user",
            ]
            revoke_code, revoke_stdout, revoke_stderr = self.run_cli(revoke_args)
            second_revoke_code, second_revoke_stdout, second_revoke_stderr = self.run_cli(
                revoke_args
            )

            self.assertEqual(revoke_code, 0, revoke_stdout + revoke_stderr)
            self.assertEqual(revoke_stderr, "")
            self.assertEqual(revoke_stdout.splitlines()[0], "Model authority revoke: revoked")
            self.assertIn(f"app_home: {app_home}", revoke_stdout)
            self.assertIn(f"caller_plugin_id: {SCOPED_MODEL_CALLER_PLUGIN_ID}", revoke_stdout)
            self.assertIn(f"capability_name: {MODEL_INFER_CAPABILITY_NAME}", revoke_stdout)
            self.assertIn("risk_class: high", revoke_stdout)
            self.assertIn(f"provider_id: {SCOPED_MODEL_PROVIDER_ID}", revoke_stdout)
            self.assertIn(
                f"provider_plugin_id: {SCOPED_MODEL_PROVIDER_PLUGIN_ID}",
                revoke_stdout,
            )
            self.assertIn(f"provider_class: {SCOPED_MODEL_PROVIDER_CLASS}", revoke_stdout)
            self.assertIn("model_id: deterministic.echo", revoke_stdout)
            self.assertIn(
                f"data_egress_class: {SCOPED_MODEL_DATA_EGRESS_CLASS}",
                revoke_stdout,
            )
            self.assertIn(
                f"connection_type_id: {SCOPED_MODEL_CONNECTION_TYPE_ID}",
                revoke_stdout,
            )
            self.assertIn(
                "authority_scope_schema_id: model.infer.authority_scope.v1",
                revoke_stdout,
            )
            self.assertRegex(
                revoke_stdout,
                r"(?m)^authority_scope_digest: sha256:[0-9a-f]{64}$",
            )
            self.assertIn("grant_found: yes", revoke_stdout)
            self.assertIn("already_revoked: no", revoke_stdout)
            self.assertNotIn("already_granted:", revoke_stdout)
            self.assertNotIn("reactivated:", revoke_stdout)
            self.assertEqual(
                second_revoke_code,
                0,
                second_revoke_stdout + second_revoke_stderr,
            )
            self.assertEqual(second_revoke_stderr, "")
            self.assertEqual(
                second_revoke_stdout.splitlines()[0],
                "Model authority revoke: revoked",
            )
            self.assertIn("grant_found: yes", second_revoke_stdout)
            self.assertIn("already_revoked: yes", second_revoke_stdout)
            self.assertNotIn("already_granted:", second_revoke_stdout)
            self.assertNotIn("reactivated:", second_revoke_stdout)
            self.assertFalse(call_log_path.exists())

            code, stdout, stderr = self.run_cli(
                [
                    "model-inference",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--input-text",
                    "blocked after revoke",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stderr, "")
            self.assertIn("Model inference: admission_denied", stdout)
            self.assertIn("scoped model authority grant required", stdout)
            self.assertFalse(call_log_path.exists())

    def test_model_inference_authority_missing_caller_returns_sanitized_stderr(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)

            code, stdout, stderr = self.run_cli(
                [
                    "model-inference",
                    "authority",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.fixture.missing_caller",
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("caller plugin is not active for model inference authority.", stderr)
            self.assertNotIn("authority_scope:", stderr)
            self.assertNotIn("secret", stderr.lower())
            self.assertNotIn("connection_id", stderr)

    def test_model_inference_authority_output_omits_raw_scope_and_secret_wording(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)

            code, stdout, stderr = self.run_cli(
                [
                    "model-inference",
                    "authority",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            self.assertEqual(stdout.splitlines()[0], "Model authority grant: active")
            self.assertIn(
                "authority_scope_schema_id: model.infer.authority_scope.v1",
                stdout,
            )
            self.assertRegex(stdout, r"(?m)^authority_scope_digest: sha256:[0-9a-f]{64}$")
            self.assertNotIn("authority_scope:", stdout)
            self.assertNotIn("secret", stdout.lower())
            self.assertNotIn("connection_id", stdout)
            self.assertNotIn("prompt", stdout.lower())
            self.assertNotIn("output_text", stdout)
            self.assertNotIn("{", stdout)
            self.assertNotIn("grant_found:", stdout)
            self.assertNotIn("already_revoked:", stdout)

    def test_model_inference_authority_parser_errors_do_not_echo_forbidden_values(
        self,
    ) -> None:
        sensitive_values = (
            "{secret:x}",
            "do not print this prompt",
            "conn-secret-ish",
            "os:token",
        )
        for subcommand in ("grant", "revoke"):
            with self.subTest(subcommand=subcommand):
                code, stdout, stderr = self.run_cli(
                    [
                        "model-inference",
                        "authority",
                        subcommand,
                        "--caller-plugin-id",
                        SCOPED_MODEL_CALLER_PLUGIN_ID,
                        "--provider-id",
                        SCOPED_MODEL_PROVIDER_ID,
                        "--model-id",
                        "deterministic.echo",
                        "--authority-scope-json",
                        sensitive_values[0],
                        "--prompt-text",
                        sensitive_values[1],
                        "--connection-id",
                        sensitive_values[2],
                        "--secret-ref",
                        sensitive_values[3],
                    ]
                )

                self.assertEqual(code, 2)
                self.assertEqual(stdout, "")
                self.assertIn("unrecognized arguments", stderr)
                for value in sensitive_values:
                    self.assertNotIn(value, stderr)

    def test_model_inference_authority_subtree_parser_errors_do_not_echo_values(
        self,
    ) -> None:
        cases = (
            (
                "grant",
                [
                    "--secret-ref",
                    "os:token",
                    "--prompt-text",
                    "do not print",
                    "grant",
                ],
                ("os:token", "do not print"),
            ),
            (
                "revoke",
                [
                    "--authority-scope-json",
                    "{secret:x}",
                    "--connection-id",
                    "conn-secret-ish",
                    "revoke",
                ],
                ("{secret:x}", "conn-secret-ish"),
            ),
        )
        for name, prefix_args, sensitive_values in cases:
            with self.subTest(name=name):
                code, stdout, stderr = self.run_cli(
                    [
                        "model-inference",
                        "authority",
                        *prefix_args,
                        "--caller-plugin-id",
                        SCOPED_MODEL_CALLER_PLUGIN_ID,
                        "--provider-id",
                        SCOPED_MODEL_PROVIDER_ID,
                        "--model-id",
                        "deterministic.echo",
                    ]
                )

                self.assertEqual(code, 2)
                self.assertEqual(stdout, "")
                self.assertIn("unrecognized arguments", stderr)
                for value in sensitive_values:
                    self.assertNotIn(value, stderr)

    def test_model_inference_invoke_reports_success_text_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")

            code, stdout, stderr = self.run_cli(
                [
                    "model-inference",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--input-text",
                    "hello cli",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            self.assertIn("Model inference: succeeded", stdout)
            self.assertIn(f"caller_plugin_id: {SCOPED_MODEL_CALLER_PLUGIN_ID}", stdout)
            self.assertIn(f"requested_provider_id: {SCOPED_MODEL_PROVIDER_ID}", stdout)
            self.assertIn(f"selected_provider_id: {SCOPED_MODEL_PROVIDER_ID}", stdout)
            self.assertIn("selected_model_id: deterministic.echo", stdout)
            self.assertIn("trace_state: recorded", stdout)
            self.assertRegex(stdout, r"(?m)^trace_event_sequence: [1-9][0-9]*$")
            self.assertIn("output_text:", stdout)
            self.assertIn("scoped: hello cli", stdout)
            self.assertNotIn("response_data_json:", stdout)

    def test_model_inference_invoke_reads_stdin_when_input_text_is_omitted(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")

            with patch("sys.stdin", io.StringIO("hello stdin")):
                code, stdout, stderr = self.run_cli(
                    [
                        "model-inference",
                        "invoke",
                        "--home",
                        str(app_home),
                        "--caller-plugin-id",
                        SCOPED_MODEL_CALLER_PLUGIN_ID,
                        "--provider-id",
                        SCOPED_MODEL_PROVIDER_ID,
                        "--model-id",
                        "deterministic.echo",
                        "--plugin-source-root",
                        str(plugin_source_root),
                    ]
                )

            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            self.assertIn("Model inference: succeeded", stdout)
            self.assertIn("scoped: hello stdin", stdout)

    def test_model_inference_invoke_denial_returns_nonzero(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)

            code, stdout, stderr = self.run_cli(
                [
                    "model-inference",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--input-text",
                    "blocked cli",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stderr, "")
            self.assertIn("Model inference: admission_denied", stdout)
            self.assertIn("scoped model authority grant required", stdout)
            self.assertIn("trace_state: recorded", stdout)
            self.assertIn("output_text: none", stdout)

    def test_model_inference_invoke_rejects_empty_input_before_home_creation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "model-inference",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--input-text",
                    "",
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("model input text must be non-empty.", stderr)
            self.assertFalse(app_home.exists())

    def test_model_inference_invoke_returns_nonzero_for_trace_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            result = LocalModelInferenceInvocationResult(
                app_home=app_home,
                invocation_state="succeeded",
                invocation_reason="provider handler returned a JSON object.",
                command_name="kernel.capability_invocations.invoke",
                command_origin="local.cli",
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                requested_provider_id=SCOPED_MODEL_PROVIDER_ID,
                selected_provider_id=SCOPED_MODEL_PROVIDER_ID,
                selected_provider_plugin_id="ai.branespace.fixture.scoped_model_provider",
                selected_model_id="deterministic.echo",
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
                trace_state="failed",
                trace_reason="trace event could not be recorded.",
                trace_event_id=None,
                trace_event_sequence=None,
                text_outputs=("scoped: trace failed",),
            )

            with patch("branespace.app.cli.main.invoke_local_model_inference") as invoke:
                invoke.return_value = result
                code, stdout, stderr = self.run_cli(
                    [
                        "model-inference",
                        "invoke",
                        "--home",
                        str(app_home),
                        "--caller-plugin-id",
                        SCOPED_MODEL_CALLER_PLUGIN_ID,
                        "--provider-id",
                        SCOPED_MODEL_PROVIDER_ID,
                        "--model-id",
                        "deterministic.echo",
                        "--input-text",
                        "trace failure",
                    ]
                )

            self.assertEqual(code, 1)
            self.assertEqual(stderr, "")
            self.assertIn("Model inference: succeeded", stdout)
            self.assertIn("trace_state: failed", stdout)
            self.assertIn("scoped: trace failed", stdout)


if __name__ == "__main__":
    unittest.main()

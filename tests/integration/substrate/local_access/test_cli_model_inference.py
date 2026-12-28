from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from tests.support.models.scoped_authority import (
    ECHO_MODEL_ARGS,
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


def _invoke_args(home: Path, source: Path, *inputs: str) -> list[str]:
    return [
        "model-inference",
        "invoke",
        "--home",
        str(home),
        *ECHO_MODEL_ARGS,
        *inputs,
        "--plugin-source-root",
        str(source),
    ]


def _authority_args(action: str, home: Path, source: Path, *options: str) -> list[str]:
    return [
        "model-inference",
        "authority",
        action,
        "--home",
        str(home),
        *ECHO_MODEL_ARGS,
        "--plugin-source-root",
        str(source),
        *options,
    ]


class BranespaceCliTests(LocalCliTestCase):
    def _assert_authority_scope(self, app_home: Path, stdout: str) -> None:
        self.assertIn(f"app_home: {app_home}", stdout)
        self.assertIn(f"caller_plugin_id: {SCOPED_MODEL_CALLER_PLUGIN_ID}", stdout)
        self.assertIn(f"capability_name: {MODEL_INFER_CAPABILITY_NAME}", stdout)
        self.assertIn("risk_class: high", stdout)
        self.assertIn(f"provider_id: {SCOPED_MODEL_PROVIDER_ID}", stdout)
        self.assertIn(f"provider_plugin_id: {SCOPED_MODEL_PROVIDER_PLUGIN_ID}", stdout)
        self.assertIn(f"provider_class: {SCOPED_MODEL_PROVIDER_CLASS}", stdout)
        self.assertIn("model_id: deterministic.echo", stdout)
        self.assertIn(f"data_egress_class: {SCOPED_MODEL_DATA_EGRESS_CLASS}", stdout)
        self.assertIn(f"connection_type_id: {SCOPED_MODEL_CONNECTION_TYPE_ID}", stdout)
        self.assertIn("authority_scope_schema_id: model.infer.authority_scope.v1", stdout)
        self.assertRegex(stdout, r"(?m)^authority_scope_digest: sha256:[0-9a-f]{64}$")

    def test_model_inference_authority_revoke_blocks_future_invocation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, call_log_path = scoped_fixture(Path(tmpdir))
            self.assert_cli_success(_authority_args("grant", app_home, plugin_source_root))

            revoke_args = _authority_args(
                "revoke", app_home, plugin_source_root, "--actor-id", "local-user"
            )
            revoke_code, revoke_stdout, revoke_stderr = self.run_cli(revoke_args)
            second_revoke_code, second_revoke_stdout, second_revoke_stderr = self.run_cli(
                revoke_args
            )

            self.assertEqual(revoke_code, 0, revoke_stdout + revoke_stderr)
            self.assertEqual(revoke_stderr, "")
            self.assertEqual(revoke_stdout.splitlines()[0], "Model authority revoke: revoked")
            self._assert_authority_scope(app_home, revoke_stdout)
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
                _invoke_args(app_home, plugin_source_root, "--input-text", "blocked after revoke")
            )

            self.assertEqual(code, 1)
            self.assertEqual(stderr, "")
            self.assertIn("Model inference: admission_denied", stdout)
            self.assertIn("scoped model authority grant required", stdout)
            self.assertFalse(call_log_path.exists())

    def test_model_inference_invoke_reads_stdin_when_input_text_is_omitted(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")

            with patch("sys.stdin", io.StringIO("hello stdin")):
                code, stdout, stderr = self.run_cli(_invoke_args(app_home, plugin_source_root))

            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            self.assertIn("Model inference: succeeded", stdout)
            self.assertIn("scoped: hello stdin", stdout)

    def test_model_inference_invoke_rejects_empty_input_before_home_creation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "model-inference",
                    "invoke",
                    "--home",
                    str(app_home),
                    *ECHO_MODEL_ARGS,
                    "--input-text",
                    "",
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("model input text must be non-empty.", stderr)
            self.assertFalse(app_home.exists())


if __name__ == "__main__":
    unittest.main()

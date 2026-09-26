"""Content-free diagnostics never replace canonical Run failure handling."""

import unittest
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.preparation.session import (
    diagnostics as subject,
)


class FunctionToolStartDiagnosticsTests(unittest.TestCase):
    def test_reports_host_sites_through_suppressed_exception_context_without_content(self):
        namespace = {}
        exec(
            compile(
                "def fail():\n    raise RuntimeError('private model input and credential')\n",
                subject._CORE_PREFIX + "app/services/agents/example.py",
                "exec",
            ),
            namespace,
        )
        try:
            try:
                namespace["fail"]()
            except RuntimeError:
                raise ValueError("private exception wrapper") from None
        except ValueError as error:
            with self.assertLogs(subject._LOGGER, level="WARNING") as captured:
                subject.report_run_failure(turn_id="local-turn-id", stage="context", error=error)
        message = " ".join(captured.output)
        self.assertIn("turn=local-turn-id challenge=None stage=context", message)
        self.assertIn("app.services.agents.example:2", message)
        self.assertNotIn("private", message)
        self.assertNotIn("ValueError", message)
        self.assertNotIn(subject._CORE_PREFIX, message)
        self.assertNotIn("test_function_tool_start_diagnostics", message)

    def test_external_code_paths_and_unknown_stage_are_not_logged(self):
        try:
            exec(compile("raise RuntimeError('secret')", "/private/user-secret/plugin.py", "exec"))
        except RuntimeError as error:
            with self.assertLogs(subject._LOGGER, level="WARNING") as captured:
                subject.report_run_failure(turn_id=None, stage="roles", error=error)
            with patch.object(subject._LOGGER, "warning") as warning:
                subject.report_run_failure(
                    turn_id=None, stage="untrusted stage content", error=error
                )
                warning.assert_not_called()
        self.assertIn("host_sites=unavailable", captured.output[0])
        self.assertNotIn("secret", captured.output[0])

    def test_logging_failure_cannot_interrupt_terminalization(self):
        with patch.object(subject._LOGGER, "warning", side_effect=OSError("logging unavailable")):
            subject.report_run_failure(turn_id="local-turn-id", stage="initial")

    def test_credential_preparation_has_a_content_free_controlled_stage(self):
        try:
            exec(compile("raise ValueError('secret-token')", "/private/secret/provider.py", "exec"))
        except ValueError as error:
            with self.assertLogs(subject._LOGGER, level="WARNING") as captured:
                subject.report_run_failure(
                    challenge_id="local-challenge-id", stage="credential_preparation", error=error
                )
        self.assertIn(
            "challenge=local-challenge-id stage=credential_preparation", captured.output[0]
        )
        self.assertIn("host_sites=unavailable", captured.output[0])
        self.assertNotIn("secret", captured.output[0])
        self.assertNotIn("ValueError", captured.output[0])


if __name__ == "__main__":
    unittest.main()

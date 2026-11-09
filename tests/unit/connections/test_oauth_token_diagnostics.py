"""Token diagnostics cannot disclose provider prose or change failure handling."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.governance.authorizations.ceremony import token_diagnostics


class OAuthTokenDiagnosticsTests(unittest.TestCase):
    def report(self, **overrides):
        token_diagnostics.report_token_failure(
            **{
                "kind": "exchange",
                "operation": SimpleNamespace(
                    payload={"operation_id": "ba1f445d-067f-49ac-8612-f9ff4d1c0c48"}
                ),
                "phase": "provider_call",
                "started": 10.0,
                "deadline": 40.0,
                "error": RuntimeError("private-token-canary"),
                **overrides,
            }
        )

    def test_logs_only_closed_fields_without_reading_exception_text(self):
        class PrivateError(RuntimeError):
            def __str__(self):
                raise AssertionError("Exception text was inspected")

        with (
            patch.object(token_diagnostics.time, "monotonic", return_value=41.0),
            self.assertLogs(token_diagnostics._LOGGER, level="WARNING") as captured,
        ):
            self.report(error=PrivateError("private-token-canary"))
        message = captured.output[0]
        self.assertIn("oauth_exchange_failure", message)
        self.assertIn("elapsed_seconds=31.000 deadline_elapsed=True", message)
        self.assertIn("exception_family=RuntimeError", message)
        self.assertNotIn("PrivateError", message)
        self.assertNotIn("private-token-canary", message)

    def test_rejects_arbitrary_phase_and_identity(self):
        with patch.object(token_diagnostics._LOGGER, "warning") as warning:
            self.report(kind="private-token-canary")
            self.report(phase="private-token-canary")
            self.report(operation=SimpleNamespace(payload={"operation_id": "private-token"}))
        warning.assert_not_called()

    def test_logging_failure_cannot_escape(self):
        with patch.object(token_diagnostics._LOGGER, "warning", side_effect=RuntimeError):
            self.report()

    def test_refresh_retains_its_existing_diagnostic_prefix(self):
        with self.assertLogs(token_diagnostics._LOGGER, level="WARNING") as captured:
            self.report(kind="refresh")
        self.assertIn("oauth_refresh_failure", captured.output[0])

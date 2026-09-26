import unittest
from unittest.mock import patch

from branespace.app.services.governance.capabilities.invocations.diagnostics import (
    report_invocation_failure,
)

_LOGGER = "branespace.app.services.governance.capabilities.invocations.diagnostics"
_INVOCATION_ID = "545ecaf3-b211-400d-9292-6b87e4862175"
_PRIVATE = "private diagnostic canary\nwith forged log line"


class InvocationDiagnosticsTests(unittest.TestCase):
    def test_correlated_failure_contains_only_closed_codes_and_no_traceback(self) -> None:
        with self.assertLogs(_LOGGER, level="WARNING") as logs:
            report_invocation_failure(
                invocation_id=_INVOCATION_ID,
                phase="provider_result",
                outcome="provider_failed",
                code="rate_or_quota_limited",
            )
        self.assertEqual(
            logs.records[0].getMessage(),
            f"provider_invocation_failure invocation={_INVOCATION_ID} "
            "phase=provider_result outcome=provider_failed code=rate_or_quota_limited",
        )
        self.assertIsNone(logs.records[0].exc_info)
        self.assertIsNone(logs.records[0].stack_info)

    def test_untrusted_correlation_and_codes_cannot_become_log_content(self) -> None:
        class HostileString(str):
            def __str__(self):
                raise AssertionError("must not render untrusted strings")

        for invocation_id in (_PRIVATE, HostileString(_INVOCATION_ID)):
            with self.subTest(invocation_id=type(invocation_id).__name__):
                with self.assertLogs(_LOGGER, level="WARNING") as logs:
                    report_invocation_failure(
                        invocation_id=invocation_id,
                        phase="model_response",
                        outcome="response_invalid",
                        code=_PRIVATE,
                    )
                self.assertIn("invocation=unavailable ", logs.records[0].getMessage())
                self.assertIn("code=unavailable", logs.records[0].getMessage())
                self.assertNotIn(_PRIVATE, repr(logs.records[0].__dict__))

        with self.assertNoLogs(_LOGGER, level="WARNING"):
            report_invocation_failure(
                invocation_id=_INVOCATION_ID, phase=_PRIVATE, outcome="outcome_unknown"
            )
            report_invocation_failure(
                invocation_id=_INVOCATION_ID, phase="model_membrane", outcome=_PRIVATE
            )

    def test_logging_failure_cannot_change_invocation_outcome(self) -> None:
        with patch(_LOGGER + "._LOGGER.warning", side_effect=RuntimeError(_PRIVATE)):
            report_invocation_failure(
                invocation_id=_INVOCATION_ID, phase="context_setup", outcome="provider_failed"
            )

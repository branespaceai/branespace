import unittest
from types import SimpleNamespace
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

    def test_pre_handler_exception_is_observable_without_private_exception_content(self):
        from branespace.app.services.governance.capabilities.invocations.prepared_checks import (
            _pre_handler_revalidation_result,
        )

        def refused():
            raise ValueError(_PRIVATE)

        preparation = SimpleNamespace(
            **dict.fromkeys(
                (
                    "app_home",
                    "command_name",
                    "command_origin",
                    "command_allowed",
                    "command_reason",
                    "caller_plugin_id",
                    "capability_name",
                    "requested_provider_id",
                )
            )
        )
        with self.assertLogs(_LOGGER, level="WARNING") as logs:
            result = _pre_handler_revalidation_result(
                preparation=preparation,
                request_envelope=SimpleNamespace(invocation_id=_INVOCATION_ID),
                pre_handler_check=refused,
            )
        self.assertEqual(result.invocation_state, "unavailable")
        self.assertIn("phase=pre_handler outcome=unavailable", logs.output[0])
        self.assertIn("exception_families=ValueError", logs.output[1])
        self.assertIn("invocations.prepared_checks:", logs.output[1])
        self.assertNotIn(_PRIVATE, repr([record.__dict__ for record in logs.records]))
        self.assertTrue(all(record.exc_info is None for record in logs.records))

    def test_scoped_authority_exception_remains_refused_and_is_content_free(self):
        from branespace.app.services.governance.connection_context.queries import (
            RuntimeConnectionResolutionError,
            _OperationScope,
        )

        def failed_guard():
            raise ValueError(_PRIVATE)

        scope = _OperationScope(authority_guard=failed_guard)
        calls = []
        callback = scope.register(calls.append, unavailable_message="test scope unavailable")
        # Binding scope refuses access; invocation diagnostics belong to the
        # pre-handler owner, covered by the preceding test (ADR-112).
        with (
            self.assertNoLogs(level="WARNING"),
            self.assertRaises(RuntimeConnectionResolutionError) as caught,
        ):
            callback("private payload")
        self.assertEqual(str(caught.exception), "test scope unavailable")
        self.assertIsNone(caught.exception.__cause__)
        self.assertEqual(calls, [])
        self.assertIsNone(caught.exception.__context__)
        self.assertNotIn(_PRIVATE, str(caught.exception))
        scope.invalidate()

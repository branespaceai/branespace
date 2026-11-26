"""Content-free diagnostics never replace canonical Run failure handling."""

import unittest
from threading import current_thread
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.runtime.agent_worker.diagnostics import _CORE_PREFIX
from branespace.app.services.agents.runs.function_tools.execution import callbacks, coordinator
from branespace.app.services.agents.runs.function_tools.preparation.launch_custody import (
    FunctionToolInitialLaunchCustody,
)
from branespace.app.services.agents.runs.sequential.preparation.session import (
    diagnostics as subject,
)
from branespace.app.services.agents.tools.authority.operation_approval import (
    FunctionToolOperationApprovalOutcomeUnknown,
)
from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy


class FunctionToolStartDiagnosticsTests(unittest.TestCase):
    def test_reports_writer_admission_through_wrappers_without_exception_prose(self):
        try:
            try:
                raise TransactionAdmissionBusy("private database path")
            except TransactionAdmissionBusy:
                raise RuntimeError("private request") from None
        except RuntimeError as error:
            with self.assertLogs(subject._LOGGER, level="WARNING") as captured:
                subject.report_run_failure(stage="context", error=error)
        self.assertIn("database_errors=storage_admission_busy", captured.output[0])
        self.assertNotIn("private", captured.output[0])

    def test_foreign_exception_cannot_supply_database_diagnostic_content(self):
        class ForeignError(RuntimeError):
            sqlite_errorcode = 5
            sqlite_errorname = "private credential"

        with self.assertLogs(subject._LOGGER, level="WARNING") as captured:
            subject.report_run_failure(stage="context", error=ForeignError("private prompt"))
        self.assertIn("database_errors=unavailable", captured.output[0])
        self.assertNotIn("private", captured.output[0])

    def test_reports_host_sites_through_suppressed_exception_context_without_content(self):
        namespace = {}
        exec(
            compile(
                "def fail():\n    raise RuntimeError('private model input and credential')\n",
                _CORE_PREFIX + "app/services/agents/example.py",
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
        self.assertNotIn(_CORE_PREFIX, message)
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

    def test_tool_timing_is_closed_finite_and_contains_no_observer_content(self):
        with self.assertLogs(subject._LOGGER, level="WARNING") as captured:
            subject.report_run_failure(
                stage="execution",
                invocation_id="local-invocation-id",
                tool_phase="settlement_currentness",
                elapsed_seconds=61.25,
                phase_seconds=2.0,
                provider_call_inclusive_seconds=58.0,
                provider_returned=True,
                error=ValueError("secret-token private tool arguments"),
            )
        message = captured.output[0]
        for expected in (
            "invocation=local-invocation-id",
            "tool_phase=settlement_currentness",
            "elapsed_seconds=61.250000",
            "phase_seconds=2.000000",
            "provider_call_inclusive_seconds=58.000000",
            "provider_returned=true",
        ):
            self.assertIn(expected, message)
        self.assertNotIn("secret", message)
        with self.assertLogs(subject._LOGGER, level="WARNING") as captured:
            subject.report_run_failure(
                stage="execution",
                tool_phase="private secret phase",
                elapsed_seconds=float("nan"),
                tool_response_code="private response detail",
            )
            subject.report_run_failure(
                stage="execution",
                tool_phase="response_validation",
                tool_response_code="private response detail",
            )
        self.assertNotIn("private", "\n".join(captured.output))
        self.assertNotIn("nan", "\n".join(captured.output))
        with patch.object(subject.time, "monotonic", side_effect=RuntimeError("private clock")):
            self.assertIsNone(subject.diagnostic_monotonic())
            self.assertIsNone(subject.diagnostic_elapsed(1.0))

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

    def test_memory_failure_reason_is_closed(self):
        with self.assertLogs(subject._LOGGER, level="WARNING") as captured:
            subject.report_run_failure(
                stage="memory_recall", memory_failure_reason="private provider error"
            )
        self.assertIn("memory_reason=unavailable", captured.output[0])
        self.assertNotIn("private", captured.output[0])


class FunctionToolExecutionDiagnosticsTests(unittest.TestCase):
    @staticmethod
    def callback(error):
        owner = object.__new__(callbacks.FunctionToolWorkerCallbacks)
        run_id = str(uuid4())
        owner._begin = Mock()
        owner._protocol = Mock()
        owner._app = None
        owner._pending = SimpleNamespace(handle=object(), tool=object())
        owner._custody = SimpleNamespace(
            require_proposal=Mock(return_value=(None, None, None, None))
        )
        owner._presenter = SimpleNamespace(present=Mock(side_effect=error))
        owner._model = SimpleNamespace(
            _bound=SimpleNamespace(identity=SimpleNamespace(run_id=run_id))
        )
        owner.close = Mock()
        payload = {"arguments_canonical_json": '{"message":"PRIVATE_TOOL_ARGUMENT"}'}
        return owner, run_id, payload

    @staticmethod
    def uncertain_error():
        try:
            try:
                raise TransactionAdmissionBusy("PRIVATE_DATABASE_PATH")
            except TransactionAdmissionBusy:
                raise FunctionToolOperationApprovalOutcomeUnknown("PRIVATE_REVIEW_TEXT") from None
        except FunctionToolOperationApprovalOutcomeUnknown as error:
            return error

    def test_tool_callback_reports_original_database_identity_before_conversion(self):
        for uncertain in (False, True):
            with self.subTest(uncertain=uncertain):
                error = (
                    self.uncertain_error()
                    if uncertain
                    else TransactionAdmissionBusy("PRIVATE_DATABASE_PATH")
                )
                owner, run_id, payload = self.callback(error)
                expected = (
                    type(error) if uncertain else callbacks.FunctionToolWorkerCallbackUnavailable
                )
                with (
                    self.assertLogs(subject._LOGGER, level="WARNING") as captured,
                    self.assertRaises(expected) as raised,
                ):
                    owner.invoke_tool(operation_ordinal=1, payload=payload)
                if uncertain:
                    self.assertIs(raised.exception, error)
                self.assertEqual(
                    owner._failure_kind,
                    "approval_outcome_unknown" if uncertain else "tool_callback_failed",
                )
                self.assertIn("stage=execution run=" + run_id, captured.output[0])
                self.assertIn("database_errors=storage_admission_busy", captured.output[0])
                self.assertIn("function_tools.execution.callbacks:", captured.output[0])
                self.assertNotIn("PRIVATE", str(captured.output))
                owner._presenter.present.assert_called_once()
                owner.close.assert_called_once_with()
                self.assertFalse(owner._busy)

    def test_tool_callback_logger_failure_cannot_change_exception_or_classification(self):
        for logger_failure in (OSError, KeyboardInterrupt, SystemExit):
            for uncertain in (False, True):
                with self.subTest(uncertain=uncertain, logger_failure=logger_failure.__name__):
                    error = (
                        self.uncertain_error() if uncertain else TransactionAdmissionBusy("PRIVATE")
                    )
                    owner, _, payload = self.callback(error)
                    expected = (
                        type(error)
                        if uncertain
                        else callbacks.FunctionToolWorkerCallbackUnavailable
                    )
                    with (
                        patch.object(
                            subject._LOGGER, "warning", side_effect=logger_failure("PRIVATE_LOGGER")
                        ),
                        self.assertRaises(expected) as raised,
                    ):
                        owner.invoke_tool(operation_ordinal=1, payload=payload)
                    if uncertain:
                        self.assertIs(raised.exception, error)
                    self.assertEqual(
                        owner._failure_kind,
                        "approval_outcome_unknown" if uncertain else "tool_callback_failed",
                    )
                    owner.close.assert_called_once_with()

    @staticmethod
    def launch(error):
        custody = object.__new__(FunctionToolInitialLaunchCustody)
        custody._thread, custody._closed, custody._claimed = current_thread(), False, False
        turn = SimpleNamespace(turn_id=str(uuid4()), job_id=str(uuid4()), run_id=str(uuid4()))
        custody._turn = turn
        custody._prepared = SimpleNamespace(
            prepare_result=SimpleNamespace(
                plan=SimpleNamespace(payload={"command_origin": "local.http"})
            )
        )
        custody._claim_for_worker_launch = Mock(side_effect=error)
        custody.close = Mock()
        result = coordinator._execute_function_tool_launch(
            custody,
            activity_sink=None,
            command_origin="local.http",
            presenter_ready=Mock(),
            computer_process_gates=None,
            computer_presenter_factory=Mock(),
            live_control_ready=None,
            provisional_response_ready=None,
        )
        custody.close.assert_called_once_with()
        return result, turn

    def test_launch_fallback_reports_owned_identity_and_keeps_unknown_result(self):
        with self.assertLogs(subject._LOGGER, level="WARNING") as captured:
            result, turn = self.launch(TransactionAdmissionBusy("PRIVATE_DATABASE_PATH"))
        self.assertEqual(
            (result.state, result.job_id, result.run_id),
            ("outcome_unknown", turn.job_id, turn.run_id),
        )
        self.assertIsNone(result.terminalization)
        self.assertIn("turn=" + turn.turn_id, captured.output[0])
        self.assertIn("stage=execution run=" + turn.run_id, captured.output[0])
        self.assertIn("database_errors=storage_admission_busy", captured.output[0])
        self.assertIn("function_tools.execution.coordinator:", captured.output[0])
        self.assertNotIn("PRIVATE", str(captured.output))

    def test_launch_logger_failure_cannot_change_unknown_result(self):
        for logger_failure in (OSError, KeyboardInterrupt, SystemExit):
            with patch.object(
                subject._LOGGER, "warning", side_effect=logger_failure("PRIVATE_LOGGER")
            ):
                result, turn = self.launch(TransactionAdmissionBusy("PRIVATE_DATABASE_PATH"))
            self.assertEqual((result.state, result.run_id), ("outcome_unknown", turn.run_id))
            self.assertIsNone(result.terminalization)


if __name__ == "__main__":
    unittest.main()

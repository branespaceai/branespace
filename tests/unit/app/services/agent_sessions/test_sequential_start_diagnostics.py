"""Preparation diagnostics preserve known failure and contain no request content."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.runtime.agent_worker.diagnostics import _CORE_PREFIX
from branespace.app.services.agents.runs.core.context import AgentRunConversationHistorySource
from branespace.app.services.agents.runs.sequential.preparation.initial import preparation
from branespace.app.services.agents.runs.sequential.preparation.session import diagnostics
from branespace.app.services.agents.sessions.runtime.sequential_runtime import (
    ProductionAgentSessionSequentialRunner,
)
from branespace.app.services.extensions.runtime.computer.computer_mount_state import (
    MountedComputerResourcesUnavailable,
)
from branespace.kernel.domain.agents.sessions.session_run_limits import (
    SequentialConversationRunLimits,
)
from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy
from tests.unit.app.services.agent_sessions.test_sequential_presenter_binding import (
    _claimed_turn,
    _preset_document_v5,
    _workspace,
)


class SequentialStartDiagnosticsTests(unittest.TestCase):
    @staticmethod
    def invoke_failure(method, error):
        runner = object.__new__(ProductionAgentSessionSequentialRunner)
        runner._run_limits = Mock(return_value=SequentialConversationRunLimits(16, 1800))
        runner._resolve_web_presenter_session = Mock(return_value=object())
        runner._current_preset = Mock(return_value=SimpleNamespace(document=_preset_document_v5()))
        runner._resolve_computer_resource_reference = Mock()
        getattr(runner, method).side_effect = error
        runner._challenge_custody = Mock()
        with TemporaryDirectory() as temporary:
            result = runner.invoke(
                claimed=_claimed_turn(),
                goal_text_blocks=("PRIVATE_PROMPT",),
                artifact_blocks=(),
                conversation_history=AgentRunConversationHistorySource(
                    messages=(), truncated=False
                ),
                workspace=_workspace(Path(temporary)),
                activity_sink=Mock(),
            )
        runner._challenge_custody.prepare_conversation.assert_not_called()
        return result

    def test_silent_catches_report_host_location_without_sensitive_exception_text(self):
        for method, error, stage in (
            ("_run_limits", TransactionAdmissionBusy("PRIVATE_DATABASE_PATH"), "context"),
            ("_current_preset", RuntimeError("PRIVATE_PRESET"), "roles"),
            (
                "_resolve_computer_resource_reference",
                MountedComputerResourcesUnavailable("PRIVATE_RESOURCE"),
                "initial",
            ),
        ):
            with self.subTest(method=method), self.assertLogs(diagnostics._LOGGER) as captured:
                result = self.invoke_failure(method, error)
            self.assertEqual(result.state, "unavailable")
            self.assertEqual(result.reason_code, "sequential_run_preparation_unavailable")
            self.assertFalse(result.outcome_unknown)
            message = " ".join(captured.output)
            self.assertIn("stage=" + stage, message)
            self.assertIn("app.services.agents.sessions.runtime.sequential_runtime:", message)
            self.assertNotIn("PRIVATE", message)
            self.assertNotIn(_CORE_PREFIX, message)
            if method == "_run_limits":
                self.assertIn("database_errors=storage_admission_busy", message)

    def test_diagnostic_failure_cannot_change_known_pre_dispatch_failure(self):
        for failure in (OSError, KeyboardInterrupt, SystemExit):
            with (
                self.subTest(failure=failure),
                patch.object(diagnostics._LOGGER, "warning", side_effect=failure("PRIVATE_LOGGER")),
            ):
                result = self.invoke_failure("_run_limits", RuntimeError("PRIVATE_REQUEST"))
            self.assertEqual(result.state, "unavailable")
            self.assertFalse(result.outcome_unknown)

    @staticmethod
    def initial_failure():
        with patch.object(
            preparation, "_require_secret_vault", side_effect=RuntimeError("PRIVATE_CREDENTIAL")
        ):
            return preparation._prepare_sequential_run(
                surface=preparation._LOCAL_CLI_SURFACE,
                request_profile_family=None,
                home=None,
                plugin_source_roots=(),
                mounted_runtime=None,
                runtime_scope=None,
                vault=None,
                agent_provider_id="unused",
                model_provider_id="unused",
                model_id="unused",
                memory_selectors=None,
                resource_reference="unused",
                computer_cwd="unused",
                computer_predicates=(),
                computer_allowance=1,
                delegation_lifetime_seconds=1,
                request_payload={"private": "PRIVATE_PROMPT"},
            )

    def test_initial_challenge_failure_uses_content_free_diagnostics(self):
        with self.assertLogs(diagnostics._LOGGER) as captured:
            result = self.initial_failure()
        self.assertIs(
            result.state, preparation.SequentialRunInitialChallengePreparationState.UNAVAILABLE
        )
        message = " ".join(captured.output)
        self.assertIn("stage=initial", message)
        self.assertIn("preparation.initial.preparation:", message)
        self.assertNotIn("PRIVATE", message)
        self.assertNotIn("RuntimeError", message)

    def test_initial_diagnostic_failure_does_not_skip_resource_cleanup(self):
        for failure in (OSError, KeyboardInterrupt, SystemExit):
            with (
                self.subTest(failure=failure),
                patch.object(diagnostics._LOGGER, "warning", side_effect=failure()),
                patch.object(preparation, "_revoke_untransferred") as cleanup,
            ):
                result = self.initial_failure()
            self.assertIs(
                result.state, preparation.SequentialRunInitialChallengePreparationState.UNAVAILABLE
            )
            cleanup.assert_called_once()


if __name__ == "__main__":
    unittest.main()

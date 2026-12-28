from __future__ import annotations

import unittest
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.execution.lifecycle.cancellation import (
    SequentialCancellationResult,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.live_cancellation import (
    _SequentialAgentRunLiveCancellationControl,
)
from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    SequentialHttpCancellationCommand,
    SequentialHttpOperationApprovalQueryState,
)
from branespace.app.services.agents.runs.sequential.http.commands.metadata import (
    SequentialHttpDurableMetadataEvidence,
    SequentialHttpDurableMetadataState,
)
from branespace.app.services.agents.runs.sequential.http.owner.live_execution import (
    _ProductionSequentialHttpLiveRunControl,
    _TerminalSettlement,
)
from branespace.app.services.agents.runs.sequential.http.owner.production_owner import (
    SequentialHttpConsumedRunIdentity,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AGENT_RUN_SEQUENTIAL_COMMAND_RESULT_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_SCHEMA_VERSION,
    AgentRunSequentialCommandNamespace,
    AgentRunSequentialCommandResult,
    AgentRunSequentialCommandResultState,
    AgentRunSequentialObservationLaneState,
    parse_agent_run_sequential_command_result,
)


def _id(ordinal: int) -> str:
    return f"00000000-0000-4000-8000-{ordinal:012d}"


class _Classifier:
    def __init__(self, state: SequentialHttpDurableMetadataState) -> None:
        self.state = state
        self.calls: list[object] = []

    def classify_cancellation(self, *, value, purpose):
        self.calls.append((value, purpose))
        lane = (
            AgentRunSequentialObservationLaneState.DISABLED
            if self.state is SequentialHttpDurableMetadataState.CANCELLED
            else AgentRunSequentialObservationLaneState.NOT_RECORDED
        )
        return SequentialHttpDurableMetadataEvidence(
            namespace=AgentRunSequentialCommandNamespace.CANCELLATION,
            purpose=purpose,
            state=self.state,
            challenge_id=None,
            invocation_id=_id(2),
            job_id=_id(3),
            run_id=_id(4),
            delegation_id=_id(5),
            resource_quarantined=False,
            observation_lane_state=lane,
        )


class SequentialHttpLiveExecutionTests(unittest.TestCase):
    def test_revocation_is_private_until_terminal_settlement(self) -> None:
        control = object.__new__(_SequentialAgentRunLiveCancellationControl)
        classifier = _Classifier(SequentialHttpDurableMetadataState.CANCELLED)
        settlement = _TerminalSettlement()
        settlement.publish(_start_result())
        composite = _composite(
            control=control,
            classifier=classifier,
            settlement=settlement,
        )
        command = _cancellation_command()
        with patch.object(
            _SequentialAgentRunLiveCancellationControl,
            "cancel",
            return_value=SequentialCancellationResult(
                state="revoked",
                reason_code="operator_cancelled",
                delegation_revision=8,
            ),
        ):
            result = composite.cancel(command)

        self.assertIs(result.state, AgentRunSequentialCommandResultState.CANCELLED)
        self.assertEqual(result.reason_code, "operator_cancelled")

    def test_outcome_unknown_cancellation_marks_live_probe_uncertain(self) -> None:
        control = object.__new__(_SequentialAgentRunLiveCancellationControl)
        composite = _composite(
            control=control,
            classifier=_Classifier(SequentialHttpDurableMetadataState.RUNNING),
        )
        command = _cancellation_command()
        with patch.object(
            _SequentialAgentRunLiveCancellationControl,
            "cancel",
            return_value=SequentialCancellationResult(
                state="outcome_unknown",
                reason_code="outcome_unknown",
            ),
        ):
            composite.cancel(command)

        self.assertTrue(composite.inspection_probe().prior_effect_or_commit_uncertainty_recorded)

    def test_null_web_presenter_projects_none(self) -> None:
        composite = _composite(
            control=object.__new__(_SequentialAgentRunLiveCancellationControl),
            classifier=_Classifier(SequentialHttpDurableMetadataState.RUNNING),
        )
        result = composite.get_computer_operation_approval(presenter_session_id=_id(20))
        self.assertIs(result.state, SequentialHttpOperationApprovalQueryState.NONE)

    def test_shutdown_waits_for_no_effect_operator_then_signals(self) -> None:
        projection_entered = Event()
        release_projection = Event()
        shutdown_entered = Event()
        shutdown_returned = Event()
        failures: list[BaseException] = []

        class _BlockingClassifier(_Classifier):
            def classify_cancellation(self, *, value, purpose):
                projection_entered.set()
                if not release_projection.wait(timeout=2):
                    raise AssertionError("operator projection was not released")
                return super().classify_cancellation(value=value, purpose=purpose)

        control = object.__new__(_SequentialAgentRunLiveCancellationControl)
        settlement = _TerminalSettlement()
        settlement.publish(_start_result(reason_code="host_shutdown"))
        composite = _composite(
            control=control,
            classifier=_BlockingClassifier(SequentialHttpDurableMetadataState.REVISION_CONFLICT),
            settlement=settlement,
        )
        command = _cancellation_command()
        calls: list[str] = []

        def cancel_effect(**kwargs):
            reason = kwargs["reason_code"]
            calls.append(reason)
            if reason == "operator_cancelled":
                return SequentialCancellationResult(
                    state="revision_conflict",
                    reason_code="delegation_revision_changed",
                    delegation_revision=8,
                )
            return SequentialCancellationResult(
                state="revoked",
                reason_code="host_shutdown",
                delegation_revision=8,
            )

        def operator_cancel() -> None:
            try:
                composite.cancel(command)
            except BaseException as exc:
                failures.append(exc)

        def host_shutdown() -> None:
            shutdown_entered.set()
            try:
                composite.request_host_shutdown()
            except BaseException as exc:
                failures.append(exc)
            finally:
                shutdown_returned.set()

        with patch.object(
            _SequentialAgentRunLiveCancellationControl,
            "cancel",
            side_effect=cancel_effect,
        ):
            operator = Thread(target=operator_cancel)
            shutdown = Thread(target=host_shutdown)
            operator.start()
            try:
                try:
                    self.assertTrue(projection_entered.wait(timeout=2))
                    shutdown.start()
                    self.assertTrue(shutdown_entered.wait(timeout=2))
                    self.assertTrue(shutdown_returned.wait(timeout=0.5))
                    self.assertEqual(calls, ["operator_cancelled"])
                finally:
                    release_projection.set()
                    operator.join(timeout=2)
                composite.request_host_shutdown()
            finally:
                if shutdown.ident is not None:
                    shutdown.join(timeout=2)

        self.assertFalse(operator.is_alive())
        self.assertFalse(shutdown.is_alive())
        self.assertEqual(failures, [])
        self.assertEqual(calls, ["operator_cancelled", "host_shutdown"])


def _cancellation_command() -> SequentialHttpCancellationCommand:
    return SequentialHttpCancellationCommand(
        job_id=_id(3),
        run_id=_id(4),
        expected_delegation_revision=7,
    )


def _identity() -> SequentialHttpConsumedRunIdentity:
    return SequentialHttpConsumedRunIdentity(
        challenge_id=_id(1),
        invocation_id=_id(2),
        job_id=_id(3),
        run_id=_id(4),
        delegation_id=_id(5),
        memory_mode="disabled",
    )


def _composite(
    *,
    control: _SequentialAgentRunLiveCancellationControl,
    classifier: _Classifier,
    settlement: _TerminalSettlement | None = None,
) -> _ProductionSequentialHttpLiveRunControl:
    return _ProductionSequentialHttpLiveRunControl(
        app_home=Path("/private/tmp/brane-http-live-test"),
        verified_authority_scope="app_home:/private/tmp/brane-http-live-test",
        identity=_identity(),
        control=_bind_bare_control(control, _identity()),
        presenter=None,
        metadata_classifier=classifier,
        settlement=_TerminalSettlement() if settlement is None else settlement,
    )


def _bind_bare_control(
    control: _SequentialAgentRunLiveCancellationControl,
    identity: SequentialHttpConsumedRunIdentity,
    *,
    app_home: Path = Path("/private/tmp/brane-http-live-test"),
) -> _SequentialAgentRunLiveCancellationControl:
    control._app_home = app_home
    control._delegation = SimpleNamespace(
        scope=SimpleNamespace(job_id=identity.job_id, run_id=identity.run_id),
        delegation_id=identity.delegation_id,
    )
    control._host_session = SimpleNamespace(
        host_generation_id=_id(6),
        worker_generation_id=_id(7),
        prior_effect_or_commit_uncertainty_recorded=lambda: False,
    )
    return control


def _start_result(
    *,
    state: str = "cancelled",
    reason_code: str | None = "operator_cancelled",
    response: dict[str, object] | None = None,
) -> AgentRunSequentialCommandResult:
    return parse_agent_run_sequential_command_result(
        {
            "schema_id": AGENT_RUN_SEQUENTIAL_COMMAND_RESULT_SCHEMA_ID,
            "schema_version": AGENT_RUN_SEQUENTIAL_SCHEMA_VERSION,
            "state": state,
            "lifecycle_present": True,
            "challenge_id": _id(1),
            "invocation_id": _id(2),
            "job_id": _id(3),
            "run_id": _id(4),
            "delegation_id": _id(5),
            "reason_code": reason_code,
            "duplicate_state": None,
            "resource_quarantined": False,
            "response": response,
            "observation_lane_state": "disabled",
        },
        command_namespace=AgentRunSequentialCommandNamespace.START,
    )


if __name__ == "__main__":
    unittest.main()

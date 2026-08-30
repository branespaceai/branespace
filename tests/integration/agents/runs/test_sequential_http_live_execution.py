from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import call, patch

from branespace.app.services.agent_runs.sequential.cancellation import (
    SequentialCancellationResult,
)
from branespace.app.services.agent_runs.sequential.foreground_execution import (
    _execute_consumed_sequential_agent_run_foreground,
)
from branespace.app.services.agent_runs.sequential.generated_artifact_handoff import (
    SequentialGeneratedArtifactHandoff,
)
from branespace.app.services.agent_runs.sequential.http_challenge_contracts import (
    SequentialHttpCancellationCommand,
    SequentialHttpOperationApprovalQueryState,
)
from branespace.app.services.agent_runs.sequential.http_challenge_live_control import (
    SequentialHttpLiveControlPublication,
)
from branespace.app.services.agent_runs.sequential.http_command_metadata import (
    SequentialHttpDurableMetadataEvidence,
    SequentialHttpDurableMetadataState,
    SequentialHttpMetadataReadPurpose,
)
from branespace.app.services.agent_runs.sequential.http_live_execution import (
    ProductionSequentialHttpConsumedRunExecutor,
    _ProductionSequentialHttpLiveRunControl,
    _TerminalSettlement,
)
from branespace.app.services.agent_runs.sequential.http_production_owner import (
    SequentialHttpConsumedRunIdentity,
)
from branespace.app.services.agent_runs.sequential.initial_currentness import (
    SequentialRunConsumedLiveCustody,
)
from branespace.app.services.agent_runs.sequential.live_cancellation import (
    _SequentialAgentRunLiveCancellationControl,
)
from branespace.app.services.agent_runs.sequential.web_computer_operation_approval import (
    SequentialWebComputerOperationApprovalPresenter,
)
from branespace.app.services.agent_sessions.operation_workspace import (
    AgentSessionOperationWorkspace,
)
from branespace.app.services.computer_executions.process_gates import (
    ComputerExecutionProcessGates,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.agents.agent_run_artifacts import (
    AgentRunArtifactDraft,
    AgentRunNativeImageArtifactDrafts,
)
from branespace.kernel.domain.agents.sequential_command_results import (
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


class _Slot:
    def __init__(self) -> None:
        self.closed = False

    def _close_from_owner(self) -> None:
        self.closed = True


class _Connection:
    def close(self) -> None:
        return None


class SequentialHttpLiveExecutionTests(unittest.TestCase):
    def test_exact_revision_reaches_control_and_fresh_projection(self) -> None:
        control = object.__new__(_SequentialAgentRunLiveCancellationControl)
        classifier = _Classifier(SequentialHttpDurableMetadataState.REVISION_CONFLICT)
        settlement = _TerminalSettlement()
        settlement.publish(_start_result(reason_code="host_shutdown"))
        composite = _composite(
            control=control,
            classifier=classifier,
            settlement=settlement,
        )
        command = SequentialHttpCancellationCommand(
            job_id=_id(3),
            run_id=_id(4),
            expected_delegation_revision=7,
        )
        with patch.object(
            _SequentialAgentRunLiveCancellationControl,
            "cancel",
            side_effect=(
                SequentialCancellationResult(
                    state="revision_conflict",
                    reason_code="delegation_revision_changed",
                    delegation_revision=8,
                ),
                SequentialCancellationResult(
                    state="revoked",
                    reason_code="host_shutdown",
                    delegation_revision=8,
                ),
            ),
        ) as cancel:
            result = composite.cancel(command)
            composite.request_host_shutdown()

        self.assertEqual(
            cancel.call_args_list,
            [
                call(
                    reason_code="operator_cancelled",
                    expected_delegation_revision=7,
                ),
                call(reason_code="host_shutdown"),
            ],
        )
        self.assertIs(result.state, AgentRunSequentialCommandResultState.REVISION_CONFLICT)
        self.assertEqual(
            classifier.calls[0][1],
            SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION,
        )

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
        command = SequentialHttpCancellationCommand(
            job_id=_id(3),
            run_id=_id(4),
            expected_delegation_revision=7,
        )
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
        command = SequentialHttpCancellationCommand(
            job_id=_id(3),
            run_id=_id(4),
            expected_delegation_revision=7,
        )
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

    def test_host_shutdown_is_one_use_and_uses_latest_revision(self) -> None:
        control = object.__new__(_SequentialAgentRunLiveCancellationControl)
        settlement = _TerminalSettlement()
        settlement.publish(_start_result(reason_code="host_shutdown"))
        composite = _composite(
            control=control,
            classifier=_Classifier(SequentialHttpDurableMetadataState.CANCELLED),
            settlement=settlement,
        )
        with patch.object(
            _SequentialAgentRunLiveCancellationControl,
            "cancel",
            side_effect=(
                SequentialCancellationResult(
                    state="unavailable",
                    reason_code="cancellation_unavailable",
                ),
                SequentialCancellationResult(
                    state="revoked",
                    reason_code="host_shutdown",
                    delegation_revision=8,
                ),
            ),
        ) as cancel:
            composite.request_host_shutdown()
            composite.request_host_shutdown()
            composite.request_host_shutdown()
        self.assertEqual(
            cancel.call_args_list,
            [
                call(reason_code="host_shutdown"),
                call(reason_code="host_shutdown"),
            ],
        )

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
        command = SequentialHttpCancellationCommand(
            job_id=_id(3),
            run_id=_id(4),
            expected_delegation_revision=7,
        )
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
            self.assertTrue(projection_entered.wait(timeout=2))
            shutdown.start()
            self.assertTrue(shutdown_entered.wait(timeout=2))
            self.assertTrue(shutdown_returned.wait(timeout=0.5))
            self.assertEqual(calls, ["operator_cancelled"])
            release_projection.set()
            operator.join(timeout=2)
            composite.request_host_shutdown()
            shutdown.join(timeout=2)

        self.assertFalse(operator.is_alive())
        self.assertFalse(shutdown.is_alive())
        self.assertEqual(failures, [])
        self.assertEqual(calls, ["operator_cancelled", "host_shutdown"])

    def test_executor_publishes_control_before_worker_execution(self) -> None:
        identity = _identity()
        result = _start_result()
        slot = _Slot()
        events: list[str] = []
        published: list[_ProductionSequentialHttpLiveRunControl] = []
        app_home = Path("/private/tmp/brane-ž-http-live-test")
        alias_scope = "app_home:/private/tmp/http-live-alias/../brane-ž-http-live-test"

        def execute(**kwargs):
            kwargs["live_control_ready"](
                _bare_control(identity, app_home=app_home),
                None,
            )
            events.append("worker")
            return SimpleNamespace(job_id=identity.job_id, run_id=identity.run_id)

        def publish(control):
            published.append(control)
            events.append("published")

        executor = ProductionSequentialHttpConsumedRunExecutor(
            app_home=app_home,
            verified_authority_scope=alias_scope,
            computer_process_gates=ComputerExecutionProcessGates(),
            metadata_classifier=_Classifier(SequentialHttpDurableMetadataState.RUNNING),
            generated_artifact_handoff=SequentialGeneratedArtifactHandoff(),
        )
        with (
            patch(
                "branespace.app.services.agent_runs.sequential.http_live_execution."
                "_open_sequential_http_live_execution_slot",
                return_value=slot,
            ),
            patch(
                "branespace.app.services.agent_runs.sequential.http_live_execution."
                "connect_existing_database",
                return_value=_Connection(),
            ),
            patch(
                "branespace.app.services.agent_runs.sequential.http_live_execution."
                "_execute_consumed_sequential_agent_run_foreground",
                side_effect=execute,
            ),
            patch(
                "branespace.app.services.agent_runs.sequential.http_live_execution."
                "project_sequential_execution_start_result",
                return_value=result,
            ),
            patch.object(
                SequentialHttpLiveControlPublication,
                "publish",
                side_effect=publish,
            ),
        ):
            actual = executor.execute_consumed_run(
                identity=identity,
                live_custody=object.__new__(SequentialRunConsumedLiveCustody),
                live_control=object.__new__(SequentialHttpLiveControlPublication),
            )

        self.assertIs(actual, result)
        self.assertEqual(events, ["published", "worker"])
        preflight = published[0].preflight_cancellation(
            SequentialHttpCancellationCommand(
                job_id=identity.job_id,
                run_id=identity.run_id,
                expected_delegation_revision=7,
            ),
            verified_authority_scope=alias_scope,
        )
        self.assertEqual(preflight.authority_scope, alias_scope)
        self.assertTrue(slot.closed)

    def test_executor_hands_success_artifacts_outside_the_exact_http_wire_result(self) -> None:
        identity = _identity()
        result = _successful_start_result()
        slot = _Slot()
        handoff = SequentialGeneratedArtifactHandoff()
        draft = AgentRunArtifactDraft(
            position=1,
            display_name="generated.png",
            media_type="image/png",
            content=b"\x89PNG\r\n\x1a\nexact image bytes",
        )
        with tempfile.TemporaryDirectory() as temporary:
            app_home = ensure_home(Path(temporary) / ".branespace")
            workspace = AgentSessionOperationWorkspace.prepare(
                home=app_home,
                turn_id=_id(15),
                attachments=(),
            )
            handoff.expect(
                invocation_id=identity.invocation_id,
                operation_workspace=workspace,
            )

            def execute(**kwargs):
                self.assertIs(kwargs["output_workspace"], workspace)
                return SimpleNamespace(
                    job_id=identity.job_id,
                    run_id=identity.run_id,
                    generated_artifacts=AgentRunNativeImageArtifactDrafts((draft,)),
                )

            executor = ProductionSequentialHttpConsumedRunExecutor(
                app_home=app_home,
                verified_authority_scope=f"app_home:{app_home}",
                computer_process_gates=ComputerExecutionProcessGates(),
                metadata_classifier=_Classifier(SequentialHttpDurableMetadataState.RUNNING),
                generated_artifact_handoff=handoff,
            )
            with (
                patch(
                    "branespace.app.services.agent_runs.sequential.http_live_execution."
                    "_open_sequential_http_live_execution_slot",
                    return_value=slot,
                ),
                patch(
                    "branespace.app.services.agent_runs.sequential.http_live_execution."
                    "connect_existing_database",
                    return_value=_Connection(),
                ),
                patch(
                    "branespace.app.services.agent_runs.sequential.http_live_execution."
                    "_execute_consumed_sequential_agent_run_foreground",
                    side_effect=execute,
                ),
                patch(
                    "branespace.app.services.agent_runs.sequential.http_live_execution."
                    "project_sequential_execution_start_result",
                    return_value=result,
                ),
            ):
                actual = executor.execute_consumed_run(
                    identity=identity,
                    live_custody=object.__new__(SequentialRunConsumedLiveCustody),
                    live_control=object.__new__(SequentialHttpLiveControlPublication),
                )

            wire_payload = actual.to_payload()
            self.assertEqual(len(wire_payload), 14)
            self.assertNotIn("artifacts", wire_payload)
            self.assertNotIn("generated.png", json.dumps(wire_payload))
            self.assertEqual(
                handoff.claim_proven_success(
                    invocation_id=identity.invocation_id,
                    job_id=identity.job_id,
                    run_id=identity.run_id,
                ),
                (draft,),
            )
        self.assertTrue(slot.closed)

    def test_executor_identity_drift_closes_presenter_slot_and_settlement(self) -> None:
        identity = _identity()
        slot = _Slot()
        presenter = object.__new__(SequentialWebComputerOperationApprovalPresenter)
        presenter._challenge_id = identity.challenge_id
        presenter._identity = SimpleNamespace(
            job_id=identity.job_id,
            run_id=identity.run_id,
            delegation_id=identity.delegation_id,
        )
        published: list[_ProductionSequentialHttpLiveRunControl] = []

        app_home = Path("/private/tmp/brane-http-live-test")

        def execute(**kwargs):
            selected = kwargs["approval_presenter_factory"](
                SimpleNamespace(computer=object()),
                object(),
            )
            kwargs["live_control_ready"](
                _bare_control(identity, app_home=app_home),
                selected,
            )
            return SimpleNamespace(job_id=_id(99), run_id=identity.run_id)

        executor = ProductionSequentialHttpConsumedRunExecutor(
            app_home=app_home,
            verified_authority_scope=("app_home:/private/tmp/brane-http-live-test"),
            computer_process_gates=ComputerExecutionProcessGates(),
            metadata_classifier=_Classifier(SequentialHttpDurableMetadataState.RUNNING),
            generated_artifact_handoff=SequentialGeneratedArtifactHandoff(),
        )
        with (
            patch(
                "branespace.app.services.agent_runs.sequential.http_live_execution."
                "_open_sequential_http_live_execution_slot",
                return_value=slot,
            ),
            patch(
                "branespace.app.services.agent_runs.sequential.http_live_execution."
                "connect_existing_database",
                return_value=_Connection(),
            ),
            patch(
                "branespace.app.services.agent_runs.sequential.http_live_execution."
                "_execute_consumed_sequential_agent_run_foreground",
                side_effect=execute,
            ),
            patch(
                "branespace.app.services.agent_runs.sequential.http_live_execution."
                "build_sequential_web_computer_operation_approval_presenter",
                return_value=presenter,
            ),
            patch.object(
                SequentialHttpLiveControlPublication,
                "publish",
                side_effect=lambda control: published.append(control),
            ),
            patch.object(
                SequentialWebComputerOperationApprovalPresenter,
                "close",
            ) as close_presenter,
            self.assertRaises(RuntimeError),
        ):
            executor.execute_consumed_run(
                identity=identity,
                live_custody=object.__new__(SequentialRunConsumedLiveCustody),
                live_control=object.__new__(SequentialHttpLiveControlPublication),
            )

        self.assertEqual(len(published), 1)
        self.assertIsNone(published[0]._settlement.wait())
        close_presenter.assert_called_once_with()
        self.assertTrue(slot.closed)

    def test_partial_http_hook_pair_is_rejected_before_custody_claim(self) -> None:
        with self.assertRaises(TypeError):
            _execute_consumed_sequential_agent_run_foreground(
                live_custody=object(),
                computer_process_gates=ComputerExecutionProcessGates(),
                event_reader=object(),
                cancellation_slot=None,
                approval_presenter_factory=lambda *_args: None,
                live_control_ready=None,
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


def _bare_control(
    identity: SequentialHttpConsumedRunIdentity,
    *,
    app_home: Path = Path("/private/tmp/brane-http-live-test"),
) -> _SequentialAgentRunLiveCancellationControl:
    control = object.__new__(_SequentialAgentRunLiveCancellationControl)
    return _bind_bare_control(control, identity, app_home=app_home)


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
    reason_code: str = "operator_cancelled",
) -> AgentRunSequentialCommandResult:
    return parse_agent_run_sequential_command_result(
        {
            "schema_id": AGENT_RUN_SEQUENTIAL_COMMAND_RESULT_SCHEMA_ID,
            "schema_version": AGENT_RUN_SEQUENTIAL_SCHEMA_VERSION,
            "state": "cancelled",
            "lifecycle_present": True,
            "challenge_id": _id(1),
            "invocation_id": _id(2),
            "job_id": _id(3),
            "run_id": _id(4),
            "delegation_id": _id(5),
            "reason_code": reason_code,
            "duplicate_state": None,
            "resource_quarantined": False,
            "response": None,
            "observation_lane_state": "disabled",
        },
        command_namespace=AgentRunSequentialCommandNamespace.START,
    )


def _successful_start_result() -> AgentRunSequentialCommandResult:
    return parse_agent_run_sequential_command_result(
        {
            "schema_id": AGENT_RUN_SEQUENTIAL_COMMAND_RESULT_SCHEMA_ID,
            "schema_version": AGENT_RUN_SEQUENTIAL_SCHEMA_VERSION,
            "state": "succeeded",
            "lifecycle_present": True,
            "challenge_id": _id(1),
            "invocation_id": _id(2),
            "job_id": _id(3),
            "run_id": _id(4),
            "delegation_id": _id(5),
            "reason_code": None,
            "duplicate_state": None,
            "resource_quarantined": False,
            "response": {
                "schema_id": "agent.run.sequential.response.v1",
                "schema_version": 1,
                "job_id": _id(3),
                "run_id": _id(4),
                "move_count": 1,
                "final_move_id": _id(8),
                "output": [{"type": "text", "text": "Done."}],
            },
            "observation_lane_state": "disabled",
        },
        command_namespace=AgentRunSequentialCommandNamespace.START,
    )


if __name__ == "__main__":
    unittest.main()

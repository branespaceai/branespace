from __future__ import annotations

import copy
import pickle
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import branespace.app.runtime.agent_run_worker as worker_module
import branespace.app.services.agent_runs.sequential.foreground_execution as foreground_module
import branespace.app.services.agent_runs.sequential.production_execution_preparation as production
from branespace.app.runtime.agent_run_worker import (
    AgentRunSequentialWorkerLaunchFailedError,
)
from branespace.app.services.agent_runs.sequential.cancellation import (
    SEQUENTIAL_CANCELLATION_OUTCOME_UNKNOWN_REASON,
    SequentialCancellationResult,
)
from branespace.app.services.agent_runs.sequential.coordinator_results import (
    SequentialAgentRunExecutionResult,
)
from branespace.app.services.agent_runs.sequential.foreground_execution import (
    LocalCliSequentialRunInitialOutcome,
    LocalCliSequentialRunInitialReason,
    SequentialAgentRunLiveCancellationRequestResult,
    create_sequential_agent_run_live_cancellation,
    invoke_prepared_memory_disabled_local_cli_sequential_run,
)
from branespace.app.services.agent_runs.sequential.host_session import (
    SequentialAgentWorkerHostSession,
)
from branespace.app.services.agent_runs.sequential.initial_challenge import (
    SequentialRunInitialChallengePreparationState,
    SequentialRunInitialChallengeState,
)
from branespace.app.services.agent_runs.sequential.inspection import (
    SequentialAgentRunInspector,
)
from branespace.app.services.agent_runs.sequential.memory_observation import (
    SequentialMemoryObservationResult,
)
from branespace.app.services.agent_runs.sequential.preparation import (
    prepare_memory_bound_local_cli_sequential_run,
    prepare_memory_disabled_local_cli_sequential_run,
    present_and_initialize_memory_bound_local_cli_sequential_run,
    present_and_initialize_memory_disabled_local_cli_sequential_run,
)
from branespace.app.services.agent_runs.sequential.preparation_results import (
    LocalCliSequentialRunPreparationReason,
    PreparedLocalCliSequentialRun,
)
from branespace.app.services.agent_runs.sequential.sqlite_inspection import (
    SQLiteSequentialInspectionSnapshotReader,
)
from branespace.app.services.agent_runs.sequential.terminalization import (
    SequentialTerminalizationResult,
)
from branespace.app.services.computer_executions.process_gates import (
    ComputerExecutionProcessGates,
    ComputerExecutionProcessGateShutdownState,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.plugin_settings.store import SQLitePluginSettingsStore
from branespace.data_layer.sqlite.runtime.store import SQLiteRuntimeStore
from branespace.kernel.domain.agents.sequential_session_metadata import (
    validate_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.extensions.runtime import JobState, RunState
from tests.support.agents.sequential_runtime import (
    AGENT_PLUGIN_ID,
    AGENT_PROVIDER_ID,
    AGENT_VERSION,
    SequentialRuntimeFixture,
    sequential_runtime_fixture,
)
from tests.support.memory.operation_plan_dependencies import (
    MODEL_INFER_PROVIDER_ID,
    RETENTION_MODEL_ID,
)
from tests.support.models.openai_runtime import RecordingReadWriteVault

_PRIVATE_GOAL = "public-preparation-private-goal-860d1cf2"
_HANDLER_SOURCE = (
    "def handle(request, context):\n"
    "    return {'schema_version': 1, 'output': "
    "[{'type': 'text', 'text': request['goal'][0]['text']}]}\n"
)


class _DecisionTerminal:
    def __init__(self, *, approved: bool) -> None:
        self._approved = approved

    def __enter__(self) -> _DecisionTerminal:
        return self

    def __exit__(self, *_values: object) -> None:
        return None

    def present_and_confirm_prepared(
        self,
        *,
        display_bytes: bytes,
        expected_phrase: bytes,
    ) -> bool:
        if b"Memory: disabled" not in display_bytes or not expected_phrase.startswith(b"run "):
            raise AssertionError("Memory-disabled initial Run plan was not presented exactly")
        return self._approved


class _BoundDenialTerminal(_DecisionTerminal):
    def present_and_confirm_prepared(
        self,
        *,
        display_bytes: bytes,
        expected_phrase: bytes,
    ) -> bool:
        if b"Memory: bound" not in display_bytes or not expected_phrase.startswith(b"run "):
            raise AssertionError("Memory-bound initial Run plan was not presented exactly")
        return False


class SequentialAgentPublicPreparationTests(unittest.TestCase):
    def test_preparation_seals_explicit_disabled_profile_and_denial_consumes_owner(
        self,
    ) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
            ) as fixture,
        ):
            result = _prepare(fixture)

            self.assertIs(result.state, SequentialRunInitialChallengePreparationState.PREPARED)
            self.assertIs(result.reason, LocalCliSequentialRunPreparationReason.PREPARED)
            self.assertIs(type(result.prepared), PreparedLocalCliSequentialRun)
            assert result.prepared is not None
            plan = result.prepared.prepare_result.plan.payload
            request = result.prepared.prepare_result.challenge_packet.prepare_request.payload
            self.assertEqual(plan["agent_provider_id"], AGENT_PROVIDER_ID)
            self.assertEqual(plan["model_provider_id"], MODEL_INFER_PROVIDER_ID)
            self.assertEqual(plan["model_id"], RETENTION_MODEL_ID)
            self.assertEqual(plan["command_origin"], "local.cli")
            self.assertEqual(plan["memory_mode"], "disabled")
            self.assertIsNone(plan["memory_plugin_id"])
            self.assertIsNone(plan["memory_recall_provider_id"])
            self.assertIsNone(plan["memory_observe_provider_id"])
            self.assertIsNone(plan["memory_scope_id"])
            self.assertEqual(plan["computer_cwd"], "/tmp")
            self.assertEqual(plan["computer_allowance"], 2)
            self.assertEqual(plan["delegation_lifetime_seconds"], 60)
            self.assertEqual(plan["request"], request["request"])
            self.assertNotIn(_PRIVATE_GOAL, repr(result))
            self.assertNotIn(_PRIVATE_GOAL, repr(result.prepared))
            self.assertFalse(hasattr(result.prepared, "to_transport_payload"))
            with self.assertRaises(TypeError):
                copy.copy(result.prepared)
            with self.assertRaises(TypeError):
                pickle.dumps(result.prepared)
            with ThreadPoolExecutor(max_workers=1) as executor:
                wrong_thread = executor.submit(lambda: result.prepared.prepare_result)
                with self.assertRaises(RuntimeError):
                    wrong_thread.result()

            with patch(
                "branespace.app.services.agent_runs.sequential.initial_challenge_presenter."
                "open_local_computer_execution_controlling_terminal",
                return_value=_DecisionTerminal(approved=False),
            ):
                denied = present_and_initialize_memory_disabled_local_cli_sequential_run(
                    prepared=result.prepared
                )
            self.assertIs(denied.state, SequentialRunInitialChallengeState.DENIED)
            self.assertIsNone(denied.live_custody)
            with self.assertRaises(RuntimeError):
                present_and_initialize_memory_disabled_local_cli_sequential_run(
                    prepared=result.prepared
                )

    def test_approved_preparation_initializes_exact_memory_disabled_job(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
            ) as fixture,
        ):
            prepared = _prepare(fixture).prepared
            assert prepared is not None
            with patch(
                "branespace.app.services.agent_runs.sequential.initial_challenge_presenter."
                "open_local_computer_execution_controlling_terminal",
                return_value=_DecisionTerminal(approved=True),
            ):
                initialized = present_and_initialize_memory_disabled_local_cli_sequential_run(
                    prepared=prepared
                )
            self.assertIs(initialized.state, SequentialRunInitialChallengeState.INITIALIZED)
            self.assertIsNotNone(initialized.live_custody)
            self.assertIsNotNone(initialized.challenge)
            assert initialized.challenge is not None
            with closing(connect_existing_database(database_path(fixture.app_home))) as connection:
                job = SQLiteRuntimeStore(connection).get_job(
                    initialized.challenge.payload["job_id"]
                )
            self.assertIsNotNone(job)
            assert job is not None
            metadata = validate_sequential_agent_run_job_metadata(job.payload)
            binding = metadata["binding"]
            self.assertEqual(binding["memory_mode"], "disabled")
            self.assertTrue(
                all(
                    binding[field_name] is None
                    for field_name in (
                        "memory_plugin_id",
                        "memory_scope_id",
                        "memory_scope_digest",
                        "memory_recall_provider_id",
                        "memory_recall_binding_digest",
                        "memory_recall_authority_scope_digest",
                        "memory_observe_provider_id",
                        "memory_observe_binding_digest",
                        "memory_observe_authority_scope_digest",
                        "memory_recipient_id",
                        "memory_downstream_flow_id",
                        "memory_policy_id",
                        "memory_limits_id",
                        "memory_recall_dependency_id",
                        "memory_observe_dependency_id",
                    )
                )
            )
            self.assertNotIn(_PRIVATE_GOAL, repr(job.payload))
            assert initialized.live_custody is not None
            initialized.live_custody._revoke_before_worker_launch()

    def test_settings_drift_is_denied_before_session_initialization(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
            ) as fixture,
        ):
            prepared = _prepare(fixture).prepared
            assert prepared is not None
            with closing(connect_existing_database(database_path(fixture.app_home))) as connection:
                SQLitePluginSettingsStore(connection).upsert(
                    plugin_id=AGENT_PLUGIN_ID,
                    plugin_version=AGENT_VERSION,
                    manifest_digest=_agent_manifest_digest(fixture),
                    revision="settings-r2",
                    settings={"mode": "changed"},
                )
                connection.commit()
            with patch(
                "branespace.app.services.agent_runs.sequential.initial_challenge_presenter."
                "open_local_computer_execution_controlling_terminal",
                return_value=_DecisionTerminal(approved=True),
            ):
                denied = present_and_initialize_memory_disabled_local_cli_sequential_run(
                    prepared=prepared
                )
            self.assertIs(denied.state, SequentialRunInitialChallengeState.DENIED)
            self.assertIsNone(denied.live_custody)

    def test_unknown_agent_selection_returns_only_sanitized_unavailable(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
            ) as fixture,
        ):
            result = _prepare(fixture, agent_provider_id="agent.provider.missing")
            self.assertIs(
                result.state,
                SequentialRunInitialChallengePreparationState.UNAVAILABLE,
            )
            self.assertIs(
                result.reason,
                LocalCliSequentialRunPreparationReason.UNAVAILABLE,
            )
            self.assertIsNone(result.prepared)
            self.assertNotIn("agent.provider.missing", repr(result))

    def test_public_foreground_facade_executes_once_and_leaves_gates_caller_owned(
        self,
    ) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
            ) as fixture,
        ):
            prepared = _prepare(fixture).prepared
            assert prepared is not None
            gates = ComputerExecutionProcessGates()
            cancellation = create_sequential_agent_run_live_cancellation()
            self.assertNotIn(_PRIVATE_GOAL, repr(cancellation))
            with self.assertRaises(TypeError):
                copy.copy(cancellation)
            with self.assertRaises(TypeError):
                copy.deepcopy(cancellation)
            with self.assertRaises(TypeError):
                pickle.dumps(cancellation)
            owner_cancel = cancellation.cancel()
            self.assertEqual(owner_cancel.state, "unavailable")
            before = _lifecycle_counts(fixture.app_home)
            try:
                with (
                    patch(
                        "branespace.app.services.agent_runs.sequential."
                        "initial_challenge_presenter."
                        "open_local_computer_execution_controlling_terminal",
                        return_value=_DecisionTerminal(approved=True),
                    ),
                    patch.object(gates, "begin_shutdown", wraps=gates.begin_shutdown) as begin,
                    patch.object(gates, "finish_shutdown", wraps=gates.finish_shutdown) as finish,
                ):
                    result = _invoke_disabled(
                        fixture,
                        prepared=prepared,
                        computer_process_gates=gates,
                        live_cancellation=cancellation,
                    )
                begin.assert_not_called()
                finish.assert_not_called()

                self.assertIs(type(result), SequentialAgentRunExecutionResult)
                assert isinstance(result, SequentialAgentRunExecutionResult)
                self.assertEqual(
                    (result.state, result.reason_code),
                    ("succeeded", "provider handler returned a JSON object."),
                )
                self.assertEqual(result.response["move_count"], 0)
                self.assertEqual(
                    result.response["output"],
                    [{"type": "text", "text": _PRIVATE_GOAL}],
                )
                self.assertNotIn(_PRIVATE_GOAL, repr(result))
                self.assertEqual(
                    _lifecycle_counts(fixture.app_home),
                    (before[0] + 1, before[1] + 1),
                )
                with closing(
                    connect_existing_database(database_path(fixture.app_home))
                ) as connection:
                    runtime = SQLiteRuntimeStore(connection)
                    job = runtime.get_job(result.job_id)
                    run = runtime.get_run(result.run_id)
                self.assertIs(job.state, JobState.COMPLETED)
                self.assertIs(run.state, RunState.COMPLETED)

                with ThreadPoolExecutor(max_workers=1) as executor:
                    late = executor.submit(cancellation.cancel).result()
                self.assertIs(type(late), SequentialAgentRunLiveCancellationRequestResult)
                self.assertEqual(late.state, "unavailable")
                self.assertFalse(hasattr(late, "revocation_custody"))

                with (
                    patch.object(
                        production,
                        "launch_agent_run_sequential_worker",
                    ) as duplicate_launch,
                    self.assertRaises(RuntimeError),
                ):
                    _invoke_disabled(
                        fixture,
                        prepared=prepared,
                        computer_process_gates=gates,
                    )
                duplicate_launch.assert_not_called()
            finally:
                shutdown = gates.finish_shutdown(timeout_seconds=0.0)
                self.assertIs(shutdown.state, ComputerExecutionProcessGateShutdownState.COMPLETE)

    def test_public_foreground_strips_private_continuation_and_nested_output(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
            ) as fixture,
        ):
            prepared = _prepare(fixture).prepared
            assert prepared is not None
            gates = ComputerExecutionProcessGates()
            terminal_event_id = str(uuid4())
            observation = SequentialMemoryObservationResult(
                agent_terminal_state="completed",
                observation_lane_state="disabled",
                coordination_state="outcome_unknown",
            )

            def unsafe_internal_result(_custody: object) -> SequentialAgentRunExecutionResult:
                with closing(
                    connect_existing_database(database_path(fixture.app_home))
                ) as connection:
                    job_id = connection.execute(
                        "SELECT id FROM jobs ORDER BY rowid DESC LIMIT 1"
                    ).fetchone()[0]
                    run_id = connection.execute(
                        "SELECT id FROM runs ORDER BY rowid DESC LIMIT 1"
                    ).fetchone()[0]
                value = object.__new__(SequentialAgentRunExecutionResult)
                for field_name, field_value in (
                    ("state", "outcome_unknown"),
                    ("reason_code", "memory_observation_outcome_unknown"),
                    ("job_id", job_id),
                    ("run_id", run_id),
                    ("response", None),
                    (
                        "terminalization",
                        SequentialTerminalizationResult(
                            state="succeeded",
                            reason_code="provider handler returned a JSON object.",
                            response={"private": _PRIVATE_GOAL},
                            terminal_event_id=terminal_event_id,
                            delegation_revision=7,
                        ),
                    ),
                    ("observation", observation),
                    ("_cancellation_continuation", object()),
                ):
                    object.__setattr__(value, field_name, field_value)
                return value

            try:
                with (
                    patch(
                        "branespace.app.services.agent_runs.sequential."
                        "initial_challenge_presenter."
                        "open_local_computer_execution_controlling_terminal",
                        return_value=_DecisionTerminal(approved=True),
                    ),
                    patch.object(
                        foreground_module,
                        "_launch_and_prepare_sequential_agent_run_execution",
                        return_value=SimpleNamespace(state="prepared", custody=object()),
                    ),
                    patch.object(
                        foreground_module.SequentialAgentRunCoordinator,
                        "run",
                        side_effect=unsafe_internal_result,
                    ) as execute,
                ):
                    result = _invoke_disabled(
                        fixture,
                        prepared=prepared,
                        computer_process_gates=gates,
                    )
                execute.assert_called_once()
                self.assertEqual(
                    (result.state, result.reason_code),
                    ("outcome_unknown", "memory_observation_outcome_unknown"),
                )
                self.assertIsNone(result.response)
                assert result.terminalization is not None
                self.assertIsNone(result.terminalization.response)
                self.assertEqual(result.terminalization.terminal_event_id, terminal_event_id)
                self.assertEqual(result.terminalization.delegation_revision, 7)
                self.assertIs(result.observation, observation)
                self.assertIsNone(object.__getattribute__(result, "_cancellation_continuation"))
                self.assertNotIn(_PRIVATE_GOAL, repr(result.terminalization))
            finally:
                gates.finish_shutdown(timeout_seconds=0.0)

    def test_public_cancellation_reports_control_dispatch_exception_as_unknown(
        self,
    ) -> None:
        class _DispatchFailure:
            def cancel(self, *, reason_code: str) -> None:
                self.assert_reason(reason_code)
                raise RuntimeError(_PRIVATE_GOAL)

            @staticmethod
            def assert_reason(reason_code: str) -> None:
                if reason_code != "operator_cancelled":
                    raise AssertionError("unexpected cancellation reason")

        cancellation = create_sequential_agent_run_live_cancellation()
        with (
            patch(
                "branespace.app.services.agent_runs.sequential.foreground_execution."
                "_SequentialAgentLiveCancellationControlSlot._wait_until_owner_settles",
                return_value=_DispatchFailure(),
            ),
            ThreadPoolExecutor(max_workers=1) as executor,
        ):
            result = executor.submit(cancellation.cancel).result()
        self.assertEqual(
            (result.state, result.reason_code, result.delegation_revision),
            (
                "outcome_unknown",
                SEQUENTIAL_CANCELLATION_OUTCOME_UNKNOWN_REASON,
                None,
            ),
        )
        self.assertNotIn(_PRIVATE_GOAL, repr(result))

        class _UnknownWithRevision:
            @staticmethod
            def cancel(*, reason_code: str) -> SequentialCancellationResult:
                if reason_code != "operator_cancelled":
                    raise AssertionError("unexpected cancellation reason")
                return SequentialCancellationResult(
                    state="outcome_unknown",
                    reason_code=SEQUENTIAL_CANCELLATION_OUTCOME_UNKNOWN_REASON,
                    delegation_revision=3,
                )

        cancellation = create_sequential_agent_run_live_cancellation()
        with (
            patch(
                "branespace.app.services.agent_runs.sequential.foreground_execution."
                "_SequentialAgentLiveCancellationControlSlot._wait_until_owner_settles",
                return_value=_UnknownWithRevision(),
            ),
            ThreadPoolExecutor(max_workers=1) as executor,
        ):
            result = executor.submit(cancellation.cancel).result()
        self.assertEqual(
            (result.state, result.reason_code, result.delegation_revision),
            ("outcome_unknown", SEQUENTIAL_CANCELLATION_OUTCOME_UNKNOWN_REASON, None),
        )

    def test_public_foreground_denial_is_sanitized_and_creates_no_lifecycle(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
            ) as fixture,
        ):
            prepared = _prepare(fixture).prepared
            assert prepared is not None
            before = _lifecycle_counts(fixture.app_home)
            gates = ComputerExecutionProcessGates()
            cancellation = create_sequential_agent_run_live_cancellation()
            try:
                with ThreadPoolExecutor(max_workers=1) as executor:
                    wrong_thread = executor.submit(
                        _invoke_disabled,
                        fixture,
                        prepared=prepared,
                        computer_process_gates=gates,
                        live_cancellation=cancellation,
                    )
                    with self.assertRaises(RuntimeError):
                        wrong_thread.result()
                self.assertEqual(_lifecycle_counts(fixture.app_home), before)
                with (
                    patch(
                        "branespace.app.services.agent_runs.sequential."
                        "initial_challenge_presenter."
                        "open_local_computer_execution_controlling_terminal",
                        return_value=_DecisionTerminal(approved=False),
                    ),
                    patch.object(
                        production,
                        "launch_agent_run_sequential_worker",
                    ) as worker_launch,
                ):
                    result = _invoke_disabled(
                        fixture,
                        prepared=prepared,
                        computer_process_gates=gates,
                        live_cancellation=cancellation,
                    )
                self.assertIs(type(result), LocalCliSequentialRunInitialOutcome)
                assert isinstance(result, LocalCliSequentialRunInitialOutcome)
                self.assertIs(result.state, SequentialRunInitialChallengeState.DENIED)
                self.assertIs(result.reason, LocalCliSequentialRunInitialReason.APPROVAL_DENIED)
                self.assertEqual(_lifecycle_counts(fixture.app_home), before)
                self.assertNotIn(_PRIVATE_GOAL, repr(result))
                worker_launch.assert_not_called()
            finally:
                gates.finish_shutdown(timeout_seconds=0.0)

    def test_memory_disabled_foreground_rejects_bound_preparation_before_claim(
        self,
    ) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
            ) as fixture,
        ):
            prepared = _prepare_bound(fixture).prepared
            assert prepared is not None
            before = _lifecycle_counts(fixture.app_home)
            gates = ComputerExecutionProcessGates()
            try:
                with (
                    patch(
                        "branespace.app.services.agent_runs.sequential."
                        "initial_challenge_presenter."
                        "open_local_computer_execution_controlling_terminal"
                    ) as presenter,
                    patch.object(
                        production,
                        "launch_agent_run_sequential_worker",
                    ) as worker_launch,
                    self.assertRaises(TypeError),
                ):
                    _invoke_disabled(
                        fixture,
                        prepared=prepared,
                        computer_process_gates=gates,
                    )
                presenter.assert_not_called()
                worker_launch.assert_not_called()
                self.assertEqual(_lifecycle_counts(fixture.app_home), before)
                self.assertEqual(
                    prepared.prepare_result.plan.payload["memory_mode"],
                    "bound",
                )

                with patch(
                    "branespace.app.services.agent_runs.sequential."
                    "initial_challenge_presenter."
                    "open_local_computer_execution_controlling_terminal",
                    return_value=_BoundDenialTerminal(approved=False),
                ):
                    denied = present_and_initialize_memory_bound_local_cli_sequential_run(
                        prepared=prepared,
                    )
                self.assertIs(denied.state, SequentialRunInitialChallengeState.DENIED)
                self.assertEqual(_lifecycle_counts(fixture.app_home), before)
            finally:
                gates.finish_shutdown(timeout_seconds=0.0)

    def test_public_foreground_maps_known_launch_failure_without_relaunch(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
            ) as fixture,
        ):
            prepared = _prepare(fixture).prepared
            assert prepared is not None
            failure = _proven_worker_launch_failure(fixture)
            gates = ComputerExecutionProcessGates()
            try:
                with (
                    patch(
                        "branespace.app.services.agent_runs.sequential."
                        "initial_challenge_presenter."
                        "open_local_computer_execution_controlling_terminal",
                        return_value=_DecisionTerminal(approved=True),
                    ),
                    patch.object(
                        production,
                        "launch_agent_run_sequential_worker",
                        side_effect=failure,
                    ) as worker_launch,
                ):
                    result = _invoke_disabled(
                        fixture,
                        prepared=prepared,
                        computer_process_gates=gates,
                    )
                self.assertIs(type(result), SequentialAgentRunExecutionResult)
                assert isinstance(result, SequentialAgentRunExecutionResult)
                self.assertEqual(
                    (result.state, result.reason_code), ("failed", "worker_launch_failed")
                )
                self.assertIsNone(result.response)
                self.assertEqual(result.observation.coordination_state, "disabled")
                worker_launch.assert_called_once()
                inspection = SequentialAgentRunInspector(
                    SQLiteSequentialInspectionSnapshotReader(app_home=fixture.app_home)
                ).inspect(job_id=result.job_id)
                self.assertEqual(
                    (inspection.classification, inspection.reason_code),
                    ("failed", "worker_launch_failed"),
                )
            finally:
                gates.finish_shutdown(timeout_seconds=0.0)

    def test_public_foreground_maps_prelaunch_uncertainty_without_worker_or_retry(
        self,
    ) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
            ) as fixture,
        ):
            prepared = _prepare(fixture).prepared
            assert prepared is not None
            gates = ComputerExecutionProcessGates()
            try:
                with (
                    patch(
                        "branespace.app.services.agent_runs.sequential."
                        "initial_challenge_presenter."
                        "open_local_computer_execution_controlling_terminal",
                        return_value=_DecisionTerminal(approved=True),
                    ),
                    patch.object(
                        production,
                        "capture_sequential_agent_prelaunch_failure_currentness_custody",
                        side_effect=RuntimeError("private injected uncertainty"),
                    ),
                    patch.object(
                        production,
                        "launch_agent_run_sequential_worker",
                    ) as worker_launch,
                ):
                    result = _invoke_disabled(
                        fixture,
                        prepared=prepared,
                        computer_process_gates=gates,
                    )
                self.assertIs(type(result), SequentialAgentRunExecutionResult)
                assert isinstance(result, SequentialAgentRunExecutionResult)
                self.assertEqual(
                    (result.state, result.reason_code),
                    ("outcome_unknown", "worker_custody_unproven"),
                )
                self.assertNotIn("private injected uncertainty", repr(result))
                worker_launch.assert_not_called()
                inspection = SequentialAgentRunInspector(
                    SQLiteSequentialInspectionSnapshotReader(app_home=fixture.app_home)
                ).inspect(job_id=result.job_id)
                self.assertEqual(
                    (inspection.classification, inspection.reason_code),
                    ("outcome_unknown", "worker_custody_unproven"),
                )
            finally:
                gates.finish_shutdown(timeout_seconds=0.0)

    def test_public_foreground_cross_thread_cancellation_closes_exact_run(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    context.seal_base_blocks(tuple(request['goal']))\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': 'text', 'text': 'must-not-return'}]}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
                goal_text=_PRIVATE_GOAL,
            ) as fixture,
        ):
            prepared = _prepare(fixture).prepared
            assert prepared is not None
            gates = ComputerExecutionProcessGates()
            cancellation = create_sequential_agent_run_live_cancellation()
            callback_entered = threading.Event()
            release_callback = threading.Event()
            cancellation_results: list[SequentialAgentRunLiveCancellationRequestResult] = []
            cancellation_failures: list[BaseException] = []
            exact_seal = SequentialAgentWorkerHostSession.seal_base_blocks

            def blocked_seal(
                host: SequentialAgentWorkerHostSession,
                *,
                operation_ordinal: int,
                payload,
            ):
                callback_entered.set()
                release_callback.wait(timeout=10)
                return exact_seal(
                    host,
                    operation_ordinal=operation_ordinal,
                    payload=payload,
                )

            def cancel() -> None:
                try:
                    if not callback_entered.wait(timeout=10):
                        raise AssertionError("foreground callback barrier was not reached")
                    cancellation_results.append(cancellation.cancel())
                except BaseException as exc:
                    cancellation_failures.append(exc)
                finally:
                    release_callback.set()

            canceller = threading.Thread(target=cancel)
            canceller.start()
            try:
                with (
                    patch(
                        "branespace.app.services.agent_runs.sequential."
                        "initial_challenge_presenter."
                        "open_local_computer_execution_controlling_terminal",
                        return_value=_DecisionTerminal(approved=True),
                    ),
                    patch.object(
                        SequentialAgentWorkerHostSession,
                        "seal_base_blocks",
                        blocked_seal,
                    ),
                ):
                    result = _invoke_disabled(
                        fixture,
                        prepared=prepared,
                        computer_process_gates=gates,
                        live_cancellation=cancellation,
                    )
                canceller.join(timeout=10)
                self.assertFalse(canceller.is_alive())
                self.assertEqual(cancellation_failures, [])
                self.assertEqual(len(cancellation_results), 1)
                requested = cancellation_results[0]
                self.assertEqual(
                    (requested.state, requested.reason_code),
                    ("revoked", "operator_cancelled"),
                )
                self.assertFalse(hasattr(requested, "revocation_custody"))
                self.assertIs(type(result), SequentialAgentRunExecutionResult)
                assert isinstance(result, SequentialAgentRunExecutionResult)
                self.assertEqual(
                    (result.state, result.reason_code),
                    ("cancelled", "operator_cancelled"),
                )
                self.assertIsNone(result.response)
            finally:
                release_callback.set()
                canceller.join(timeout=10)
                gates.finish_shutdown(timeout_seconds=0.0)

    def test_invalid_allowance_revokes_raw_catalog_preparation(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
            ) as fixture,
        ):
            catalog = fixture.mounted_runtime.computer_resources
            live_before = len(catalog._preparations)  # noqa: SLF001

            result = _prepare(fixture, computer_allowance=0)

            self.assertIs(
                result.state,
                SequentialRunInitialChallengePreparationState.UNAVAILABLE,
            )
            self.assertIsNone(result.prepared)
            self.assertEqual(len(catalog._preparations), live_before)  # noqa: SLF001


def _invoke_disabled(
    fixture: SequentialRuntimeFixture,
    *,
    prepared: PreparedLocalCliSequentialRun,
    computer_process_gates: ComputerExecutionProcessGates,
    live_cancellation: object | None = None,
):
    with closing(connect_existing_database(database_path(fixture.app_home))) as connection:
        result = invoke_prepared_memory_disabled_local_cli_sequential_run(
            prepared=prepared,
            computer_process_gates=computer_process_gates,
            event_reader=SQLiteEventStore(connection),
            live_cancellation=live_cancellation,
        )
        # The foreground facade borrows this reader and must not close it.
        connection.execute("SELECT 1").fetchone()
        return result


def _prepare(
    fixture: SequentialRuntimeFixture,
    *,
    agent_provider_id: str = AGENT_PROVIDER_ID,
    computer_allowance: int = 2,
    vault: object | None = None,
):
    return prepare_memory_disabled_local_cli_sequential_run(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        runtime_scope=fixture.runtime_scope,
        vault=RecordingReadWriteVault() if vault is None else vault,
        agent_provider_id=agent_provider_id,
        model_provider_id=MODEL_INFER_PROVIDER_ID,
        model_id=RETENTION_MODEL_ID,
        resource_reference=fixture.binding.computer_binding["resource_reference"],
        computer_cwd="/tmp",
        computer_predicates=(
            {
                "schema_id": "computer.execute.predicate.run_delegated.v1",
                "schema_version": 1,
                "predicate_ordinal": 1,
                "approval_requirement": "run_delegated",
                "predicate_kind": "exact_executable",
                "executable": "/bin/printf",
            },
        ),
        computer_allowance=computer_allowance,
        delegation_lifetime_seconds=60,
        request_payload={
            "schema_version": 1,
            "goal": [{"type": "text", "text": _PRIVATE_GOAL}],
        },
    )


def _prepare_bound(
    fixture: SequentialRuntimeFixture,
    *,
    vault: object | None = None,
):
    return prepare_memory_bound_local_cli_sequential_run(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        runtime_scope=fixture.runtime_scope,
        vault=RecordingReadWriteVault() if vault is None else vault,
        agent_provider_id=AGENT_PROVIDER_ID,
        model_provider_id=MODEL_INFER_PROVIDER_ID,
        model_id=RETENTION_MODEL_ID,
        memory_recall_provider_id="ai.branespace.fixture.memory_plan_1.recall",
        memory_observe_provider_id="ai.branespace.fixture.memory_plan_1.observe",
        memory_scope_id="fixture.memory.scope.sequential.v1",
        resource_reference=fixture.binding.computer_binding["resource_reference"],
        computer_cwd="/tmp",
        computer_predicates=(
            {
                "schema_id": "computer.execute.predicate.run_delegated.v1",
                "schema_version": 1,
                "predicate_ordinal": 1,
                "approval_requirement": "run_delegated",
                "predicate_kind": "exact_executable",
                "executable": "/bin/printf",
            },
        ),
        computer_allowance=2,
        delegation_lifetime_seconds=60,
        request_payload={
            "schema_version": 1,
            "goal": [{"type": "text", "text": _PRIVATE_GOAL}],
        },
    )


def _agent_manifest_digest(fixture: SequentialRuntimeFixture) -> str:
    return next(
        activation.manifest_digest
        for activation in fixture.mounted_runtime.loading_result.activated_manifest_digests
        if activation.plugin_id == AGENT_PLUGIN_ID
    )


def _lifecycle_counts(app_home: Path) -> tuple[int, int]:
    with closing(connect_existing_database(database_path(app_home))) as connection:
        jobs = connection.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        runs = connection.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
    return jobs, runs


def _proven_worker_launch_failure(
    fixture: SequentialRuntimeFixture,
) -> AgentRunSequentialWorkerLaunchFailedError:
    try:
        with patch.object(worker_module, "_seal_launch", side_effect=ValueError):
            worker_module.launch_agent_run_sequential_worker(
                app_home=fixture.app_home,
                recipe=fixture.worker_recipe,
            )
    except AgentRunSequentialWorkerLaunchFailedError as failure:
        return failure
    raise AssertionError("foreground worker launch fixture did not fail with cleanup proof")


if __name__ == "__main__":
    unittest.main()

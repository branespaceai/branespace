from __future__ import annotations

import os
import tempfile
import unittest
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

import branespace.app.runtime.agent_worker.session as worker_module
from branespace.app.runtime.agent_worker.session import (
    AgentRunSequentialWorkerLaunchFailedError,
)
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.execution.coordinator import (
    production_preparation as production,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.terminalization import (
    SEQUENTIAL_FAILURE_CLOSURE_EVENT_TYPE,
)
from branespace.app.services.agents.runs.sequential.inspection.inspection import (
    SequentialAgentRunInspector,
)
from branespace.app.services.agents.runs.sequential.inspection.selected import (
    SelectedSequentialInspectionReader,
)
from branespace.app.services.agents.runs.sequential.memory.execution.observation import (
    SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE,
    SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE,
    SequentialMemoryObservationWrite,
)
from branespace.app.services.agents.runs.sequential.memory.execution.observation_adapter import (
    SequentialADR121MemoryObserveOwner,
    SequentialMemoryObservationLedger,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.challenge import (
    SequentialRunInitialChallengeState,
)
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
)
from branespace.app.services.memory.operation_coordination.profiles.failures import (
    _MemoryProfileCoordinationUnavailable,
)
from branespace.data_layer.sqlite.agents.delegations.store import (
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegationState,
)
from branespace.kernel.domain.extensions.runtime import JobState, RunState
from tests.integration.agents.runs.sequential.admission.test_initial_live_custody import (
    _arranged_live_bound,
    _present,
)
from tests.integration.substrate.persistence import test_runtime_storage as runtime_fixture
from tests.support.agents.sequential.selected_runtime import SelectedStandardAgentFixture
from tests.support.agents.storage_inspection.runs import (
    SQLiteSequentialInspectionSnapshotReader,
)


@dataclass(slots=True)
class _ConsumedLaunch:
    arranged: object
    claim: object
    gates: ComputerExecutionProcessGates
    events: SQLiteEventStore
    job_id: str
    run_id: str
    delegation_id: str


class SequentialAgentProductionLaunchFailureTests(unittest.TestCase):
    def test_known_launch_failure_closes_run_and_records_bound_observe_once(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _consumed_launch(Path(temporary)) as launch,
        ):
            failure = _proven_launch_failure(launch.arranged)
            with (
                _observe_without_held_phase(self),
                patch.object(
                    production,
                    "launch_agent_run_sequential_worker",
                    side_effect=failure,
                ),
            ):
                result = _launch_once(launch)

            self.assertEqual(result.state, "failed")
            assert result.terminalization is not None and result.observation is not None
            self.assertEqual(result.terminalization.state, "failed")
            self.assertEqual(result.terminalization.reason_code, "worker_launch_failed")
            self.assertEqual(result.observation.agent_terminal_state, "failed")
            self.assertEqual(result.observation.coordination_state, "recorded")
            self.assertEqual(_memory_observe_calls(launch.arranged), 1)
            self._assert_failed_lifecycle(launch, observation_counts=(1, 1))
            self._assert_duplicate_unavailable(launch)

    def test_postconsumption_prelaunch_or_launch_uncertainty_is_not_retryable(self) -> None:
        for fault in ("prelaunch", "launch"):
            with (
                self.subTest(fault=fault),
                tempfile.TemporaryDirectory() as temporary,
                _consumed_launch(Path(temporary)) as launch,
            ):
                if fault == "prelaunch":
                    patches = (
                        patch.object(
                            production,
                            "capture_sequential_agent_prelaunch_failure_currentness_custody",
                            side_effect=RuntimeError("injected prelaunch uncertainty"),
                        ),
                        patch.object(production, "launch_agent_run_sequential_worker"),
                    )
                else:
                    patches = (
                        patch.object(
                            production,
                            "launch_agent_run_sequential_worker",
                            side_effect=RuntimeError("injected launch uncertainty"),
                        ),
                        patch.object(production, "_require_exact_launched_worker"),
                    )
                with patches[0] as first, patches[1] as second:
                    result = _launch_once(launch)
                    self.assertEqual(result.state, "outcome_unknown")
                    if fault == "prelaunch":
                        second.assert_not_called()
                    else:
                        first.assert_called_once()
                        second.assert_not_called()
                    self._assert_duplicate_unavailable(launch)

                self._assert_running_lifecycle(launch)
                self.assertEqual(_memory_observe_calls(launch.arranged), 0)
                with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                    launch.arranged.memory_coordination.recall_prepared_owner._revalidate_ready()
                with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                    launch.arranged.memory_coordination.observe_prepared_owner._revalidate_ready()

    def test_observe_preclaim_unavailable_never_invokes_effect_or_replays(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _consumed_launch(Path(temporary)) as launch,
        ):
            failure = _proven_launch_failure(launch.arranged)
            with (
                patch.object(
                    production,
                    "launch_agent_run_sequential_worker",
                    side_effect=failure,
                ),
                patch.object(
                    SequentialMemoryObservationLedger,
                    "append_claim_and_readback",
                    return_value=SequentialMemoryObservationWrite(state="unavailable"),
                ),
            ):
                result = _launch_once(launch)

            self.assertEqual(result.state, "unavailable")
            assert result.observation is not None
            self.assertEqual(result.observation.coordination_state, "unavailable")
            self.assertEqual(_memory_observe_calls(launch.arranged), 0)
            self._assert_failed_lifecycle(launch, observation_counts=(0, 0))
            self._assert_duplicate_unavailable(launch)

    def test_observe_claim_readback_uncertainty_never_invokes_effect_or_replays(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _consumed_launch(Path(temporary)) as launch,
        ):
            failure = _proven_launch_failure(launch.arranged)
            with (
                patch.object(
                    production,
                    "launch_agent_run_sequential_worker",
                    side_effect=failure,
                ),
                _report_observation_write_unknown_after_confirmed("append_claim_and_readback"),
            ):
                result = _launch_once(launch)

            self.assertEqual(result.state, "outcome_unknown")
            assert result.observation is not None
            self.assertEqual(result.observation.coordination_state, "outcome_unknown")
            self.assertEqual(_memory_observe_calls(launch.arranged), 0)
            self._assert_failed_lifecycle(launch, observation_counts=(1, 0))
            self._assert_duplicate_unavailable(launch)

    def test_observe_terminal_readback_uncertainty_never_replays_effect(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _consumed_launch(Path(temporary)) as launch,
        ):
            failure = _proven_launch_failure(launch.arranged)
            with (
                patch.object(
                    production,
                    "launch_agent_run_sequential_worker",
                    side_effect=failure,
                ),
                _report_observation_write_unknown_after_confirmed("append_terminal_and_readback"),
            ):
                result = _launch_once(launch)

            self.assertEqual(result.state, "outcome_unknown")
            assert result.observation is not None
            self.assertEqual(result.observation.coordination_state, "outcome_unknown")
            self.assertEqual(_memory_observe_calls(launch.arranged), 1)
            self._assert_failed_lifecycle(launch, observation_counts=(1, 1))
            self._assert_duplicate_unavailable(launch)
            self.assertEqual(_memory_observe_calls(launch.arranged), 1)

    def _assert_failed_lifecycle(
        self,
        launch: _ConsumedLaunch,
        *,
        observation_counts: tuple[int, int],
    ) -> None:
        with closing(
            connect_existing_database(database_path(launch.arranged.base.app_home))
        ) as connection:
            runtime = SQLiteRuntimeStore(connection)
            delegation = SQLiteSequentialRunDelegationStore(connection).get(launch.delegation_id)
            facts = SQLiteEventStore(connection)
            self.assertIs(runtime.get_job(launch.job_id).state, JobState.FAILED)
            self.assertIs(runtime.get_run(launch.run_id).state, RunState.FAILED)
            self.assertEqual(runtime.list_moves_for_run(launch.run_id), ())
            assert delegation is not None
            self.assertIs(delegation.state, SequentialRunDelegationState.CLOSED)
            self.assertEqual(
                len(
                    facts.list_events_by_type(event_types=(SEQUENTIAL_FAILURE_CLOSURE_EVENT_TYPE,))
                ),
                1,
            )
            self.assertEqual(
                tuple(
                    len(facts.list_events_by_type(event_types=(event_type,)))
                    for event_type in (
                        SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE,
                        SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE,
                    )
                ),
                observation_counts,
            )
        inspection = SequentialAgentRunInspector(
            SQLiteSequentialInspectionSnapshotReader(app_home=launch.arranged.base.app_home)
        ).inspect(job_id=launch.job_id)
        self.assertEqual(inspection.classification, "failed")
        self.assertEqual(inspection.reason_code, "worker_launch_failed")

    def _assert_running_lifecycle(self, launch: _ConsumedLaunch) -> None:
        with closing(
            connect_existing_database(database_path(launch.arranged.base.app_home))
        ) as connection:
            runtime = SQLiteRuntimeStore(connection)
            delegation = SQLiteSequentialRunDelegationStore(connection).get(launch.delegation_id)
            facts = SQLiteEventStore(connection)
            self.assertIs(runtime.get_job(launch.job_id).state, JobState.RUNNING)
            self.assertIs(runtime.get_run(launch.run_id).state, RunState.RUNNING)
            self.assertEqual(runtime.list_moves_for_run(launch.run_id), ())
            assert delegation is not None
            self.assertIs(delegation.state, SequentialRunDelegationState.ACTIVE)
            self.assertEqual(
                facts.list_events_by_type(
                    event_types=(
                        SEQUENTIAL_FAILURE_CLOSURE_EVENT_TYPE,
                        SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE,
                        SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE,
                    )
                ),
                (),
            )
        inspection = SequentialAgentRunInspector(
            SQLiteSequentialInspectionSnapshotReader(app_home=launch.arranged.base.app_home)
        ).inspect(job_id=launch.job_id)
        self.assertEqual(inspection.classification, "outcome_unknown")
        self.assertEqual(inspection.reason_code, "worker_custody_unproven")

    def _assert_duplicate_unavailable(self, launch: _ConsumedLaunch) -> None:
        duplicate = _launch_once(launch)
        self.assertEqual(duplicate.state, "unavailable")


@contextmanager
def _consumed_launch(root: Path):
    with _arranged_live_bound(root) as arranged:
        initialized = _present(arranged)
        if (
            initialized.state is not SequentialRunInitialChallengeState.INITIALIZED
            or initialized.live_custody is None
            or initialized.challenge is None
        ):
            raise AssertionError("production launch fixture did not consume its challenge")
        claim = production._claim_consumed_sequential_run_for_worker_launch(
            initialized.live_custody
        )
        gates = ComputerExecutionProcessGates()
        try:
            with closing(
                connect_existing_database(database_path(arranged.base.app_home))
            ) as connection:
                yield _ConsumedLaunch(
                    arranged=arranged,
                    claim=claim,
                    gates=gates,
                    events=SQLiteEventStore(connection),
                    job_id=initialized.challenge.payload["job_id"],
                    run_id=initialized.challenge.payload["run_id"],
                    delegation_id=initialized.challenge.payload["delegation_id"],
                )
        finally:
            gates.finish_shutdown(timeout_seconds=0.0)


def _launch_once(launch: _ConsumedLaunch):
    return production._launch_and_prepare_sequential_agent_run_execution(
        launch_claim=launch.claim,
        computer_process_gates=launch.gates,
        event_reader=launch.events,
    )


def _proven_launch_failure(arranged: object) -> AgentRunSequentialWorkerLaunchFailedError:
    try:
        with patch.object(worker_module, "_seal_launch", side_effect=ValueError):
            worker_module.launch_agent_run_sequential_worker(
                app_home=arranged.base.app_home,
                recipe=arranged.base.worker_recipe,
            )
    except AgentRunSequentialWorkerLaunchFailedError as failure:
        return failure
    raise AssertionError("fixture worker launch did not produce known cleanup evidence")


@contextmanager
def _observe_without_held_phase(case):
    invoke = SequentialADR121MemoryObserveOwner.invoke_once
    owners = []

    def require_released(owner, **arguments):
        storage = arguments["revalidate"]._ledger._storage
        case.assertIs(type(storage), RunStorage)
        case.assertIsNone(storage._phase)
        physical = getattr(storage.provider, "connection_owner", None)
        if physical is not None:
            case.assertEqual(physical.state().active, 0)
        owners.append(storage)
        return invoke(owner, **arguments)

    with patch.object(SequentialADR121MemoryObserveOwner, "invoke_once", require_released):
        yield
    case.assertEqual(len(owners), 1)
    case.assertTrue(owners[0]._closed)


@contextmanager
def _report_observation_write_unknown_after_confirmed(method_name: str):
    actual_write = getattr(SequentialMemoryObservationLedger, method_name)

    def report_unknown(ledger: SequentialMemoryObservationLedger, **values: object):
        result = actual_write(ledger, **values)
        if result.state != "confirmed":
            raise AssertionError("observation fixture write was not confirmed")
        return SequentialMemoryObservationWrite(state="outcome_unknown")

    with patch.object(
        SequentialMemoryObservationLedger,
        method_name,
        autospec=True,
        side_effect=report_unknown,
    ):
        yield


def _memory_observe_calls(arranged: object) -> int:
    return sum(
        sum(line == "observe provider call sentinel" for line in path.read_text().splitlines())
        if path.exists()
        else 0
        for path in arranged.base.memory_call_logs
    )


class SelectedLaunchFailureContract(SelectedStandardAgentFixture):
    def execute_known_launch_failure(self):
        def fail_before_spawn(**arguments):
            with patch.object(
                worker_module, "_seal_launch", side_effect=ValueError("synthetic launch failure")
            ):
                return worker_module.launch_agent_run_sequential_worker(**arguments)

        with patch.object(
            production, "launch_agent_run_sequential_worker", side_effect=fail_before_spawn
        ) as launch:
            result, model, _ = self.execute_standard()
        self.assertEqual(launch.call_count, 1)
        return result, model

    def test_launch_seal_failure_closes_run_observes_memory_and_records_failed_turn(self):
        with _observe_without_held_phase(self):
            result, model = self.execute_known_launch_failure()
        self.assertEqual(result.state, "failed", result)
        self.assertEqual(result.reason_code, "worker_launch_failed")
        self.assertFalse(result.outcome_unknown)
        self.assertEqual(model.server.retention_calls, 1)
        inspection = SequentialAgentRunInspector(
            SelectedSequentialInspectionReader(storage_provider=self.reopen())
        ).inspect(job_id=result.job_id)
        self.assertEqual(inspection.classification, "failed", inspection.to_payload())
        self.assertEqual(inspection.record["observation_lane_state"], "succeeded")
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(storage.runtime.list_moves_for_run(result.run_id), ())
            self.assertEqual(storage.runtime.get_run(result.run_id).state, RunState.FAILED)
            closures = storage.events.list_events_for_run_by_type(
                run_id=result.run_id, event_type=SEQUENTIAL_FAILURE_CLOSURE_EVENT_TYPE, limit=2
            )
            self.assertEqual(len(closures), 1)
        self.record_failed_turn(result)

    def test_spawn_uncertainty_keeps_run_unsettled_and_does_not_observe(self):
        def fail_spawn(**arguments):
            with patch.object(
                worker_module.subprocess, "Popen", side_effect=OSError("synthetic spawn failure")
            ):
                return worker_module.launch_agent_run_sequential_worker(**arguments)

        with patch.object(
            production, "launch_agent_run_sequential_worker", side_effect=fail_spawn
        ) as launch:
            result, model, _ = self.execute_standard()
        self.assertEqual(launch.call_count, 1)
        self.assertEqual(result.state, "outcome_unknown", result)
        self.assertTrue(result.outcome_unknown)
        self.assertEqual(model.server.retention_calls, 0)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(storage.runtime.get_run(result.run_id).state, RunState.RUNNING)
            self.assertEqual(storage.runtime.list_moves_for_run(result.run_id), ())
            for event_type in (
                SEQUENTIAL_FAILURE_CLOSURE_EVENT_TYPE,
                SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE,
                SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE,
            ):
                self.assertEqual(
                    storage.events.list_events_for_run_by_type(
                        run_id=result.run_id, event_type=event_type, limit=2
                    ),
                    (),
                )
        self.record_failed_turn(result)

    def test_observation_claim_acknowledgement_loss_preserves_unknown_without_invocation(self):
        with _report_observation_write_unknown_after_confirmed("append_claim_and_readback"):
            result, model = self.execute_known_launch_failure()
        self.assertEqual(result.state, "outcome_unknown", result)
        self.assertTrue(result.outcome_unknown)
        self.assertEqual(model.server.retention_calls, 0)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(storage.runtime.get_run(result.run_id).state, RunState.FAILED)
            self.assertEqual(storage.runtime.list_moves_for_run(result.run_id), ())
            for event_type, count in (
                (SEQUENTIAL_FAILURE_CLOSURE_EVENT_TYPE, 1),
                (SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE, 1),
                (SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE, 0),
            ):
                facts = storage.events.list_events_for_run_by_type(
                    run_id=result.run_id, event_type=event_type, limit=2
                )
                self.assertEqual(len(facts), count, event_type)
        self.record_failed_turn(result)


class SQLiteSelectedLaunchFailureTests(SelectedLaunchFailureContract, unittest.TestCase):
    setUp = runtime_fixture.SQLiteRuntimeStorageTests.setUp
    reopen = runtime_fixture.SQLiteRuntimeStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSelectedLaunchFailureTests(SelectedLaunchFailureContract, unittest.TestCase):
    setUp = runtime_fixture.PostgreSQLRuntimeStorageTests.setUp
    reopen = runtime_fixture.PostgreSQLRuntimeStorageTests.reopen


if __name__ == "__main__":
    unittest.main()

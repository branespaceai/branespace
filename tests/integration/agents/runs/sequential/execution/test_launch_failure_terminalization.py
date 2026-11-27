from __future__ import annotations

import unittest
from contextlib import closing
from unittest.mock import patch

import branespace.app.runtime.agent_worker.session as worker_module
from branespace.app.runtime.agent_worker.recipe import (
    AgentRunSequentialWorkerLaunchRecipe,
)
from branespace.app.runtime.agent_worker.session import (
    AgentRunSequentialWorkerLaunchFailedError,
    launch_agent_run_sequential_worker,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.launch_failure import (
    terminalize_sequential_agent_worker_launch_failure,
)
from branespace.app.services.agents.runs.sequential.execution.currentness import (
    prelaunch as currentness_prelaunch,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.contracts import (
    SEQUENTIAL_EXECUTION_CURRENT,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.prelaunch import (
    capture_sequential_agent_prelaunch_failure_currentness_custody,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.terminalization import (
    SEQUENTIAL_FAILURE_CLOSURE_EVENT_TYPE,
)
from branespace.app.services.agents.runs.sequential.inspection.inspection import (
    SequentialAgentRunInspector,
)
from branespace.data_layer.common.agent_custody.terminal import command as terminal_command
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
    SequentialRunDelegationTerminalReason,
)
from branespace.kernel.domain.extensions.runtime import JobState, RunState
from tests.integration.agents.runs.sequential.execution.test_currentness import (
    _currentness_harness,
)
from tests.support.agents.storage_inspection.runs import (
    SQLiteSequentialInspectionSnapshotReader,
)


class SequentialAgentLaunchFailureTerminalizationTests(unittest.TestCase):
    def test_exact_prelaunch_failure_closes_zero_move_run_with_strict_readback(self) -> None:
        with _currentness_harness() as harness, _ready_runtime_currentness():
            custody = _prelaunch_custody(harness)
            cleanup = _proven_launch_cleanup(harness)

            result = terminalize_sequential_agent_worker_launch_failure(
                app_home=harness.app_home,
                claim=harness.claim,
                recipe=harness.worker_recipe,
                cleanup_evidence=cleanup,
                currentness=custody,
                recorded_at="2026-08-01T12:00:03Z",
            )

            with closing(connect_existing_database(database_path(harness.app_home))) as connection:
                runtime = SQLiteRuntimeStore(connection)
                delegation = SQLiteSequentialRunDelegationStore(connection).get(
                    harness.claim.delegation.delegation_id
                )
                closures = SQLiteEventStore(connection).list_events_by_type(
                    event_types=(SEQUENTIAL_FAILURE_CLOSURE_EVENT_TYPE,)
                )
                self.assertEqual(result.state, "failed")
                self.assertEqual(result.reason_code, "worker_launch_failed")
                self.assertIs(runtime.get_job(harness.claim.job.id).state, JobState.FAILED)
                self.assertIs(runtime.get_run(harness.claim.run.id).state, RunState.FAILED)
                self.assertEqual(runtime.list_moves_for_run(harness.claim.run.id), ())
                self.assertIs(delegation.state, SequentialRunDelegationState.CLOSED)
                self.assertIs(
                    delegation.terminal_reason,
                    SequentialRunDelegationTerminalReason.RUN_FAILED,
                )
                self.assertEqual(len(closures), 1)
            inspection = SequentialAgentRunInspector(
                SQLiteSequentialInspectionSnapshotReader(app_home=harness.app_home)
            ).inspect(job_id=harness.claim.job.id)
            self.assertEqual(inspection.classification, "failed")
            self.assertEqual(inspection.reason_code, "worker_launch_failed")

    def test_recipe_substitution_is_rejected_without_a_terminal_write(self) -> None:
        with _currentness_harness() as harness, _ready_runtime_currentness():
            custody = _prelaunch_custody(harness)
            cleanup = _proven_launch_cleanup(harness)
            recipe = harness.worker_recipe
            substituted = AgentRunSequentialWorkerLaunchRecipe(
                provider_id=recipe.provider_id,
                provider_plugin_id=recipe.provider_plugin_id,
                activated_manifest_digest=recipe.activated_manifest_digest,
                runtime_artifact_revision=recipe.runtime_artifact_revision,
                runtime_artifact_paths=recipe.runtime_artifact_paths,
                staged_module_name=recipe.staged_module_name,
                handler_name="substituted_handler",
            )

            result = terminalize_sequential_agent_worker_launch_failure(
                app_home=harness.app_home,
                claim=harness.claim,
                recipe=substituted,
                cleanup_evidence=cleanup,
                currentness=custody,
                recorded_at="2026-08-01T12:00:03Z",
            )

            self.assertEqual(result.state, "unavailable")
            self.assertEqual(result.reason_code, "worker_launch_proof_invalid")
            with closing(connect_existing_database(database_path(harness.app_home))) as connection:
                runtime = SQLiteRuntimeStore(connection)
                self.assertIs(runtime.get_job(harness.claim.job.id).state, JobState.RUNNING)
                self.assertEqual(
                    SQLiteEventStore(connection).list_events_by_type(
                        event_types=(SEQUENTIAL_FAILURE_CLOSURE_EVENT_TYPE,)
                    ),
                    (),
                )

    def test_terminal_receipt_validation_loss_rolls_back_uncommitted_closure(self) -> None:
        with _currentness_harness() as harness, _ready_runtime_currentness():
            custody = _prelaunch_custody(harness)
            cleanup = _proven_launch_cleanup(harness)
            validate_result = terminal_command._require_result
            receipt_checks = []

            def lose_provisional_receipt(command, result):
                validate_result(command, result)
                receipt_checks.append(result.event.id)
                raise ValueError("fixture receipt validation lost")

            with patch.object(
                terminal_command, "_require_result", side_effect=lose_provisional_receipt
            ):
                result = terminalize_sequential_agent_worker_launch_failure(
                    app_home=harness.app_home,
                    claim=harness.claim,
                    recipe=harness.worker_recipe,
                    cleanup_evidence=cleanup,
                    currentness=custody,
                    recorded_at="2026-08-01T12:00:03Z",
                )

            self.assertEqual(len(receipt_checks), 1)
            self.assertEqual(result.state, "unavailable")
            with closing(connect_existing_database(database_path(harness.app_home))) as connection:
                runtime = SQLiteRuntimeStore(connection)
                self.assertIs(runtime.get_job(harness.claim.job.id).state, JobState.RUNNING)
                self.assertIs(runtime.get_run(harness.claim.run.id).state, RunState.RUNNING)
                self.assertEqual(
                    SQLiteSequentialRunDelegationStore(connection).get(
                        harness.claim.delegation.delegation_id
                    ),
                    harness.claim.delegation,
                )
                self.assertEqual(
                    SQLiteEventStore(connection).list_events_by_type(
                        event_types=(SEQUENTIAL_FAILURE_CLOSURE_EVENT_TYPE,),
                        invocation_id=harness.claim.delegation.scope.invocation_id,
                        limit=2,
                    ),
                    (),
                )
                self.assertEqual(
                    len(
                        SQLiteEventStore(connection).list_events_by_type(
                            event_types=(SEQUENTIAL_FAILURE_CLOSURE_EVENT_TYPE,)
                        )
                    ),
                    0,
                )


def _prelaunch_custody(harness):
    return capture_sequential_agent_prelaunch_failure_currentness_custody(
        app_home=harness.app_home,
        plugin_source_roots=(harness.source_root,),
        mounted_runtime=harness.mounted_runtime,
        runtime_scope=harness.runtime_scope,
        mounted_host_generation_id=harness.custody.host_generation_id,
        session=harness.claim,
        worker_recipe=harness.worker_recipe,
        model_child=harness.model_child,
        memory_currentness=None,
        fixture_computer_currentness=harness.computer_proof,
    )


def _proven_launch_cleanup(harness):
    with (
        patch.object(worker_module, "_seal_launch", side_effect=ValueError),
        unittest.TestCase().assertRaises(AgentRunSequentialWorkerLaunchFailedError) as raised,
    ):
        launch_agent_run_sequential_worker(
            app_home=harness.app_home,
            recipe=harness.worker_recipe,
        )
    return raised.exception.cleanup_evidence


def _ready_runtime_currentness():
    return _PatchPair(
        patch.object(
            currentness_prelaunch,
            "_inspect_sequential_agent_runtime_currentness",
            return_value=SEQUENTIAL_EXECUTION_CURRENT,
        ),
        patch.object(
            currentness_prelaunch,
            "_inspect_sequential_model_runtime_currentness",
            return_value=SEQUENTIAL_EXECUTION_CURRENT,
        ),
    )


class _PatchPair:
    def __init__(self, first, second) -> None:
        self._first = first
        self._second = second

    def __enter__(self):
        self._first.__enter__()
        try:
            self._second.__enter__()
        except BaseException:
            self._first.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, exc_type, exc, traceback):
        second = self._second.__exit__(exc_type, exc, traceback)
        first = self._first.__exit__(exc_type, exc, traceback)
        return second or first

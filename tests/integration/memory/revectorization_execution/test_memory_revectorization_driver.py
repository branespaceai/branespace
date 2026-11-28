from __future__ import annotations

import asyncio
import inspect
import tempfile
import unittest
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.extensions.runtime import (
    load_and_mount_plugin_runtime,
)
from branespace.app.services.memory.revectorizations.execution.acquisition import (
    _MemoryRevectorizationJobAcquisitionLane,
)
from branespace.app.services.memory.revectorizations.execution.driver import (
    _is_monotonic_lane_successor,
    _MemoryRevectorizationCoreDecision,
    _MemoryRevectorizationCoreDecisionState,
    _MemoryRevectorizationDriver,
    _MemoryRevectorizationJobDriveResult,
    _MemoryRevectorizationJobDriveState,
    _MemoryRevectorizationStartupDiscoveryResult,
    _MemoryRevectorizationStartupDiscoveryState,
    _MemoryRevectorizationStartupRecoveryState,
)
from branespace.app.services.memory.revectorizations.execution.runner import (
    _MemoryRevectorizationRunnerResult,
    _MemoryRevectorizationRunnerResultState,
)
from branespace.app.services.memory.revectorizations.execution.runner import (
    _result as _runner_result,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugin_settings.store import SQLitePluginSettingsStore
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.memory.revectorizations import (
    SQLiteMemoryRevectorizeJobAuthorizationStore,
)
from branespace.kernel.domain.extensions.runtime import (
    Job,
    JobState,
)
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorization,
    MemoryRevectorizeJobAuthorizationState,
)
from branespace.kernel.domain.memory.revectorization_primitives import (
    MEMORY_REVECTORIZE_JOB_TYPE,
)
from tests.support.memory.revectorization.authorization import (
    NOW,
    _AuthorizationParts,
    _digest,
    _parts,
)


class _RecordingRunner:
    def __init__(
        self,
        behavior: Callable[..., _MemoryRevectorizationRunnerResult],
    ) -> None:
        self._behavior = behavior
        self.calls: list[tuple[str, _MemoryRevectorizationJobAcquisitionLane]] = []

    def __call__(self, **kwargs: Any) -> _MemoryRevectorizationRunnerResult:
        self.calls.append((kwargs["job_id"], kwargs["lane"]))
        return self._behavior(**kwargs)


class MemoryRevectorizationDriverTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        root = Path(temporary_directory.name)
        self.home = root / ".branespace"
        self.source_root = root / "plugins"
        self.source_root.mkdir()
        ensure_home(self.home)
        initialize_selected_core(self.home)
        storage = self.enterContext(select_core_storage(self.home))
        self.mounted_runtime = load_and_mount_plugin_runtime(
            storage_provider=storage.conversation_storage(),
            home=self.home,
            plugin_source_roots=(self.source_root,),
        )
        self.addCleanup(lambda: asyncio.run(self.mounted_runtime.stop()))

    def test_startup_recovery_uses_one_bounded_snapshot(self) -> None:
        jobs = tuple(self._create_live_job(index=index)[0] for index in range(65))

        def acquire_then_unavailable(**kwargs: Any) -> _MemoryRevectorizationRunnerResult:
            with closing(connect_existing_database(database_path(self.home))) as connection:
                store = SQLiteMemoryRevectorizeJobAuthorizationStore(connection)
                record = store.get(kwargs["job_id"])
                assert record is not None
                store.acquire(
                    job_id=record.job_id,
                    authorization_digest=record.authorization_digest,
                    expected_state=record.state,
                    now=NOW,
                )
            return _runner_result(_MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE)

        runner = _RecordingRunner(acquire_then_unavailable)
        driver = self._driver(runner)

        result = driver.recover_startup()

        self.assertIs(result.state, _MemoryRevectorizationStartupRecoveryState.COMPLETED)
        self.assertEqual(result.candidate_count, 64)
        self.assertEqual(result.live_unavailable_count, 64)
        self.assertEqual(len(runner.calls), 64)
        expected_ids = tuple(sorted((job.id for job in jobs), key=self._job_ordering_key)[:64])
        self.assertEqual(tuple(job_id for job_id, _lane in runner.calls), expected_ids)

        omitted_id = next(job.id for job in jobs if job.id not in expected_ids)
        runner.calls.clear()
        rotated = driver.recover_startup(limit=1)
        self.assertEqual(rotated.candidate_count, 1)
        self.assertEqual(runner.calls[0][0], omitted_id)

        rejected = driver.recover_startup(limit=65)
        self.assertIs(
            rejected.state,
            _MemoryRevectorizationStartupRecoveryState.UNAVAILABLE,
        )
        self.assertEqual(len(runner.calls), 1)

    def test_startup_discovery_returns_one_bounded_hidden_snapshot_without_driving(self) -> None:
        jobs = tuple(self._create_live_job(index=index)[0] for index in range(3))
        runner = _RecordingRunner(
            lambda **_kwargs: _runner_result(
                _MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE
            )
        )
        driver = self._driver(runner)

        discovery = driver.discover_startup_job_ids(limit=2)

        expected_ids = tuple(sorted((job.id for job in jobs), key=self._job_ordering_key)[:2])
        self.assertIs(
            discovery.state,
            _MemoryRevectorizationStartupDiscoveryState.COMPLETED,
        )
        self.assertEqual(discovery.job_ids, expected_ids)
        self.assertEqual(runner.calls, [])
        self.assertNotIn(expected_ids[0], repr(discovery))
        with closing(connect_existing_database(database_path(self.home))) as connection:
            store = SQLiteMemoryRevectorizeJobAuthorizationStore(connection)
            for job_id in expected_ids:
                record = store.get(job_id)
                assert record is not None
                self.assertEqual(record.acquisition_generation, 0)
                self.assertIsNone(record.last_acquired_at)

        rejected = driver.discover_startup_job_ids(limit=65)
        self.assertIs(
            rejected.state,
            _MemoryRevectorizationStartupDiscoveryState.UNAVAILABLE,
        )
        self.assertEqual(rejected.job_ids, ())
        self.assertEqual(runner.calls, [])

    def test_startup_recovery_derives_only_the_three_typed_live_lanes(self) -> None:
        active, _, _ = self._create_live_job(index=1)
        cancelled, cancelled_authorization, _ = self._create_live_job(index=2)
        cutover, cutover_authorization, cutover_parts = self._create_live_job(index=3)
        self._request_cancel(cancelled, cancelled_authorization)
        self._reserve_cutover(cutover, cutover_authorization, cutover_parts)
        runner = _RecordingRunner(
            lambda **_kwargs: _runner_result(
                _MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE
            )
        )

        result = self._driver(runner).recover_startup()

        self.assertEqual(result.candidate_count, 3)
        self.assertEqual(
            dict(runner.calls),
            {
                active.id: _MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH,
                cancelled.id: (
                    _MemoryRevectorizationJobAcquisitionLane.CANCEL_REQUESTED_RECONCILIATION
                ),
                cutover.id: (
                    _MemoryRevectorizationJobAcquisitionLane.CUTOVER_RESERVED_RECONCILIATION
                ),
            },
        )

    def test_build_to_cutover_transition_is_followed_immediately_once(self) -> None:
        job, authorization, parts = self._create_live_job(index=1)

        def behavior(**kwargs: Any) -> _MemoryRevectorizationRunnerResult:
            if kwargs["lane"] is _MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH:
                self._reserve_cutover(job, authorization, parts)
                return _runner_result(
                    _MemoryRevectorizationRunnerResultState.REACQUIRE_REQUIRED,
                    next_lane=(
                        _MemoryRevectorizationJobAcquisitionLane.CUTOVER_RESERVED_RECONCILIATION
                    ),
                )
            return _runner_result(_MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE)

        runner = _RecordingRunner(behavior)
        result = self._driver(runner).wake_job(job_id=job.id)

        self.assertIs(result.state, _MemoryRevectorizationJobDriveState.LIVE_UNAVAILABLE)
        self.assertEqual(result.runner_attempt_count, 2)
        self.assertEqual(
            tuple(lane for _job_id, lane in runner.calls),
            (
                _MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH,
                _MemoryRevectorizationJobAcquisitionLane.CUTOVER_RESERVED_RECONCILIATION,
            ),
        )

    def test_active_to_cancel_transition_is_followed_immediately_once(self) -> None:
        job, authorization, _ = self._create_live_job(index=1)

        def behavior(**kwargs: Any) -> _MemoryRevectorizationRunnerResult:
            if kwargs["lane"] is _MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH:
                self._request_cancel(job, authorization)
                return _runner_result(
                    _MemoryRevectorizationRunnerResultState.REACQUIRE_REQUIRED,
                    next_lane=(
                        _MemoryRevectorizationJobAcquisitionLane.CANCEL_REQUESTED_RECONCILIATION
                    ),
                )
            return _runner_result(_MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE)

        runner = _RecordingRunner(behavior)
        result = self._driver(runner).wake_job(job_id=job.id)

        self.assertIs(result.state, _MemoryRevectorizationJobDriveState.LIVE_UNAVAILABLE)
        self.assertEqual(
            tuple(lane for _job_id, lane in runner.calls),
            (
                _MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH,
                _MemoryRevectorizationJobAcquisitionLane.CANCEL_REQUESTED_RECONCILIATION,
            ),
        )

    def test_unknown_outcome_in_active_batch_stops_without_retrying(self) -> None:
        job, _, _ = self._create_live_job(index=1)
        runner = _RecordingRunner(
            lambda **_kwargs: _runner_result(
                _MemoryRevectorizationRunnerResultState.OUTCOME_UNKNOWN
            )
        )

        result = self._driver(runner).wake_job(job_id=job.id)

        self.assertIs(result.state, _MemoryRevectorizationJobDriveState.OUTCOME_UNKNOWN)
        self.assertEqual(result.runner_attempt_count, 1)
        self.assertEqual(
            runner.calls,
            [(job.id, _MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)],
        )

    def test_unknown_outcome_uses_fresh_monotonic_cancel_decision(self) -> None:
        job, authorization, _ = self._create_live_job(index=1)

        def behavior(**kwargs: Any) -> _MemoryRevectorizationRunnerResult:
            if len(runner.calls) == 1:
                self._request_cancel(job, authorization)
                return _runner_result(_MemoryRevectorizationRunnerResultState.OUTCOME_UNKNOWN)
            return _runner_result(_MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE)

        runner = _RecordingRunner(behavior)
        result = self._driver(runner).wake_job(job_id=job.id)

        self.assertIs(result.state, _MemoryRevectorizationJobDriveState.LIVE_UNAVAILABLE)
        self.assertEqual(
            tuple(lane for _job_id, lane in runner.calls),
            (
                _MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH,
                _MemoryRevectorizationJobAcquisitionLane.CANCEL_REQUESTED_RECONCILIATION,
            ),
        )

    def test_terminal_result_is_confirmed_from_core_and_stops(self) -> None:
        job, authorization, parts = self._create_live_job(index=1)
        self._reserve_cutover(job, authorization, parts)

        def behavior(**_kwargs: Any) -> _MemoryRevectorizationRunnerResult:
            self._complete_from_reserved_cutover(job, authorization)
            return _runner_result(
                _MemoryRevectorizationRunnerResultState.TERMINAL_COMMITTED,
                terminal_job_state=JobState.COMPLETED,
            )

        runner = _RecordingRunner(behavior)
        result = self._driver(runner).wake_job(job_id=job.id)

        self.assertIs(result.state, _MemoryRevectorizationJobDriveState.TERMINAL)
        self.assertIs(result.terminal_job_state, JobState.COMPLETED)
        self.assertEqual(result.runner_attempt_count, 1)
        self.assertEqual(len(runner.calls), 1)

        second = self._driver(runner).wake_job(job_id=job.id)
        self.assertIs(second.state, _MemoryRevectorizationJobDriveState.TERMINAL)
        self.assertEqual(second.runner_attempt_count, 0)
        self.assertEqual(len(runner.calls), 1)

    def test_live_unavailable_rereads_a_concurrently_committed_terminal(self) -> None:
        job, authorization, parts = self._create_live_job(index=1)

        def behavior(**_kwargs: Any) -> _MemoryRevectorizationRunnerResult:
            self._complete_through_unreported_cutover(job, authorization, parts)
            return _runner_result(_MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE)

        runner = _RecordingRunner(behavior)
        result = self._driver(runner).wake_job(job_id=job.id)

        self.assertIs(result.state, _MemoryRevectorizationJobDriveState.TERMINAL)
        self.assertIs(result.terminal_job_state, JobState.COMPLETED)
        self.assertEqual(result.runner_attempt_count, 1)

    def test_cancel_terminal_result_requires_the_cancel_reconciliation_lane(self) -> None:
        job, authorization, _ = self._create_live_job(index=1)
        self._request_cancel(job, authorization)

        def behavior(**_kwargs: Any) -> _MemoryRevectorizationRunnerResult:
            self._cancel_from_requested(job, authorization)
            return _runner_result(
                _MemoryRevectorizationRunnerResultState.TERMINAL_COMMITTED,
                terminal_job_state=JobState.CANCELLED,
            )

        runner = _RecordingRunner(behavior)
        result = self._driver(runner).wake_job(job_id=job.id)

        self.assertIs(result.state, _MemoryRevectorizationJobDriveState.TERMINAL)
        self.assertIs(result.terminal_job_state, JobState.CANCELLED)
        self.assertEqual(
            runner.calls,
            [
                (
                    job.id,
                    _MemoryRevectorizationJobAcquisitionLane.CANCEL_REQUESTED_RECONCILIATION,
                )
            ],
        )

    def test_direct_active_invalidation_cannot_fabricate_runner_completion(self) -> None:
        job, authorization, _ = self._create_live_job(index=1)
        with closing(connect_existing_database(database_path(self.home))) as connection:
            SQLiteMemoryRevectorizeJobAuthorizationStore(connection).transition(
                job_id=job.id,
                authorization_digest=authorization.digest,
                expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
                expected_acquisition_generation=0,
                state=MemoryRevectorizeJobAuthorizationState.INVALIDATED,
                now=NOW,
            )
            runtime = SQLiteRuntimeStore(connection)
            runtime.update_job_state(job_id=job.id, state=JobState.RUNNING)
            runtime.update_job_state(job_id=job.id, state=JobState.COMPLETED)
        runner = _RecordingRunner(
            lambda **_kwargs: _runner_result(
                _MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE
            )
        )

        result = self._driver(runner).wake_job(job_id=job.id)

        self.assertIs(result.state, _MemoryRevectorizationJobDriveState.UNAVAILABLE)
        self.assertEqual(result.runner_attempt_count, 0)
        self.assertEqual(runner.calls, [])

    def test_terminal_result_from_active_lane_is_not_accepted(self) -> None:
        job, authorization, parts = self._create_live_job(index=1)

        def behavior(**_kwargs: Any) -> _MemoryRevectorizationRunnerResult:
            self._complete_through_unreported_cutover(job, authorization, parts)
            return _runner_result(
                _MemoryRevectorizationRunnerResultState.TERMINAL_COMMITTED,
                terminal_job_state=JobState.COMPLETED,
            )

        runner = _RecordingRunner(behavior)
        result = self._driver(runner).wake_job(job_id=job.id)

        self.assertIs(result.state, _MemoryRevectorizationJobDriveState.OUTCOME_UNKNOWN)
        self.assertEqual(result.runner_attempt_count, 1)
        self.assertEqual(
            runner.calls,
            [(job.id, _MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)],
        )

    def test_missing_stale_and_corrupt_wakeups_fail_closed(self) -> None:
        job, _, _ = self._create_live_job(index=1)
        runner = _RecordingRunner(
            lambda **_kwargs: _runner_result(
                _MemoryRevectorizationRunnerResultState.REACQUIRE_REQUIRED,
                next_lane=(
                    _MemoryRevectorizationJobAcquisitionLane.CUTOVER_RESERVED_RECONCILIATION
                ),
            )
        )
        driver = self._driver(runner)

        missing = driver.wake_job(job_id="123e4567-e89b-42d3-a456-426614174000")
        invalid = driver.wake_job(job_id="not-a-job-id")
        stale = driver.wake_job(job_id=job.id)

        self.assertIs(missing.state, _MemoryRevectorizationJobDriveState.UNAVAILABLE)
        self.assertIs(invalid.state, _MemoryRevectorizationJobDriveState.UNAVAILABLE)
        self.assertIs(stale.state, _MemoryRevectorizationJobDriveState.LIVE_UNAVAILABLE)
        self.assertEqual(len(runner.calls), 1)

        with closing(connect_existing_database(database_path(self.home))) as connection:
            connection.execute(
                "DROP TRIGGER memory_revectorization_job_authorizations_identity_immutable"
            )
            connection.execute(
                """
                UPDATE memory_revectorization_job_authorizations
                SET authorization_digest = ?
                WHERE job_id = ?
                """,
                (_digest("f"), job.id),
            )
        corrupt = driver.wake_job(job_id=job.id)
        self.assertIs(corrupt.state, _MemoryRevectorizationJobDriveState.UNAVAILABLE)
        self.assertEqual(len(runner.calls), 1)

    def test_corrupt_startup_page_invokes_no_runner(self) -> None:
        job, _, _ = self._create_live_job(index=1)
        with closing(connect_existing_database(database_path(self.home))) as connection:
            connection.execute(
                "DROP TRIGGER memory_revectorization_job_authorizations_identity_immutable"
            )
            connection.execute(
                """
                UPDATE memory_revectorization_job_authorizations
                SET authorization_digest = ?
                WHERE job_id = ?
                """,
                (_digest("f"), job.id),
            )
        runner = _RecordingRunner(
            lambda **_kwargs: _runner_result(
                _MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE
            )
        )

        result = self._driver(runner).recover_startup()

        self.assertIs(result.state, _MemoryRevectorizationStartupRecoveryState.UNAVAILABLE)
        self.assertEqual(result.candidate_count, 0)
        self.assertEqual(runner.calls, [])

    def test_driver_and_results_hide_host_and_job_identities(self) -> None:
        job, _, _ = self._create_live_job(index=1)
        runner = _RecordingRunner(
            lambda **_kwargs: _runner_result(
                _MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE
            )
        )
        driver = self._driver(runner)
        discovery = driver.discover_startup_job_ids()
        result = driver.wake_job(job_id=job.id)
        recovery = driver.recover_startup()

        for value in (driver, discovery, result, recovery):
            rendered = repr(value)
            self.assertNotIn(str(self.home), rendered)
            self.assertNotIn(str(self.source_root), rendered)
            self.assertNotIn(job.id, rendered)

        with self.assertRaisesRegex(ValueError, "driver is unavailable"):
            _MemoryRevectorizationDriver(
                app_home=self.home,
                plugin_source_roots=(self.source_root / "foreign",),
                mounted_runtime=self.mounted_runtime,
                _runner=runner,
            )

    def test_driver_surface_has_no_polling_thread_or_scheduler_controls(self) -> None:
        self.assertEqual(
            tuple(
                inspect.signature(_MemoryRevectorizationDriver.discover_startup_job_ids).parameters
            ),
            ("self", "limit"),
        )
        self.assertEqual(
            tuple(inspect.signature(_MemoryRevectorizationDriver.recover_startup).parameters),
            ("self", "limit"),
        )
        self.assertEqual(
            tuple(inspect.signature(_MemoryRevectorizationDriver.wake_job).parameters),
            ("self", "job_id"),
        )
        self.assertFalse(inspect.iscoroutinefunction(_MemoryRevectorizationDriver.recover_startup))
        self.assertFalse(
            inspect.iscoroutinefunction(_MemoryRevectorizationDriver.discover_startup_job_ids)
        )
        self.assertFalse(inspect.iscoroutinefunction(_MemoryRevectorizationDriver.wake_job))
        for forbidden_name in (
            "poll",
            "run_forever",
            "schedule",
            "start",
            "stop",
            "submit",
        ):
            self.assertNotIn(forbidden_name, _MemoryRevectorizationDriver.__dict__)

    def test_closed_results_and_lane_predicates_reject_raw_enum_strings(self) -> None:
        with self.assertRaisesRegex(ValueError, "startup discovery result is invalid"):
            _MemoryRevectorizationStartupDiscoveryResult(
                state="completed",  # type: ignore[arg-type]
                job_ids=(),
            )
        with self.assertRaisesRegex(ValueError, "startup discovery result is invalid"):
            _MemoryRevectorizationStartupDiscoveryResult(
                state=_MemoryRevectorizationStartupDiscoveryState.COMPLETED,
                job_ids=("not-a-job-id",),
            )
        with self.assertRaisesRegex(ValueError, "startup discovery result is invalid"):
            _MemoryRevectorizationStartupDiscoveryResult(
                state=_MemoryRevectorizationStartupDiscoveryState.COMPLETED,
                job_ids=([],),  # type: ignore[arg-type]
            )
        with self.assertRaisesRegex(ValueError, "startup discovery result is invalid"):
            duplicate_job_id = "123e4567-e89b-42d3-a456-426614174000"
            _MemoryRevectorizationStartupDiscoveryResult(
                state=_MemoryRevectorizationStartupDiscoveryState.COMPLETED,
                job_ids=(duplicate_job_id, duplicate_job_id),
            )
        with self.assertRaisesRegex(ValueError, "Job drive result is invalid"):
            _MemoryRevectorizationJobDriveResult(
                state=_MemoryRevectorizationJobDriveState.TERMINAL,
                runner_attempt_count=0,
                terminal_job_state="completed",  # type: ignore[arg-type]
            )
        with self.assertRaisesRegex(ValueError, "Core decision is invalid"):
            _MemoryRevectorizationCoreDecision(
                state=_MemoryRevectorizationCoreDecisionState.TERMINAL,
                terminal_job_state="cancelled",  # type: ignore[arg-type]
            )
        self.assertFalse(
            _is_monotonic_lane_successor(
                _MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH,
                "cutover_reserved_reconciliation",
            )
        )

    def _driver(self, runner: _RecordingRunner) -> _MemoryRevectorizationDriver:
        return _MemoryRevectorizationDriver(
            app_home=self.home,
            plugin_source_roots=(self.source_root,),
            mounted_runtime=self.mounted_runtime,
            _runner=runner,
        )

    def _create_live_job(
        self,
        *,
        index: int,
    ) -> tuple[Job, MemoryRevectorizeJobAuthorization, _AuthorizationParts]:
        parts = _parts(
            memory_scope_id=f"agent.memory.scope.driver_{index}.v1",
            memory_scope_digest=_digest(format(index % 16, "x")),
        )
        with closing(connect_existing_database(database_path(self.home))) as connection:
            job = SQLiteRuntimeStore(connection).create_job(
                job_type=MEMORY_REVECTORIZE_JOB_TYPE,
                payload=parts.metadata.payload,
            )
            authorization = MemoryRevectorizeJobAuthorization.from_parts(
                job_id=job.id,
                job_metadata=parts.metadata,
                binding=parts.binding,
                authority_scope=parts.scope,
            )
            SQLiteMemoryRevectorizeJobAuthorizationStore(connection).create(
                authorization=authorization,
                now=NOW,
            )
        return job, authorization, parts

    def _request_cancel(
        self,
        job: Job,
        authorization: MemoryRevectorizeJobAuthorization,
    ) -> None:
        with closing(connect_existing_database(database_path(self.home))) as connection:
            SQLiteMemoryRevectorizeJobAuthorizationStore(connection).transition(
                job_id=job.id,
                authorization_digest=authorization.digest,
                expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
                expected_acquisition_generation=0,
                state=MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,
                now=NOW,
            )

    def _reserve_cutover(
        self,
        job: Job,
        authorization: MemoryRevectorizeJobAuthorization,
        parts: _AuthorizationParts,
    ) -> None:
        with closing(connect_existing_database(database_path(self.home))) as connection:
            SQLitePluginSettingsStore(connection).upsert(
                plugin_id=parts.binding.provider_plugin_id,
                plugin_version="1.0.0",
                manifest_digest=parts.binding.payload["provider"]["activated_manifest_digest"],
                revision=parts.binding.payload["desired_settings_revision"],
                settings={},
            )
            SQLiteMemoryRevectorizeJobAuthorizationStore(connection).reserve_cutover(
                job_id=job.id,
                authorization_digest=authorization.digest,
                expected_acquisition_generation=0,
                now=NOW,
            )

    def _complete_from_reserved_cutover(
        self,
        job: Job,
        authorization: MemoryRevectorizeJobAuthorization,
    ) -> None:
        with closing(connect_existing_database(database_path(self.home))) as connection:
            store = SQLiteMemoryRevectorizeJobAuthorizationStore(connection)
            cutover = store.acquire(
                job_id=job.id,
                authorization_digest=authorization.digest,
                expected_state=MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED,
                now=NOW,
            )
            self.assertEqual(cutover.acquisition_generation, 1)
            store.transition(
                job_id=job.id,
                authorization_digest=authorization.digest,
                expected_state=MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED,
                expected_acquisition_generation=cutover.acquisition_generation,
                state=MemoryRevectorizeJobAuthorizationState.INVALIDATED,
                now=NOW,
            )
            runtime = SQLiteRuntimeStore(connection)
            runtime.update_job_state(job_id=job.id, state=JobState.RUNNING)
            runtime.update_job_state(job_id=job.id, state=JobState.COMPLETED)

    def _cancel_from_requested(
        self,
        job: Job,
        authorization: MemoryRevectorizeJobAuthorization,
    ) -> None:
        with closing(connect_existing_database(database_path(self.home))) as connection:
            store = SQLiteMemoryRevectorizeJobAuthorizationStore(connection)
            cancelled = store.acquire(
                job_id=job.id,
                authorization_digest=authorization.digest,
                expected_state=MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,
                now=NOW,
            )
            store.transition(
                job_id=job.id,
                authorization_digest=authorization.digest,
                expected_state=MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,
                expected_acquisition_generation=cancelled.acquisition_generation,
                state=MemoryRevectorizeJobAuthorizationState.INVALIDATED,
                now=NOW,
            )
            SQLiteRuntimeStore(connection).update_job_state(
                job_id=job.id,
                state=JobState.CANCELLED,
            )

    def _complete_through_unreported_cutover(
        self,
        job: Job,
        authorization: MemoryRevectorizeJobAuthorization,
        parts: _AuthorizationParts,
    ) -> None:
        with closing(connect_existing_database(database_path(self.home))) as connection:
            SQLitePluginSettingsStore(connection).upsert(
                plugin_id=parts.binding.provider_plugin_id,
                plugin_version="1.0.0",
                manifest_digest=parts.binding.payload["provider"]["activated_manifest_digest"],
                revision=parts.binding.payload["desired_settings_revision"],
                settings={},
            )
            store = SQLiteMemoryRevectorizeJobAuthorizationStore(connection)
            active = store.acquire(
                job_id=job.id,
                authorization_digest=authorization.digest,
                expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
                now=NOW,
            )
            store.reserve_cutover(
                job_id=job.id,
                authorization_digest=authorization.digest,
                expected_acquisition_generation=active.acquisition_generation,
                now=NOW,
            )
            cutover = store.acquire(
                job_id=job.id,
                authorization_digest=authorization.digest,
                expected_state=MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED,
                now=NOW,
            )
            store.transition(
                job_id=job.id,
                authorization_digest=authorization.digest,
                expected_state=MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED,
                expected_acquisition_generation=cutover.acquisition_generation,
                state=MemoryRevectorizeJobAuthorizationState.INVALIDATED,
                now=NOW,
            )
            runtime = SQLiteRuntimeStore(connection)
            runtime.update_job_state(job_id=job.id, state=JobState.RUNNING)
            runtime.update_job_state(job_id=job.id, state=JobState.COMPLETED)

    def _job_ordering_key(self, job_id: str) -> tuple[str, str]:
        with closing(connect_existing_database(database_path(self.home))) as connection:
            job = SQLiteRuntimeStore(connection).get_job(job_id)
        assert job is not None
        return job.created_at, job.id


class MemoryRevectorizationEmbeddingReplayTests(unittest.TestCase):
    def setUp(self) -> None:
        from tests.support.memory.revectorization import start as source
        from tests.support.substrate.home import initialized_home

        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        root = Path(temporary_directory.name)
        app_home = initialized_home(root)
        storage = self.enterContext(select_core_storage(app_home))
        self.fixture = source._build_fixture(
            root,
            app_home=app_home,
            storage_provider=storage.conversation_storage(),
        )
        self.addCleanup(lambda: asyncio.run(self.fixture.mounted_runtime.stop()))
        source._insert_active_generation(self.fixture)
        with source._patched_target(self.fixture):
            started = source._cli_start(self.fixture)
        self.assertEqual(started.result_state, "queued")
        assert started.job_id is not None
        self.job_id = started.job_id

    def _patched_target(self):
        from contextlib import ExitStack, contextmanager
        from dataclasses import replace
        from unittest.mock import patch

        import branespace.app.services.memory.revectorizations.execution.reacquisition as reacquisition
        import branespace.app.services.memory.revectorizations.provider.checkpoints as checkpoints
        import branespace.app.services.models.embedding.bound_invocations as bound_embedding
        from tests.support.memory.revectorization import start as source

        original = bound_embedding.resolve_model_embedding_operation_binding
        scoped_original = bound_embedding._resolve_profile_scoped_model_embedding_operation_binding

        def fixture_binding(value):
            return replace(
                value,
                provider_class="local_runtime",
                data_egress_class="local_process",
                connection_type_id=source.CONNECTION_TYPE_ID,
            )

        @contextmanager
        def active():
            with ExitStack() as stack:
                for module in (reacquisition, checkpoints):
                    stack.enter_context(
                        patch.object(
                            module,
                            "_inspect_memory_revectorization_target_eligibility",
                            return_value=self.fixture.eligibility,
                        )
                    )
                    stack.enter_context(
                        patch.object(
                            module,
                            "resolve_model_embedding_operation_binding",
                            side_effect=lambda **kw: fixture_binding(original(**kw)),
                        )
                    )
                stack.enter_context(
                    patch.object(
                        bound_embedding,
                        "resolve_model_embedding_operation_binding",
                        side_effect=lambda **kw: fixture_binding(original(**kw)),
                    )
                )
                stack.enter_context(
                    patch.object(
                        bound_embedding,
                        "_resolve_profile_scoped_model_embedding_operation_binding",
                        side_effect=lambda **kw: (
                            fixture_binding(scoped_original(**kw)[0]),
                            scoped_original(**kw)[1],
                        ),
                    )
                )
                yield

        return active()

    def _install_doubles(self, *, embedding_behavior: Callable[..., Any]) -> list[int]:
        import struct
        from dataclasses import replace

        from branespace.app.services.extensions.runtime import ProviderHandlerReference
        from tests.support.memory.revectorization import start as source

        dispatches: list[int] = []

        def confirm(database: Any, context: Any, *, target: bool = False) -> Any:
            generation = database.snapshot().generation
            assert generation is not None
            space = generation.vector_space
            context.active_generation.confirm_current(
                generation_pin=generation.generation_pin,
                embedding_provider_id=space.payload["provider_id"],
                embedding_model_id=space.model_id,
                vector_space_schema_id=space.payload["schema_id"],
                vector_space_digest=space.digest,
            )
            return database

        def memory_handler(_request: object, context: Any) -> object:
            if context.phase == "cancel_reconciliation":
                context.complete_abandonment(lambda db: confirm(db, context).abandon())
                return {"schema_version": 1, "outcome": "cancelled"}
            if context.phase == "promotion_reconciliation":
                context.confirm_promoted(
                    lambda db: confirm(db, context, target=True).confirm_promoted()
                )
                return {"schema_version": 1, "outcome": "already_active"}
            state = context.provider_database.with_transaction(
                lambda db: confirm(db, context).begin(
                    target_generation_pin="target-pin-" + self.job_id
                )
            )
            page = context.provider_database.with_transaction(
                lambda db: confirm(db, context).read_page(expected=state, limit=8)
            )
            response = context.embed_documents(text_inputs=tuple(item.proposition for item in page))
            vectors = tuple(struct.pack(f"<{len(v)}f", *v) for v in response.float_vectors)
            state = context.provider_database.with_transaction(
                lambda db: confirm(db, context).commit_page(
                    expected=state, page=page, vectors=vectors
                )
            )
            context.provider_database.with_transaction(
                lambda db: confirm(db, context).ready(expected=state)
            )
            context.promote(lambda db: confirm(db, context).promote())
            return {"schema_version": 1, "outcome": "activated"}

        runtime = self.fixture.mounted_runtime.loading_result
        handlers = []
        for reference in runtime.provider_handlers:
            if reference.provider_id == source.MEMORY_PROVIDER_ID:
                handlers.append(replace(reference, handler=memory_handler))
            elif reference.provider_id == source.EMBEDDING_PROVIDER_ID:
                original_embed = reference.handler

                def counting_embed(request_envelope: Any, ctx: Any, _orig=original_embed) -> Any:
                    dispatches.append(1)
                    return embedding_behavior(request_envelope, ctx, _orig)

                handlers.append(
                    ProviderHandlerReference(
                        provider_id=reference.provider_id,
                        provider_plugin_id=reference.provider_plugin_id,
                        capability_name=reference.capability_name,
                        handler=counting_embed,
                        accepts_context=reference.accepts_context,
                    )
                )
            else:
                handlers.append(reference)
        self.fixture.mounted_runtime._loading_result = replace(
            runtime, provider_handlers=tuple(handlers)
        )
        return dispatches

    def _new_driver(self) -> _MemoryRevectorizationDriver:
        return _MemoryRevectorizationDriver(
            app_home=self.fixture.app_home,
            plugin_source_roots=(self.fixture.source_root,),
            mounted_runtime=self.fixture.mounted_runtime,
        )

    def test_uncertain_embedding_response_dispatches_once_including_on_subsequent_wakes(
        self,
    ) -> None:
        from branespace.app.services.memory.revectorizations.operator.cancel import (
            cancel_memory_revectorization_from_local_operator,
        )

        def uncertain_provider(_request: Any, _ctx: Any, _orig: Any) -> Any:
            raise RuntimeError("simulated network timeout after external send")

        dispatches = self._install_doubles(embedding_behavior=uncertain_provider)
        driver = self._new_driver()

        with self._patched_target():
            first = driver.wake_job(job_id=self.job_id)
            second = driver.wake_job(job_id=self.job_id)
            restarted = self._new_driver().recover_startup()

        self.assertIs(first.state, _MemoryRevectorizationJobDriveState.OUTCOME_UNKNOWN)
        self.assertEqual(first.runner_attempt_count, 1)
        self.assertIs(second.state, _MemoryRevectorizationJobDriveState.OUTCOME_UNKNOWN)
        self.assertEqual(second.runner_attempt_count, 0)
        self.assertEqual(restarted.outcome_unknown_count, 1)
        self.assertEqual(restarted.terminal_count, 0)
        self.assertEqual(len(dispatches), 1)

        cancelled = cancel_memory_revectorization_from_local_operator(
            storage_provider=self.fixture.storage_provider,
            home=self.fixture.app_home,
            job_id=self.job_id,
        )
        self.assertEqual(cancelled.result_state, "cancel_requested")
        with self._patched_target():
            reconciled = self._new_driver().wake_job(job_id=self.job_id)
        self.assertIs(reconciled.state, _MemoryRevectorizationJobDriveState.TERMINAL)
        self.assertIs(reconciled.terminal_job_state, JobState.CANCELLED)
        self.assertEqual(len(dispatches), 1)

    def test_proven_pre_dispatch_failure_can_still_recover(self) -> None:
        from unittest.mock import patch

        from branespace.app.services.models.embedding import bound_invocations
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        dispatches = self._install_doubles(embedding_behavior=lambda req, ctx, orig: orig(req, ctx))
        driver = self._new_driver()

        with (
            self._patched_target(),
            patch.object(
                bound_invocations.embedding_invocation_events,
                "record_model_embedding_started_event",
                side_effect=CoreStorageUnavailable("transient pre-dispatch outage"),
            ),
        ):
            first = driver.wake_job(job_id=self.job_id)

        self.assertIs(first.state, _MemoryRevectorizationJobDriveState.LIVE_UNAVAILABLE)
        self.assertEqual(len(dispatches), 0)

        with self._patched_target():
            second = driver.wake_job(job_id=self.job_id)

        self.assertIs(second.state, _MemoryRevectorizationJobDriveState.TERMINAL)
        self.assertIs(second.terminal_job_state, JobState.COMPLETED)
        self.assertEqual(len(dispatches), 1)


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from uuid import UUID

from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.extensions.runtime import (
    Job,
    JobState,
)
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorization,
    MemoryRevectorizeJobAuthorizationState,
    MemoryRevectorizeJobMetadata,
)
from branespace.kernel.domain.memory.revectorization_primitives import (
    MEMORY_REVECTORIZE_JOB_TYPE,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.memory.memory_revectorizations import (
    MEMORY_REVECTORIZATION_LIVE_SCAN_MAX_LIMIT,
    MemoryRevectorizeJobAuthorizationRecord,
)
from branespace.kernel.ports.memory.native_vector_layouts import MemoryNativeVectorLayoutProvisioner

from .acquisition import (
    _MemoryRevectorizationJobAcquisitionLane,
    _revalidate_loaded_job_authorization,
)
from .dispatch_fence import find_unresolved_embedding_dispatch
from .runner import (
    _MemoryRevectorizationRunnerResult,
    _MemoryRevectorizationRunnerResultState,
    _run_memory_revectorization_job_once,
    _try_acquire_memory_revectorization_shared_scope_fence,
)

__all__: tuple[str, ...] = ()

_MAX_RUNNER_ATTEMPTS_PER_WAKE = 5


class _MemoryRevectorizationJobDriveState(StrEnum):
    TERMINAL = "terminal"
    LIVE_UNAVAILABLE = "live_unavailable"
    UNAVAILABLE = "unavailable"
    OUTCOME_UNKNOWN = "outcome_unknown"


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRevectorizationJobDriveResult:
    """Content-free result of synchronously driving one exact Job wakeup."""

    state: _MemoryRevectorizationJobDriveState
    runner_attempt_count: int
    terminal_job_state: JobState | None = None

    def __post_init__(self) -> None:
        if type(self.state) is not _MemoryRevectorizationJobDriveState:
            raise ValueError("Memory revectorization Job drive result is invalid.")
        if (
            type(self.runner_attempt_count) is not int
            or self.runner_attempt_count < 0
            or self.runner_attempt_count > _MAX_RUNNER_ATTEMPTS_PER_WAKE
        ):
            raise ValueError("Memory revectorization Job drive result is invalid.")
        if self.state is _MemoryRevectorizationJobDriveState.TERMINAL:
            if type(self.terminal_job_state) is not JobState or self.terminal_job_state not in (
                JobState.COMPLETED,
                JobState.CANCELLED,
            ):
                raise ValueError("Memory revectorization Job drive result is invalid.")
        elif self.terminal_job_state is not None:
            raise ValueError("Memory revectorization Job drive result is invalid.")

    def __repr__(self) -> str:
        return "<Memory revectorization Job drive result>"


class _MemoryRevectorizationStartupRecoveryState(StrEnum):
    COMPLETED = "completed"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRevectorizationStartupRecoveryResult:
    """Bounded aggregate without Job, provider, scope, or payload identities."""

    state: _MemoryRevectorizationStartupRecoveryState
    candidate_count: int
    terminal_count: int
    live_unavailable_count: int
    unavailable_count: int
    outcome_unknown_count: int

    def __post_init__(self) -> None:
        if type(self.state) is not _MemoryRevectorizationStartupRecoveryState:
            raise ValueError("Memory revectorization startup recovery result is invalid.")
        counts = (
            self.candidate_count,
            self.terminal_count,
            self.live_unavailable_count,
            self.unavailable_count,
            self.outcome_unknown_count,
        )
        if any(type(count) is not int or count < 0 for count in counts):
            raise ValueError("Memory revectorization startup recovery result is invalid.")
        classified_count = sum(counts[1:])
        if self.state is _MemoryRevectorizationStartupRecoveryState.COMPLETED:
            if (
                self.candidate_count > MEMORY_REVECTORIZATION_LIVE_SCAN_MAX_LIMIT
                or classified_count != self.candidate_count
            ):
                raise ValueError("Memory revectorization startup recovery result is invalid.")
        elif any(counts):
            raise ValueError("Memory revectorization startup recovery result is invalid.")

    def __repr__(self) -> str:
        return "<Memory revectorization startup recovery result>"


class _MemoryRevectorizationStartupDiscoveryState(StrEnum):
    COMPLETED = "completed"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRevectorizationStartupDiscoveryResult:
    """One bounded, repr-hidden snapshot of exact live Job identities."""

    state: _MemoryRevectorizationStartupDiscoveryState
    job_ids: tuple[str, ...] = field(repr=False)

    def __post_init__(self) -> None:
        if type(self.state) is not _MemoryRevectorizationStartupDiscoveryState:
            raise ValueError("Memory revectorization startup discovery result is invalid.")
        if type(self.job_ids) is not tuple:
            raise ValueError("Memory revectorization startup discovery result is invalid.")
        if self.state is _MemoryRevectorizationStartupDiscoveryState.UNAVAILABLE:
            if self.job_ids:
                raise ValueError("Memory revectorization startup discovery result is invalid.")
            return
        if (
            len(self.job_ids) > MEMORY_REVECTORIZATION_LIVE_SCAN_MAX_LIMIT
            or any(_require_job_id(job_id) is None for job_id in self.job_ids)
            or len(set(self.job_ids)) != len(self.job_ids)
        ):
            raise ValueError("Memory revectorization startup discovery result is invalid.")

    def __repr__(self) -> str:
        return "<Memory revectorization startup discovery result>"


class _MemoryRevectorizationCoreDecisionState(StrEnum):
    LIVE = "live"
    LIVE_BUSY = "live_busy"
    TERMINAL = "terminal"
    OUTCOME_UNKNOWN = "outcome_unknown"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRevectorizationCoreDecision:
    state: _MemoryRevectorizationCoreDecisionState
    lane: _MemoryRevectorizationJobAcquisitionLane | None = None
    terminal_job_state: JobState | None = None

    def __post_init__(self) -> None:
        if type(self.state) is not _MemoryRevectorizationCoreDecisionState:
            raise ValueError("Memory revectorization Core decision is invalid.")
        if self.state is _MemoryRevectorizationCoreDecisionState.LIVE:
            if (
                type(self.lane) is not _MemoryRevectorizationJobAcquisitionLane
                or self.terminal_job_state is not None
            ):
                raise ValueError("Memory revectorization Core decision is invalid.")
        elif self.state is _MemoryRevectorizationCoreDecisionState.TERMINAL:
            if (
                self.lane is not None
                or type(self.terminal_job_state) is not JobState
                or self.terminal_job_state not in (JobState.COMPLETED, JobState.CANCELLED)
            ):
                raise ValueError("Memory revectorization Core decision is invalid.")
        elif self.lane is not None or self.terminal_job_state is not None:
            raise ValueError("Memory revectorization Core decision is invalid.")

    def __repr__(self) -> str:
        return "<Memory revectorization Core decision>"


_MemoryRevectorizationRunner = Callable[..., _MemoryRevectorizationRunnerResult]


class _MemoryRevectorizationDriver:
    """Synchronous, operation-specific Memory revectorization recovery driver."""

    __slots__ = (
        "_app_home",
        "_mounted_runtime",
        "_native_vector_layouts",
        "_storage_provider",
        "_plugin_source_roots",
        "_runner",
    )

    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[Path],
        mounted_runtime: MountedPluginRuntime,
        _runner: _MemoryRevectorizationRunner = _run_memory_revectorization_job_once,
        native_vector_layouts: MemoryNativeVectorLayoutProvisioner | None = None,
    ) -> None:
        exact_home, exact_roots = _require_driver_host(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
        )
        if not callable(_runner):
            raise ValueError("Memory revectorization driver is unavailable.")
        self._app_home = exact_home
        self._plugin_source_roots = exact_roots
        self._mounted_runtime = mounted_runtime
        self._native_vector_layouts = native_vector_layouts
        self._storage_provider = runtime_storage_provider(
            exact_home, mounted_runtime.loading_result
        )
        if native_vector_layouts is not None:
            from functools import partial

            _runner = partial(_runner, native_vector_layouts=native_vector_layouts)
        self._runner = _runner

    def __repr__(self) -> str:
        return "<Memory revectorization driver>"

    def recover_startup(
        self,
        *,
        limit: int = MEMORY_REVECTORIZATION_LIVE_SCAN_MAX_LIMIT,
    ) -> _MemoryRevectorizationStartupRecoveryResult:
        """Drive one deterministic, bounded snapshot of live Jobs exactly once.

        A full page deliberately schedules no follow-up page and performs no
        polling.  Any remaining live Jobs are eligible for a later explicit
        wakeup or process-start recovery snapshot.
        """

        discovery = self.discover_startup_job_ids(limit=limit)
        if (
            type(discovery) is not _MemoryRevectorizationStartupDiscoveryResult
            or discovery.state is not _MemoryRevectorizationStartupDiscoveryState.COMPLETED
        ):
            return _unavailable_recovery_result()

        counts = {
            _MemoryRevectorizationJobDriveState.TERMINAL: 0,
            _MemoryRevectorizationJobDriveState.LIVE_UNAVAILABLE: 0,
            _MemoryRevectorizationJobDriveState.UNAVAILABLE: 0,
            _MemoryRevectorizationJobDriveState.OUTCOME_UNKNOWN: 0,
        }
        for job_id in discovery.job_ids:
            result = self.wake_job(job_id=job_id)
            counts[result.state] += 1
        _reconcile_stale_operational_failures(storage_provider=self._storage_provider)
        return _MemoryRevectorizationStartupRecoveryResult(
            state=_MemoryRevectorizationStartupRecoveryState.COMPLETED,
            candidate_count=len(discovery.job_ids),
            terminal_count=counts[_MemoryRevectorizationJobDriveState.TERMINAL],
            live_unavailable_count=counts[_MemoryRevectorizationJobDriveState.LIVE_UNAVAILABLE],
            unavailable_count=counts[_MemoryRevectorizationJobDriveState.UNAVAILABLE],
            outcome_unknown_count=counts[_MemoryRevectorizationJobDriveState.OUTCOME_UNKNOWN],
        )

    def discover_startup_job_ids(
        self,
        *,
        limit: int = MEMORY_REVECTORIZATION_LIVE_SCAN_MAX_LIMIT,
    ) -> _MemoryRevectorizationStartupDiscoveryResult:
        """Read one deterministic live-Job snapshot without driving providers."""

        if (
            type(limit) is not int
            or limit < 1
            or limit > MEMORY_REVECTORIZATION_LIVE_SCAN_MAX_LIMIT
        ):
            return _unavailable_discovery_result()
        try:
            with self._storage_provider.session(readonly=True) as session, session.read_snapshot():
                candidates = session.memory_authorizations.list_live(limit=limit)
            return _MemoryRevectorizationStartupDiscoveryResult(
                state=_MemoryRevectorizationStartupDiscoveryState.COMPLETED,
                job_ids=tuple(candidate.job.id for candidate in candidates),
            )
        except Exception:
            return _unavailable_discovery_result()

    def wake_job(self, *, job_id: str) -> _MemoryRevectorizationJobDriveResult:
        """Synchronously drive one exact Job with bounded in-call reconciliation."""

        exact_job_id = _require_job_id(job_id)
        if exact_job_id is None:
            return _drive_result(_MemoryRevectorizationJobDriveState.UNAVAILABLE)
        decision, unresolved_observation = _read_core_decision_with_failure(
            storage_provider=self._storage_provider,
            app_home=self._app_home,
            job_id=exact_job_id,
        )
        if decision.state is _MemoryRevectorizationCoreDecisionState.TERMINAL:
            _resolve_terminal_operational_failure(
                app_home=self._app_home,
                storage_provider=self._storage_provider,
                job_id=exact_job_id,
            )
            return _terminal_drive_result(
                runner_attempt_count=0,
                terminal_job_state=decision.terminal_job_state,
            )
        if decision.state is _MemoryRevectorizationCoreDecisionState.LIVE_BUSY:
            return _drive_result(_MemoryRevectorizationJobDriveState.LIVE_UNAVAILABLE)
        if decision.state is _MemoryRevectorizationCoreDecisionState.OUTCOME_UNKNOWN:
            if unresolved_observation is not None:
                _publish_unresolved_observation(
                    app_home=self._app_home,
                    storage_provider=self._storage_provider,
                    observation=unresolved_observation,
                )
            return _drive_result(_MemoryRevectorizationJobDriveState.OUTCOME_UNKNOWN)
        if decision.state is not _MemoryRevectorizationCoreDecisionState.LIVE:
            return _drive_result(_MemoryRevectorizationJobDriveState.UNAVAILABLE)
        lane = decision.lane
        if type(lane) is not _MemoryRevectorizationJobAcquisitionLane:
            return _drive_result(_MemoryRevectorizationJobDriveState.UNAVAILABLE)

        attempts = 0
        followed_monotonic_transition = False
        reconciled_steps: set[str] = set()
        if lane is _MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH:
            precheck = self._reconcile_outstanding_native_step(
                job_id=exact_job_id,
                reconciled_steps=reconciled_steps,
            )
            if precheck == "busy":
                return _drive_result(_MemoryRevectorizationJobDriveState.LIVE_UNAVAILABLE)
            if precheck == "unresolved":
                return _drive_result(_MemoryRevectorizationJobDriveState.OUTCOME_UNKNOWN)
            if precheck == "changed":
                refreshed = _read_memory_revectorization_core_decision(
                    storage_provider=self._storage_provider,
                    app_home=self._app_home,
                    job_id=exact_job_id,
                )
                if refreshed.state is _MemoryRevectorizationCoreDecisionState.TERMINAL:
                    _resolve_terminal_operational_failure(
                        app_home=self._app_home,
                        storage_provider=self._storage_provider,
                        job_id=exact_job_id,
                    )
                    return _terminal_drive_result(
                        runner_attempt_count=0,
                        terminal_job_state=refreshed.terminal_job_state,
                    )
                if (
                    refreshed.state is _MemoryRevectorizationCoreDecisionState.LIVE
                    and type(refreshed.lane) is _MemoryRevectorizationJobAcquisitionLane
                ):
                    lane = refreshed.lane
                else:
                    return _drive_result(_MemoryRevectorizationJobDriveState.LIVE_UNAVAILABLE)
        while attempts < _MAX_RUNNER_ATTEMPTS_PER_WAKE:
            attempts += 1
            try:
                result = self._runner(
                    app_home=self._app_home,
                    plugin_source_roots=self._plugin_source_roots,
                    mounted_runtime=self._mounted_runtime,
                    job_id=exact_job_id,
                    lane=lane,
                )
            except Exception:
                return _drive_result(
                    _MemoryRevectorizationJobDriveState.LIVE_UNAVAILABLE,
                    runner_attempt_count=attempts,
                )
            if type(result) is not _MemoryRevectorizationRunnerResult:
                return _drive_result(
                    _MemoryRevectorizationJobDriveState.LIVE_UNAVAILABLE,
                    runner_attempt_count=attempts,
                )

            if result.state is _MemoryRevectorizationRunnerResultState.TERMINAL_COMMITTED:
                terminal = _read_memory_revectorization_core_decision(
                    storage_provider=self._storage_provider,
                    app_home=self._app_home,
                    job_id=exact_job_id,
                )
                if (
                    _lane_permits_terminal_state(lane, result.terminal_job_state)
                    and terminal.state is _MemoryRevectorizationCoreDecisionState.TERMINAL
                    and terminal.terminal_job_state is result.terminal_job_state
                ):
                    return _terminal_drive_result(
                        runner_attempt_count=attempts,
                        terminal_job_state=terminal.terminal_job_state,
                    )
                return _drive_result(
                    _MemoryRevectorizationJobDriveState.OUTCOME_UNKNOWN,
                    runner_attempt_count=attempts,
                )

            if result.state is _MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE:
                reread = _read_memory_revectorization_core_decision(
                    storage_provider=self._storage_provider,
                    app_home=self._app_home,
                    job_id=exact_job_id,
                )
                if reread.state is _MemoryRevectorizationCoreDecisionState.TERMINAL:
                    _resolve_terminal_operational_failure(
                        app_home=self._app_home,
                        storage_provider=self._storage_provider,
                        job_id=exact_job_id,
                    )
                    return _terminal_drive_result(
                        runner_attempt_count=attempts,
                        terminal_job_state=reread.terminal_job_state,
                    )
                return _drive_result(
                    _MemoryRevectorizationJobDriveState.LIVE_UNAVAILABLE,
                    runner_attempt_count=attempts,
                )

            if result.state is _MemoryRevectorizationRunnerResultState.REACQUIRE_REQUIRED:
                next_lane = result.next_lane
                if followed_monotonic_transition or not _is_monotonic_lane_successor(
                    lane, next_lane
                ):
                    return _drive_result(
                        _MemoryRevectorizationJobDriveState.LIVE_UNAVAILABLE,
                        runner_attempt_count=attempts,
                    )
                reread = _read_memory_revectorization_core_decision(
                    storage_provider=self._storage_provider,
                    app_home=self._app_home,
                    job_id=exact_job_id,
                )
                if reread.state is _MemoryRevectorizationCoreDecisionState.TERMINAL:
                    _resolve_terminal_operational_failure(
                        app_home=self._app_home,
                        storage_provider=self._storage_provider,
                        job_id=exact_job_id,
                    )
                    return _terminal_drive_result(
                        runner_attempt_count=attempts,
                        terminal_job_state=reread.terminal_job_state,
                    )
                if (
                    reread.state is not _MemoryRevectorizationCoreDecisionState.LIVE
                    or reread.lane is not next_lane
                ):
                    return _drive_result(
                        _MemoryRevectorizationJobDriveState.LIVE_UNAVAILABLE,
                        runner_attempt_count=attempts,
                    )
                followed_monotonic_transition = True
                lane = next_lane
                continue

            if result.state is _MemoryRevectorizationRunnerResultState.OUTCOME_UNKNOWN:
                reread, unresolved_observation = _read_core_decision_with_failure(
                    storage_provider=self._storage_provider,
                    app_home=self._app_home,
                    job_id=exact_job_id,
                )
                if reread.state is _MemoryRevectorizationCoreDecisionState.TERMINAL:
                    _resolve_terminal_operational_failure(
                        app_home=self._app_home,
                        storage_provider=self._storage_provider,
                        job_id=exact_job_id,
                    )
                    return _terminal_drive_result(
                        runner_attempt_count=attempts,
                        terminal_job_state=reread.terminal_job_state,
                    )
                if reread.state is _MemoryRevectorizationCoreDecisionState.LIVE_BUSY:
                    return _drive_result(
                        _MemoryRevectorizationJobDriveState.LIVE_UNAVAILABLE,
                        runner_attempt_count=attempts,
                    )
                if reread.state is not _MemoryRevectorizationCoreDecisionState.LIVE:
                    if unresolved_observation is not None:
                        _publish_unresolved_observation(
                            app_home=self._app_home,
                            storage_provider=self._storage_provider,
                            observation=unresolved_observation,
                        )
                    return _drive_result(
                        _MemoryRevectorizationJobDriveState.OUTCOME_UNKNOWN,
                        runner_attempt_count=attempts,
                    )
                next_lane = reread.lane
                if type(next_lane) is not _MemoryRevectorizationJobAcquisitionLane:
                    return _drive_result(
                        _MemoryRevectorizationJobDriveState.OUTCOME_UNKNOWN,
                        runner_attempt_count=attempts,
                    )
                if next_lane is lane:
                    if (
                        lane is _MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH
                        and result.reconcile_native_preparation
                    ):
                        reconciled = self._reconcile_outstanding_native_step(
                            job_id=exact_job_id,
                            reconciled_steps=reconciled_steps,
                            allow_settled_readiness_check=result.reconcile_native_readiness,
                        )
                        if reconciled == "settled":
                            continue
                        if reconciled == "busy":
                            return _drive_result(
                                _MemoryRevectorizationJobDriveState.LIVE_UNAVAILABLE,
                                runner_attempt_count=attempts,
                            )
                        if reconciled == "changed":
                            after = _read_memory_revectorization_core_decision(
                                storage_provider=self._storage_provider,
                                app_home=self._app_home,
                                job_id=exact_job_id,
                            )
                            if after.state is _MemoryRevectorizationCoreDecisionState.TERMINAL:
                                _resolve_terminal_operational_failure(
                                    app_home=self._app_home,
                                    storage_provider=self._storage_provider,
                                    job_id=exact_job_id,
                                )
                                return _terminal_drive_result(
                                    runner_attempt_count=attempts,
                                    terminal_job_state=after.terminal_job_state,
                                )
                            if (
                                after.state is _MemoryRevectorizationCoreDecisionState.LIVE
                                and not followed_monotonic_transition
                                and _is_monotonic_lane_successor(lane, after.lane)
                            ):
                                followed_monotonic_transition = True
                                lane = after.lane
                                continue
                    return _drive_result(
                        _MemoryRevectorizationJobDriveState.OUTCOME_UNKNOWN,
                        runner_attempt_count=attempts,
                    )
                if followed_monotonic_transition or not _is_monotonic_lane_successor(
                    lane, next_lane
                ):
                    return _drive_result(
                        _MemoryRevectorizationJobDriveState.OUTCOME_UNKNOWN,
                        runner_attempt_count=attempts,
                    )
                followed_monotonic_transition = True
                lane = next_lane
                continue

            return _drive_result(
                _MemoryRevectorizationJobDriveState.LIVE_UNAVAILABLE,
                runner_attempt_count=attempts,
            )

        return _drive_result(
            _MemoryRevectorizationJobDriveState.OUTCOME_UNKNOWN,
            runner_attempt_count=attempts,
        )

    def _reconcile_outstanding_native_step(
        self,
        *,
        job_id: str,
        reconciled_steps: set[str],
        allow_settled_readiness_check: bool = False,
    ) -> str:
        """Reconcile at most one distinct recorded DDL step without bumping acquisition."""
        from contextlib import suppress

        from branespace.app.services.operational_failures.memory_revectorization import (
            DIAGNOSTIC_CODE_TO_NATIVE_STEP,
            MEMORY_REVECTORIZATION_OPERATION,
            memory_revectorization_problem_key,
            publish_memory_revectorization_native_step_observation,
            resolve_memory_revectorization_native_step_failure,
        )
        from branespace.kernel.ports.memory.native_vector_layouts import (
            MemoryNativeVectorOutcomeUnknown,
            MemoryNativeVectorPreconditionUnavailable,
            MemoryNativeVectorReadinessUnavailable,
            MemoryNativeVectorStepReceipt,
        )
        from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

        from .native_layouts import (
            build_active_rebuild_native_request,
            find_recorded_native_step,
            select_unsettled_native_step,
        )

        provisioner = self._native_vector_layouts
        if provisioner is None:
            return "none"
        try:
            built = build_active_rebuild_native_request(
                self._storage_provider,
                job_id=job_id,
            )
        except Exception:
            return "none"
        if built is None:
            return "none"
        record, _initial_request, _initial_phase = built
        try:
            fence = _try_acquire_memory_revectorization_shared_scope_fence(
                app_home=self._app_home,
                provider_plugin_id=record.provider_plugin_id,
                memory_scope_id=record.memory_scope_id,
            )
        except Exception:
            return "busy"
        if fence is None:
            return "busy"
        try:
            built = build_active_rebuild_native_request(
                self._storage_provider,
                job_id=job_id,
            )
            if built is None:
                return "changed"
            record, request, phase = built
            active_step = None
            with (
                suppress(Exception),
                self._storage_provider.session(readonly=True) as session,
                session.read_snapshot(),
            ):
                failures = getattr(session, "operational_failures", None)
                if failures is not None:
                    active = failures.get_active(memory_revectorization_problem_key(job_id))
                    if (
                        active is not None
                        and active.active
                        and active.operation == MEMORY_REVECTORIZATION_OPERATION
                    ):
                        active_step = DIAGNOSTIC_CODE_TO_NATIVE_STEP.get(active.diagnostic_code)
            try:
                journal_steps = provisioner.inspect_rebuild_journal(request)
            except MemoryNativeVectorPreconditionUnavailable:
                return "changed"
            except Exception:
                return "unresolved"
            target = select_unsettled_native_step(journal_steps)
            if target is None:
                if active_step is not None:
                    target = find_recorded_native_step(journal_steps, step=active_step)
                elif allow_settled_readiness_check and phase == "ready":
                    target = find_recorded_native_step(journal_steps, step="index")
                if target is None:
                    return "none"
            if target.step in reconciled_steps:
                with suppress(Exception):
                    publish_memory_revectorization_native_step_observation(
                        app_home=self._app_home,
                        storage_provider=self._storage_provider,
                        job_id=job_id,
                        step=target.step,
                        intent_event_id=target.intent_event_id,
                        expected_acquisition_generation=record.acquisition_generation,
                    )
                return "unresolved"
            reconciled_steps.add(target.step)
            try:
                receipt = provisioner.reconcile_rebuild_step(request, step=target.step)
            except MemoryNativeVectorPreconditionUnavailable:
                return "changed"
            except (
                MemoryNativeVectorOutcomeUnknown,
                MemoryNativeVectorReadinessUnavailable,
                TransactionOutcomeUnknownError,
                Exception,
            ):
                with suppress(Exception):
                    publish_memory_revectorization_native_step_observation(
                        app_home=self._app_home,
                        storage_provider=self._storage_provider,
                        job_id=job_id,
                        step=target.step,
                        intent_event_id=target.intent_event_id,
                        expected_acquisition_generation=record.acquisition_generation,
                    )
                return "unresolved"
            if (
                type(receipt) is not MemoryNativeVectorStepReceipt
                or receipt.job_id != job_id
                or receipt.step != target.step
            ):
                with suppress(Exception):
                    publish_memory_revectorization_native_step_observation(
                        app_home=self._app_home,
                        storage_provider=self._storage_provider,
                        job_id=job_id,
                        step=target.step,
                        intent_event_id=target.intent_event_id,
                        expected_acquisition_generation=record.acquisition_generation,
                    )
                return "unresolved"
            with suppress(Exception):
                resolve_memory_revectorization_native_step_failure(
                    app_home=self._app_home,
                    storage_provider=self._storage_provider,
                    job_id=job_id,
                    receipt=receipt,
                )
            return "settled"
        finally:
            with suppress(BaseException):
                fence.release()


def _read_memory_revectorization_core_decision(
    *,
    storage_provider: ConversationStorageProvider,
    app_home: Path,
    job_id: str,
) -> _MemoryRevectorizationCoreDecision:
    decision, _ = _read_core_decision_with_failure(
        storage_provider=storage_provider,
        app_home=app_home,
        job_id=job_id,
    )
    return decision


def _read_snapshot_core_decision(
    *,
    storage_provider: ConversationStorageProvider,
    job_id: str,
) -> tuple[
    _MemoryRevectorizationCoreDecision,
    MemoryRevectorizeJobAuthorizationRecord | None,
    bool,
    object | None,
]:
    with (
        storage_provider.session(readonly=True) as session,
        session.read_snapshot(),
    ):
        job = session.runtime.get_job(job_id)
        record = session.memory_authorizations.get(job_id)
        decision = _decision_from_records(job=job, record=record)
        if (
            decision.state is _MemoryRevectorizationCoreDecisionState.LIVE
            and decision.lane is _MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH
            and record is not None
        ):
            unresolved, unresolved_event = find_unresolved_embedding_dispatch(
                session,
                job_id=job_id,
                authorization_digest=record.authorization_digest,
                acquisition_generation=record.acquisition_generation,
            )
            return decision, record, unresolved, unresolved_event
        return decision, record, False, None


def _read_core_decision_with_failure(
    *,
    storage_provider: ConversationStorageProvider,
    app_home: Path,
    job_id: str,
) -> tuple[_MemoryRevectorizationCoreDecision, object | None]:
    from contextlib import suppress

    try:
        decision, record, unresolved, unresolved_event = _read_snapshot_core_decision(
            storage_provider=storage_provider,
            job_id=job_id,
        )
        if (
            decision.state is _MemoryRevectorizationCoreDecisionState.LIVE
            and decision.lane is _MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH
            and record is not None
            and unresolved
        ):
            try:
                fence = _try_acquire_memory_revectorization_shared_scope_fence(
                    app_home=app_home,
                    provider_plugin_id=record.provider_plugin_id,
                    memory_scope_id=record.memory_scope_id,
                )
            except Exception:
                return (
                    _MemoryRevectorizationCoreDecision(
                        state=_MemoryRevectorizationCoreDecisionState.LIVE_BUSY
                    ),
                    None,
                )
            if fence is None:
                return (
                    _MemoryRevectorizationCoreDecision(
                        state=_MemoryRevectorizationCoreDecisionState.LIVE_BUSY
                    ),
                    None,
                )
            try:
                decision, record, unresolved, unresolved_event = _read_snapshot_core_decision(
                    storage_provider=storage_provider,
                    job_id=job_id,
                )
            finally:
                with suppress(BaseException):
                    fence.release()
            if (
                decision.state is _MemoryRevectorizationCoreDecisionState.LIVE
                and decision.lane is _MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH
                and record is not None
                and unresolved
            ):
                return (
                    _MemoryRevectorizationCoreDecision(
                        state=_MemoryRevectorizationCoreDecisionState.OUTCOME_UNKNOWN
                    ),
                    _unresolved_failure_observation(
                        record=record,
                        unresolved_event=unresolved_event,
                    ),
                )
        return decision, None
    except Exception:
        return (
            _MemoryRevectorizationCoreDecision(
                state=_MemoryRevectorizationCoreDecisionState.UNAVAILABLE
            ),
            None,
        )


def _unresolved_failure_observation(
    *,
    record: MemoryRevectorizeJobAuthorizationRecord,
    unresolved_event: object | None,
) -> object | None:
    from branespace.kernel.domain.substrate.branes import RelationTargetType
    from branespace.kernel.domain.substrate.events import Event
    from branespace.kernel.domain.substrate.operational_failures import (
        FailureEvidence,
        FailureObservation,
    )

    try:
        evidence = (
            FailureEvidence(
                RelationTargetType.JOB,
                record.job_id,
                record.authorization_digest,
            ),
        )
        if type(unresolved_event) is Event:
            evidence += (
                FailureEvidence(
                    RelationTargetType.EVENT,
                    unresolved_event.id,
                    str(unresolved_event.sequence),
                ),
            )
        return FailureObservation(
            problem_key=f"memory_revectorization:{record.job_id}",
            plugin_id=record.provider_plugin_id,
            operation="memory.revectorize.v1",
            scope_id=record.job_id,
            diagnostic_code="outcome_unconfirmed",
            evidence=evidence,
            outcome="outcome_unknown",
        )
    except Exception:
        return None


def _publish_unresolved_observation(
    *,
    app_home: Path,
    storage_provider: ConversationStorageProvider,
    observation: object,
) -> None:
    from contextlib import suppress

    from branespace.app.services.operational_failures.memory_revectorization import (
        publish_memory_revectorization_unresolved_observation,
    )

    with suppress(Exception):
        publish_memory_revectorization_unresolved_observation(
            app_home=app_home,
            storage_provider=storage_provider,
            observation=observation,
        )


def _resolve_terminal_operational_failure(
    *,
    app_home: Path,
    storage_provider: ConversationStorageProvider,
    job_id: str,
) -> None:
    from contextlib import suppress

    from branespace.app.services.operational_failures.memory_revectorization import (
        resolve_memory_revectorization_failure_if_terminal,
    )

    with suppress(Exception):
        resolve_memory_revectorization_failure_if_terminal(
            app_home=app_home,
            storage_provider=storage_provider,
            job_id=job_id,
        )


def _reconcile_stale_operational_failures(
    *,
    storage_provider: ConversationStorageProvider,
) -> None:
    from contextlib import suppress

    from branespace.app.services.operational_failures.memory_revectorization import (
        reconcile_existing_memory_revectorization_failures,
    )

    with suppress(Exception):
        reconcile_existing_memory_revectorization_failures(
            storage_provider=storage_provider,
        )


def _decision_from_records(
    *,
    job: Job | None,
    record: MemoryRevectorizeJobAuthorizationRecord | None,
) -> _MemoryRevectorizationCoreDecision:
    if type(job) is not Job or type(record) is not MemoryRevectorizeJobAuthorizationRecord:
        return _MemoryRevectorizationCoreDecision(
            state=_MemoryRevectorizationCoreDecisionState.UNAVAILABLE
        )
    authorization_state = record.state
    if type(authorization_state) is not MemoryRevectorizeJobAuthorizationState:
        return _MemoryRevectorizationCoreDecision(
            state=_MemoryRevectorizationCoreDecisionState.UNAVAILABLE
        )
    lane = {
        MemoryRevectorizeJobAuthorizationState.ACTIVE: (
            _MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH
        ),
        MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED: (
            _MemoryRevectorizationJobAcquisitionLane.CANCEL_REQUESTED_RECONCILIATION
        ),
        MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED: (
            _MemoryRevectorizationJobAcquisitionLane.CUTOVER_RESERVED_RECONCILIATION
        ),
    }.get(authorization_state)
    if lane is not None:
        try:
            _revalidate_loaded_job_authorization(job=job, record=record, lane=lane)
        except Exception:
            return _MemoryRevectorizationCoreDecision(
                state=_MemoryRevectorizationCoreDecisionState.UNAVAILABLE
            )
        return _MemoryRevectorizationCoreDecision(
            state=_MemoryRevectorizationCoreDecisionState.LIVE,
            lane=lane,
        )
    if (
        authorization_state is MemoryRevectorizeJobAuthorizationState.INVALIDATED
        and _terminal_records_match(job=job, record=record)
    ):
        return _MemoryRevectorizationCoreDecision(
            state=_MemoryRevectorizationCoreDecisionState.TERMINAL,
            terminal_job_state=job.state,
        )
    return _MemoryRevectorizationCoreDecision(
        state=_MemoryRevectorizationCoreDecisionState.UNAVAILABLE
    )


def _terminal_records_match(
    *,
    job: Job,
    record: MemoryRevectorizeJobAuthorizationRecord,
) -> bool:
    try:
        metadata = MemoryRevectorizeJobMetadata.from_payload(job.payload)
        authorization = MemoryRevectorizeJobAuthorization.from_payload(record.authorization.payload)
    except Exception:
        return False
    if (
        job.job_type != MEMORY_REVECTORIZE_JOB_TYPE
        or job.state not in (JobState.COMPLETED, JobState.CANCELLED)
        or record.job_id != job.id
        or record.authorization_digest != authorization.digest
        or authorization.job_id != job.id
        or metadata.payload != job.payload
        or metadata.digest != authorization.payload["job_metadata_digest"]
        or record.acquisition_generation < 1
        or record.last_acquired_at is None
        or (
            job.state is JobState.CANCELLED
            and (record.cancel_requested_at is None or record.cutover_reserved_at is not None)
        )
        or (
            job.state is JobState.COMPLETED
            and (record.cutover_reserved_at is None or record.cancel_requested_at is not None)
        )
    ):
        return False
    return all(
        authorization.payload[field_name] == metadata.payload[field_name]
        for field_name in (
            "job_type",
            "provider",
            "memory_scope",
            "target_embedding",
            "desired_settings_revision",
            "binding",
            "authority_scope",
        )
    )


def _is_monotonic_lane_successor(
    current: _MemoryRevectorizationJobAcquisitionLane,
    candidate: object,
) -> bool:
    return (
        type(current) is _MemoryRevectorizationJobAcquisitionLane
        and type(candidate) is _MemoryRevectorizationJobAcquisitionLane
        and current is _MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH
        and candidate
        in (
            _MemoryRevectorizationJobAcquisitionLane.CANCEL_REQUESTED_RECONCILIATION,
            _MemoryRevectorizationJobAcquisitionLane.CUTOVER_RESERVED_RECONCILIATION,
        )
    )


def _lane_permits_terminal_state(
    lane: _MemoryRevectorizationJobAcquisitionLane,
    terminal_job_state: JobState | None,
) -> bool:
    return (
        type(lane) is _MemoryRevectorizationJobAcquisitionLane
        and type(terminal_job_state) is JobState
        and lane is _MemoryRevectorizationJobAcquisitionLane.CUTOVER_RESERVED_RECONCILIATION
        and terminal_job_state is JobState.COMPLETED
    ) or (
        type(lane) is _MemoryRevectorizationJobAcquisitionLane
        and type(terminal_job_state) is JobState
        and lane is _MemoryRevectorizationJobAcquisitionLane.CANCEL_REQUESTED_RECONCILIATION
        and terminal_job_state is JobState.CANCELLED
    )


def _require_driver_host(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
) -> tuple[Path, tuple[Path, ...]]:
    if not isinstance(app_home, Path) or isinstance(
        plugin_source_roots,
        str | bytes | Path,
    ):
        raise ValueError("Memory revectorization driver is unavailable.")
    try:
        home = resolve_home(app_home)
        roots = tuple(Path(root).expanduser() for root in plugin_source_roots)
    except Exception:
        raise ValueError("Memory revectorization driver is unavailable.") from None
    if type(
        mounted_runtime
    ) is not MountedPluginRuntime or not mounted_runtime._matches_host_identity(
        app_home=home,
        source_roots=roots,
    ):
        raise ValueError("Memory revectorization driver is unavailable.")
    return home, roots


def _require_job_id(value: object) -> str | None:
    if type(value) is not str or not value or value != value.strip():
        return None
    try:
        parsed = UUID(value)
    except ValueError, AttributeError, TypeError:
        return None
    return value if str(parsed) == value else None


def _drive_result(
    state: _MemoryRevectorizationJobDriveState,
    *,
    runner_attempt_count: int = 0,
) -> _MemoryRevectorizationJobDriveResult:
    return _MemoryRevectorizationJobDriveResult(
        state=state,
        runner_attempt_count=runner_attempt_count,
    )


def _terminal_drive_result(
    *,
    runner_attempt_count: int,
    terminal_job_state: JobState | None,
) -> _MemoryRevectorizationJobDriveResult:
    return _MemoryRevectorizationJobDriveResult(
        state=_MemoryRevectorizationJobDriveState.TERMINAL,
        runner_attempt_count=runner_attempt_count,
        terminal_job_state=terminal_job_state,
    )


def _unavailable_recovery_result() -> _MemoryRevectorizationStartupRecoveryResult:
    return _MemoryRevectorizationStartupRecoveryResult(
        state=_MemoryRevectorizationStartupRecoveryState.UNAVAILABLE,
        candidate_count=0,
        terminal_count=0,
        live_unavailable_count=0,
        unavailable_count=0,
        outcome_unknown_count=0,
    )


def _unavailable_discovery_result() -> _MemoryRevectorizationStartupDiscoveryResult:
    return _MemoryRevectorizationStartupDiscoveryResult(
        state=_MemoryRevectorizationStartupDiscoveryState.UNAVAILABLE,
        job_ids=(),
    )

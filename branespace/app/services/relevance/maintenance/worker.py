"""Bounded lifecycle worker for durable relevance projection maintenance."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass
from threading import Event, Lock, Thread, current_thread
from typing import Final

from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    RelevanceHostProjectionJobAuthorization,
    RelevanceHostProjectionJobMetadata,
    RelevanceHostProjectionOperationKind,
)
from branespace.kernel.domain.relevance.host_projection_maintenance_authority import (
    RelevanceHostProjectionMaintenanceAuthorityScope,
    relevance_host_projection_maintenance_grant,
)

from ..persistence.projections import projection_storage_snapshot
from ..runtime.worker_context import _validated_base_generation_handoff
from .contracts import RelevanceHostProjectionMaintenanceUnavailable

MIN_RELEVANCE_MAINTENANCE_POLL_SECONDS: Final = 0.01
MAX_RELEVANCE_MAINTENANCE_POLL_SECONDS: Final = 60.0
MAX_RELEVANCE_MAINTENANCE_ATTEMPTS_PER_CYCLE: Final = 32


class RelevanceMaintenanceWorkerUnavailable(RuntimeError):
    """Raised when the narrow background worker cannot be started or stopped."""


@dataclass(frozen=True, slots=True)
class RelevanceMaintenanceWorkerSnapshot:
    running: bool
    cycles_completed: int
    attempts_completed: int
    failures_observed: int


class RelevanceHostProjectionMaintenanceWorker:
    """Poll/wake one durable reconciler and run-once executor off the write path.

    ``reconcile`` only discovers/coalesces already-authorized projection Jobs.
    ``run_once`` performs at most one durable attempt and returns ``True`` when
    another immediately recoverable attempt may exist. Both callbacks execute
    on this worker's single owner thread; their durable stores provide restart
    recovery, while this object owns no canonical state.
    """

    def __init__(
        self,
        *,
        reconcile: Callable[[], None],
        run_once: Callable[[], bool],
        poll_interval_seconds: float = 5.0,
        max_attempts_per_cycle: int = 4,
        thread_name: str = "branespace-relevance-maintenance",
        local_changes=None,
    ) -> None:
        if (
            not callable(reconcile)
            or not callable(run_once)
            or type(poll_interval_seconds) not in {int, float}
            or isinstance(poll_interval_seconds, bool)
            or not MIN_RELEVANCE_MAINTENANCE_POLL_SECONDS
            <= float(poll_interval_seconds)
            <= MAX_RELEVANCE_MAINTENANCE_POLL_SECONDS
            or type(max_attempts_per_cycle) is not int
            or not 1 <= max_attempts_per_cycle <= MAX_RELEVANCE_MAINTENANCE_ATTEMPTS_PER_CYCLE
            or type(thread_name) is not str
            or not thread_name
            or thread_name != thread_name.strip()
        ):
            raise RelevanceMaintenanceWorkerUnavailable(
                "relevance maintenance worker configuration is unavailable."
            )
        self._reconcile = reconcile
        self._run_once = run_once
        self._poll_interval_seconds = float(poll_interval_seconds)
        self._max_attempts_per_cycle = max_attempts_per_cycle
        self._thread_name = thread_name
        self._lock = Lock()
        self._wake = Event()
        self._stop = Event()
        self._thread: Thread | None = None
        self._update_pause: object | None = None
        self._callback_active = False
        self._cycles_completed = 0
        self._attempts_completed = 0
        self._failures_observed = 0
        self._retry_on_reconciliation = False
        self._local_changes = local_changes
        self._subscriptions = (
            ()
            if local_changes is None
            else (
                local_changes.subscribe(self._committed_change),
                local_changes.subscribe_reconciliation(self._reconciled_change),
            )
        )

    def _committed_change(self):
        # This worker already drains its own committed progress. Waking on its
        # own bookkeeping would turn an idle cycle into a write/wake loop.
        if current_thread() is not self._thread:
            self.wake()

    def _reconciled_change(self, changed):
        if changed or self._retry_on_reconciliation:
            self.wake()

    def bind_work_observations(self, subscribe):
        """Use the server's one fresh work read instead of every raw commit."""
        with self._lock:
            if self._thread is not None or self._stop.is_set():
                raise RelevanceMaintenanceWorkerUnavailable(
                    "Work observations must bind before start."
                )
            for remove in self._subscriptions:
                remove()
            self._subscriptions = (subscribe(self._observed_work),)
            self._shared_work = True

    def _observed_work(self, changed, *, reconcile=False):
        if changed or reconcile and self._retry_on_reconciliation:
            self.wake()

    def start(self) -> None:
        with self._lock:
            if self._stop.is_set():
                raise RelevanceMaintenanceWorkerUnavailable(
                    "a stopped relevance maintenance worker cannot be restarted."
                )
            if self._thread is not None:
                if self._thread.is_alive():
                    return
                raise RelevanceMaintenanceWorkerUnavailable(
                    "a stopped relevance maintenance worker cannot be restarted."
                )
            thread = Thread(
                target=self._run,
                name=self._thread_name,
                daemon=True,
            )
            self._thread = thread
            thread.start()

    def wake(self) -> None:
        """Request prompt reconciliation without waiting for projection work."""

        self._wake.set()

    def pause_for_update(self) -> object:
        """Fence new background callbacks without interrupting admitted work.

        The opaque handle owns this worker's pause only. It does not establish
        instance-wide update readiness or cover direct maintenance commands.
        """

        with self._lock:
            self._require_update_owner()
            if self._update_pause is not None:
                raise RelevanceMaintenanceWorkerUnavailable(
                    "relevance maintenance already has an update pause."
                )
            self._update_pause = hold = object()
        self._wake.set()
        return hold

    def update_pause_settled(self, hold: object) -> bool:
        with self._lock:
            self._require_update_pause(hold)
            return not self._callback_active

    def resume_after_update(self, hold: object) -> None:
        """Release the exact pause after a postponed update; never restart."""

        with self._lock:
            self._require_update_pause(hold)
            self._update_pause = None
        self._wake.set()

    def _require_update_owner(self) -> None:
        # All callers hold the admission lock. Shutdown always wins over pause.
        if self._stop.is_set() or (self._thread is not None and not self._thread.is_alive()):
            raise RelevanceMaintenanceWorkerUnavailable(
                "relevance maintenance update owner is unavailable."
            )

    def _require_update_pause(self, hold: object) -> None:
        self._require_update_owner()
        if hold is None or hold is not self._update_pause:
            raise RelevanceMaintenanceWorkerUnavailable(
                "relevance maintenance update pause is unavailable."
            )

    def begin_shutdown(self) -> None:
        """Fence subsequent callbacks without interrupting an admitted attempt."""

        with self._lock:
            self._stop.set()
        for remove in self._subscriptions:
            remove()
        self._subscriptions = ()
        self._wake.set()

    def stop(self, *, timeout_seconds: float | None = 5.0) -> None:
        """Join the owner; ``None`` waits for actual callback settlement.

        A join timeout is not a provider execution deadline: it cannot cancel
        an in-flight synchronous call or prove that unloading is safe.
        """

        if timeout_seconds is not None and (
            type(timeout_seconds) not in {int, float}
            or isinstance(timeout_seconds, bool)
            or not 0 < float(timeout_seconds) <= 60.0
        ):
            raise RelevanceMaintenanceWorkerUnavailable(
                "relevance maintenance worker stop timeout is unavailable."
            )
        self.begin_shutdown()
        with self._lock:
            thread = self._thread
        if thread is None:
            return
        thread.join(None if timeout_seconds is None else float(timeout_seconds))
        if thread.is_alive():
            raise RelevanceMaintenanceWorkerUnavailable(
                "relevance maintenance worker did not stop before its deadline."
            )

    @property
    def snapshot(self) -> RelevanceMaintenanceWorkerSnapshot:
        with self._lock:
            thread = self._thread
            return RelevanceMaintenanceWorkerSnapshot(
                running=thread is not None and thread.is_alive(),
                cycles_completed=self._cycles_completed,
                attempts_completed=self._attempts_completed,
                failures_observed=self._failures_observed,
            )

    def _run(self) -> None:
        while not self._stop.is_set():
            self._wake.clear()
            progressing = self._cycle()
            if self._stop.is_set():
                return
            # A bounded burst yields to other work, but completed transitions
            # need no idle polling delay before their next durable unit.
            self._wake.wait(
                MIN_RELEVANCE_MAINTENANCE_POLL_SECONDS
                if progressing
                else self._poll_interval_seconds
                if self._local_changes is None and not getattr(self, "_shared_work", False)
                else None
            )

    def _cycle(self) -> bool:
        self._retry_on_reconciliation = False
        try:
            admitted, _ = self._callback(self._reconcile)
            if not admitted:
                return False
        except Exception:
            self._retry_on_reconciliation = True
            with self._lock:
                self._failures_observed += 1
                self._cycles_completed += 1
            return False

        attempts = 0
        more_work = False
        try:
            while attempts < self._max_attempts_per_cycle:
                admitted, more_work = self._callback(self._run_once)
                if not admitted:
                    break
                if type(more_work) is not bool:
                    raise RelevanceMaintenanceWorkerUnavailable(
                        "relevance maintenance run-once result is unavailable."
                    )
                attempts += 1
                if not more_work:
                    break
        except Exception:
            self._retry_on_reconciliation = True
            more_work = False
            with self._lock:
                self._failures_observed += 1
        finally:
            with self._lock:
                self._attempts_completed += attempts
                self._cycles_completed += 1
        return attempts == self._max_attempts_per_cycle and more_work

    def _callback[T](self, callback: Callable[[], T]) -> tuple[bool, T | None]:
        # Admission and update/shutdown fences share a lock. Provider work runs
        # outside it so acquiring a pause cannot wait on a slow provider.
        with self._lock:
            if self._stop.is_set() or self._update_pause is not None:
                return False, None
            self._callback_active = True
        try:
            return True, callback()
        finally:
            with self._lock:
                self._callback_active = False


__all__ = (
    "MAX_RELEVANCE_MAINTENANCE_ATTEMPTS_PER_CYCLE",
    "MAX_RELEVANCE_MAINTENANCE_POLL_SECONDS",
    "MIN_RELEVANCE_MAINTENANCE_POLL_SECONDS",
    "RelevanceHostProjectionMaintenanceWorker",
    "RelevanceMaintenanceWorkerSnapshot",
    "RelevanceMaintenanceWorkerUnavailable",
)


def _base_generation_handoff(*, record, prepared, operation, phase, storage, selected=None):
    """Reconstruct prior custody; the historical grant supplies facts, never authority."""
    base = record.base_generation
    if (
        operation.operation_kind is not RelevanceHostProjectionOperationKind.SEED
        or base is None
        or base.maintenance_route_digest == record.maintenance_route_digest
    ):
        return None
    with (
        projection_storage_snapshot(storage=storage) if selected is None else nullcontext(selected)
    ) as session:
        store = session.projections
        previous = store.get(base.job_id)
        job = session.runtime.get_job(base.job_id)
        if (
            previous is None
            or previous.as_promoted_base_generation() != base
            or store.get_promoted_for_route(base.maintenance_route_digest) != previous
            or job is None
            or job.job_type != RELEVANCE_HOST_PROJECTION_JOB_TYPE
            or RelevanceHostProjectionJobAuthorization.from_metadata(
                job_id=job.id, metadata=RelevanceHostProjectionJobMetadata.from_payload(job.payload)
            )
            != previous.authorization
        ):
            raise RelevanceHostProjectionMaintenanceUnavailable("base-generation custody changed")
        digest = previous.authorization.payload["maintenance_authority_scope_digest"]
        grant = relevance_host_projection_maintenance_grant(authority_scope_digest=digest)
        retained, _revision = session.grants.get_current_with_event_revision(
            caller_plugin_id=grant.caller_plugin_id,
            capability_name=grant.capability_name,
            risk_class=grant.risk_class,
            authority_scope_schema_id=grant.authority_scope_schema_id,
            authority_scope_digest=digest,
        )
        if retained is None:
            raise RelevanceHostProjectionMaintenanceUnavailable("base-generation scope unavailable")
        scope = RelevanceHostProjectionMaintenanceAuthorityScope.from_payload(
            retained.authority_scope
        )
        if (
            scope.digest != digest
            or scope.payload != retained.authority_scope
            or scope.facet_set != previous.facet_set
            or scope.embedding_vector_space_digest
            != previous.ranking_descriptor.vector_space_digest
            or any(
                getattr(scope, name) != previous.authorization.payload[name]
                for name in (
                    "operation_route_digest",
                    "source_authority_id",
                    "source_corpus_id",
                    "privacy_scope_digest",
                    "tenant_scope_digest",
                    "source_plugin_id",
                    "provider_id",
                    "provider_plugin_id",
                    "provider_runtime_artifact_digest",
                    "embedding_target_digest",
                    "embedding_binding_digest",
                )
            )
            or scope.embedding_vector_space_digest != record.ranking_descriptor.vector_space_digest
            or any(
                getattr(scope, name) != record.authorization.payload[name]
                for name in (
                    "source_authority_id",
                    "source_corpus_id",
                    "source_plugin_id",
                    "provider_id",
                    "provider_plugin_id",
                )
            )
        ):
            raise RelevanceHostProjectionMaintenanceUnavailable("base-generation scope changed")
        if phase == "execute":
            plan = prepared.provider_plan
            proof = plan.promoted_source_compatibility
            if (
                plan.compatible_promoted_generation != base
                or proof is None
                or proof.previous_scope != scope
                or not proof.matches(
                    sealed_route=prepared.sealed_route,
                    source_coordinate=prepared.source_coordinate,
                    promoted_record=previous,
                )
            ):
                raise RelevanceHostProjectionMaintenanceUnavailable(
                    "base-generation source proof changed"
                )
        return _validated_base_generation_handoff(
            {
                "base_generation_digest": base.digest,
                **{
                    name: getattr(scope, name)
                    for name in (
                        "authority_binding_digest",
                        "privacy_scope_digest",
                        "tenant_scope_digest",
                        "provider_runtime_artifact_digest",
                    )
                },
            },
            base_generation=base,
            operation_kind="seed",
        )

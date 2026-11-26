"""One bounded host clock, independent of browser tabs and plugin-owned timers."""

import time
from concurrent.futures import Future, ThreadPoolExecutor, wait
from threading import Event, RLock, Thread

from branespace.app.services.agents.scheduling.planner import CalendarPlanner
from branespace.app.services.agents.scheduling.service import ScheduledTasks
from branespace.kernel.domain.agents.scheduling.records import ScheduleConflict

from .execution import ScheduledExecution


class AppSchedulerEndpoint:
    def __init__(self, *, home, roots, mounted, sessions, tools, routing, work_poll=None):
        self.home, self.sessions, self.tools, self.routing = home, sessions, tools, routing
        self.planner = CalendarPlanner(
            home=home,
            roots=roots,
            mounted=mounted,
            storage_provider=sessions._service._execution.provider,
        )
        self.service = ScheduledTasks(home, self.planner, execution=sessions._service._execution)
        self._work_poll = work_poll
        self._stop, self._lock = Event(), RLock()
        self._submission_shutdown = Future()
        self._thread = None
        self._starting = False
        self._tick_active = False
        self._update_pause = None
        self._missed_pending = False
        self._executions, self._futures = {}, {}
        self._executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="scheduled-task")
        self._error = None
        self.tools.scheduled_owners = self.owners

    def require_surface(self, **surface):
        return self.tools.require_surface(**surface)

    def snapshot(self):
        with self._lock:
            error = self._error
        return dict(tasks=self.service.snapshot(), providers=self.planner.providers(), error=error)

    def save(self, **command):
        self.service.save(**command)
        return self.snapshot()

    def control(self, **command):
        self.service.control(**command)
        return self.snapshot()

    def claim_presentation(self, *, session_id, turn_id):
        with self._lock:
            executions = tuple(self._executions.values())
        for execution in executions:
            if execution.occurrence.session_id == session_id:
                try:
                    return execution.claim_presentation(session_id, turn_id)
                except ScheduleConflict:
                    continue
        raise ScheduleConflict("This scheduled presentation is unavailable.")

    def owners(self):
        with self._lock:
            executions = tuple(self._executions.values())
        return tuple(owner for execution in executions for owner in execution.owners())

    def start(self):
        with self._lock:
            if self._thread is not None or self._starting or self._stop.is_set():
                raise RuntimeError("Scheduler is already started or closed.")
            if self._update_pause is not None:
                raise RuntimeError("Scheduler has an update pause.")
            self._starting = True
        try:
            self.service.reconcile()
            self.service.recover()
            with self._lock:
                if self._stop.is_set():
                    raise RuntimeError("Scheduler closed during startup.")
                self._thread = Thread(target=self._run, name="schedule-clock", daemon=True)
                self._thread.start()
        finally:
            with self._lock:
                self._starting = False

    def pause_for_update(self):
        """Pause new clock admission; continue settling already claimed work.

        This handle covers this scheduler's background work only. HTTP intake,
        other execution owners and instance-wide update custody are separate.
        """
        with self._lock:
            self._require_update_owner()
            if self._update_pause is not None:
                raise RuntimeError("Scheduler already has an update pause.")
            self._update_pause = hold = object()
            return hold

    def update_pause_settled(self, hold):
        with self._lock:
            self._require_update_pause(hold)
            return not (self._starting or self._tick_active or self._executions or self._futures)

    def resume_after_update(self, hold):
        """Release only this pause, without recovering or replaying occurrences."""
        with self._lock:
            self._require_update_pause(hold)
            self._update_pause = None

    def _require_update_owner(self):
        # Called with the admission lock held; shutdown is irreversible.
        if self._stop.is_set() or (self._thread is not None and not self._thread.is_alive()):
            raise RuntimeError("Scheduler update owner is unavailable.")

    def _require_update_pause(self, hold):
        self._require_update_owner()
        if hold is None or hold is not self._update_pause:
            raise RuntimeError("Scheduler update pause is unavailable.")

    def _run(self):
        previous = time.time()
        while not self._stop.wait(1):
            now = time.time()
            try:
                # Wall time detects suspension on systems whose monotonic clock
                # excludes sleep. Backward jumps also discard stale due work.
                if self.tick(advance_missed=not 0 <= now - previous <= 15):
                    with self._lock:
                        self._error = None
            except Exception:
                with self._lock:
                    self._error = "Scheduling needs attention. Review active tasks."
            previous = now

    def tick(self, *, advance_missed=False):
        with self._lock:
            if self._stop.is_set():
                return False
            self._missed_pending |= advance_missed
            if self._starting or self._tick_active:
                return False
            if self._update_pause is not None and not (self._executions or self._futures):
                return False
            self._tick_active = True
        try:
            self._tick()
            return True
        finally:
            with self._lock:
                self._tick_active = False

    def _tick(self):
        if self._idle_work_absent():
            return
        with self._lock:
            futures, executions = tuple(self._futures.items()), tuple(self._executions.items())
        for identity, future in futures:
            if future.done():
                try:
                    future.result()
                except Exception:
                    self.service.fail(identity)
                with self._lock:
                    self._futures.pop(identity, None)
        for identity, execution in executions:
            if identity not in self._futures:
                try:
                    execution.poll()
                except Exception:
                    self.service.fail(identity)
        self.service.reconcile()
        for identity, execution in executions:
            with self.service.transaction(readonly=True) as store:
                record = store.occurrence(identity)
            if record.state not in {"claimed", "running"} and identity not in self._futures:
                execution.close()
                with self._lock:
                    self._executions.pop(identity, None)
        with self._lock:
            if self._stop.is_set() or self._update_pause is not None:
                return
            advance_missed, self._missed_pending = self._missed_pending, False
        if advance_missed:
            try:
                self.service.advance_missed()
            except BaseException:
                with self._lock:
                    self._missed_pending = True
                raise
        with self._lock:
            if self._stop.is_set() or self._update_pause is not None:
                return
            # This is claim admission. A later pause waits for this bounded
            # batch and its executions; it must not cancel an accepted claim.
            # Provider/database calls stay outside the lock.
            capacity = 4 - len(self._executions)
        for occurrence in self.service.claim_due(maximum=capacity):
            try:
                if self._stop.is_set():
                    raise ScheduleConflict("Core is stopping.")
                execution = ScheduledExecution(self, occurrence)
                with self._lock:
                    self._executions[occurrence.occurrence_id] = execution
                    self._futures[occurrence.occurrence_id] = self._executor.submit(
                        execution.dispatch
                    )
            except Exception:
                self.service.fail(occurrence.occurrence_id)

    def _idle_work_absent(self):
        with self._lock:
            if self._executions or self._futures:
                return False
            missed, self._missed_pending = self._missed_pending, False
            if missed and self._work_poll is not None:
                # The shared observation may precede this clock jump. Preserve
                # missed-work reconciliation instead of accepting its idle hint.
                self._missed_pending = True
                return False
        try:
            available = (
                self.service.work_availability()
                if self._work_poll is None
                else self._work_poll.read().schedules
            )
        except BaseException:
            with self._lock:
                self._missed_pending |= missed
            raise
        if available.due or available.active:
            with self._lock:
                self._missed_pending |= missed
            return False
        # Consume only the jump observed before the query. A jump arriving
        # during this observation must remain pending for the next tick.
        return True

    def begin_shutdown(self):
        with self._lock:
            self._stop.set()
            if not self._submission_shutdown.done():
                self._submission_shutdown.set_result(None)

    def stop(self):
        self.begin_shutdown()
        if self._thread is not None:
            self._thread.join(5)
            if self._thread.is_alive():
                raise RuntimeError("Scheduler clock did not stop.")
        with self._lock:
            executions = tuple(self._executions.values())
        for execution in executions:
            execution.close()
        with self._lock:
            futures = tuple(self._futures.values())
        _, unfinished = wait(futures, timeout=5)
        self._executor.shutdown(wait=False, cancel_futures=True)
        if unfinished:
            raise RuntimeError("Scheduled admission has not settled.")
        for execution in executions:
            self.service.fail(execution.occurrence.occurrence_id, "Core stopped during this run.")
        with self._lock:
            self._executions.clear()
            self._futures.clear()

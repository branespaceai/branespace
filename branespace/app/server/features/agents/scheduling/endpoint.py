"""One bounded host clock, independent of browser tabs and plugin-owned timers."""

import time
from concurrent.futures import ThreadPoolExecutor, wait
from threading import Event, RLock, Thread

from branespace.app.services.agents.scheduling.planner import CalendarPlanner
from branespace.app.services.agents.scheduling.service import ScheduledTasks
from branespace.kernel.domain.agents.scheduling.records import ScheduleConflict

from .execution import ScheduledExecution


class AppSchedulerEndpoint:
    def __init__(self, *, home, roots, mounted, sessions, tools, routing):
        self.home, self.sessions, self.tools, self.routing = home, sessions, tools, routing
        self.planner = CalendarPlanner(
            home=home,
            roots=roots,
            mounted=mounted,
            storage_provider=sessions._service._execution.provider,
        )
        self.service = ScheduledTasks(home, self.planner, execution=sessions._service._execution)
        self._stop, self._lock = Event(), RLock()
        self._thread = None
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
        if self._thread is not None or self._stop.is_set():
            raise RuntimeError("Scheduler is already started or closed.")
        self.service.reconcile()
        self.service.recover()
        self._thread = Thread(target=self._run, name="schedule-clock", daemon=True)
        self._thread.start()

    def _run(self):
        previous = time.time()
        while not self._stop.wait(1):
            now = time.time()
            try:
                # Wall time detects suspension on systems whose monotonic clock
                # excludes sleep. Backward jumps also discard stale due work.
                if not 0 <= now - previous <= 15:
                    self.service.advance_missed()
                self.tick()
                with self._lock:
                    self._error = None
            except Exception:
                with self._lock:
                    self._error = "Scheduling needs attention. Review active tasks."
            previous = now

    def tick(self):
        if self._stop.is_set():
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
            with self.service.transaction() as store:
                record = store.occurrence(identity)
            if record.state not in {"claimed", "running"} and identity not in self._futures:
                execution.close()
                with self._lock:
                    self._executions.pop(identity, None)
        with self._lock:
            capacity = 4 - len(self._executions)
        if self._stop.is_set():
            return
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

    def begin_shutdown(self):
        self._stop.set()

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

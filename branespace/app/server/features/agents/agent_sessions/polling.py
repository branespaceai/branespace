"""One selected-storage observation clock for the server's three Agent consumers.

Subscribers receive each observation at most once. A hint only skips an idle
scan; work selection and every authority check stay in the existing consumers.
There is no database lease or permission decision in the published value.
"""

from datetime import UTC, datetime
from threading import Condition, Event, Thread

from branespace.kernel.domain.agents.scheduling.contract import timestamp
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import AgentWorkAvailability


class AgentWorkPolling:
    def __init__(self, provider):
        self._provider = provider
        self._condition, self._stop = Condition(), Event()
        self._thread = None
        self._sequence = 0
        self._value = None
        self._observing = False
        self._hold = None

    def subscribe(self):
        return _Subscription(self)

    def start(self):
        with self._condition:
            if self._thread is not None or self._stop.is_set() or self._hold is not None:
                raise RuntimeError("Agent polling is already started, paused, or closed.")
            self._thread = Thread(target=self._run, name="agent-work-poll", daemon=True)
            self._thread.start()

    def _run(self):
        try:
            while not self._stop.is_set():
                self._observe()
                self._stop.wait(0.5)
        finally:
            with self._condition:
                self._stop.set()
                self._publish(None)

    def _observe(self):
        with self._condition:
            if self._stop.is_set() or self._hold is not None:
                return
            self._observing = True
        value = None
        try:
            value = self._provider.agent_work_availability(due_at=timestamp(datetime.now(UTC)))
            if type(value) is not AgentWorkAvailability:
                value = None
        except Exception:
            # Failed observation wakes consumers with failure, never with an
            # old negative hint. Their ordinary error/settlement handling owns it.
            pass
        finally:
            with self._condition:
                self._observing = False
                self._publish(value if self._hold is None and not self._stop.is_set() else None)

    def _publish(self, value):
        self._value = value
        self._sequence += 1
        self._condition.notify_all()

    def pause_for_update(self):
        with self._condition:
            if self._stop.is_set() or self._hold is not None:
                raise RuntimeError("Agent polling update pause is unavailable.")
            self._hold = hold = object()
            self._publish(None)
            return hold

    def _require_hold(self, hold):
        if self._stop.is_set() or hold is None or hold is not self._hold:
            raise RuntimeError("Agent polling update pause is unavailable.")

    def update_pause_settled(self, hold):
        with self._condition:
            self._require_hold(hold)
            return not self._observing

    def resume_after_update(self, hold):
        with self._condition:
            self._require_hold(hold)
            self._hold = None

    def stop(self):
        with self._condition:
            self._stop.set()
            self._publish(None)
        if self._thread is not None:
            self._thread.join(5)
            if self._thread.is_alive():
                raise RuntimeError("Agent polling has not released storage custody.")


class _Subscription:
    def __init__(self, owner):
        self._owner, self._sequence = owner, 0

    def read(self):
        owner = self._owner
        with owner._condition:
            owner._condition.wait_for(lambda: owner._sequence != self._sequence
                or owner._stop.is_set() or owner._hold is not None)
            self._sequence = owner._sequence
            value = owner._value
            if value is None or owner._stop.is_set() or owner._hold is not None:
                raise CoreStorageUnavailable("Agent work observation is unavailable.")
            return value

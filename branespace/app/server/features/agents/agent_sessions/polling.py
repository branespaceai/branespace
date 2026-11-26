"""One selected-storage observation clock for the server's three Agent consumers.

Subscribers receive each observation at most once. A hint only skips an idle
scan; work selection and every authority check stay in the existing consumers.
There is no database lease or permission decision in the published value.
"""

from contextlib import suppress
from datetime import UTC, datetime
from threading import Condition, Event, Lock, Thread
from time import monotonic

from branespace.kernel.domain.agents.scheduling.contract import timestamp, utc_time
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import AgentWorkAvailability


class AgentWorkPolling:
    def __init__(self, provider):
        self._provider = provider
        self._condition, self._stop = Condition(), Event()
        self._thread = None
        self._sequence = 0
        self._pending_sequence = 0
        self._queued_sequence = 0
        self._reconciliation = 0
        self._value = None
        self._relevance_listeners = set()
        self._observing = False
        self._fresh_on_resume = False
        self._hold = None
        self._wake = Event()
        self._changes = provider.local_changes if hasattr(type(provider), "local_changes") else None
        self._unsubscribe = (
            None
            if self._changes is None
            else getattr(self._changes, "subscribe_agent_work", self._changes.subscribe)(
                self._wake.set
            )
        )

    def subscribe(self, kind="all"):
        if kind not in {"all", "pending", "queued"}:
            raise ValueError("Unknown work observation consumer.")
        return _Subscription(self, kind)

    def subscribe_relevance(self, callback):
        with self._condition:
            self._relevance_listeners.add(callback)

        def remove():
            with self._condition:
                self._relevance_listeners.discard(callback)

        return remove

    def start(self):
        with self._condition:
            if self._thread is not None or self._stop.is_set() or self._hold is not None:
                raise RuntimeError("Agent polling is already started, paused, or closed.")
            self._thread = Thread(target=self._run, name="agent-work-poll", daemon=True)
            self._thread.start()

    def _run(self):
        reconciliation_at = 0.0
        try:
            while not self._stop.is_set():
                # Clear before reading: a commit during the read must cause a
                # further observation, including one that races its cleanup.
                self._wake.clear()
                reconcile = monotonic() >= reconciliation_at
                if reconcile:
                    reconciliation_at = monotonic() + 10.0
                if not self._observe(reconcile=reconcile):
                    # A consumed commit signal must survive one transient read
                    # failure. Retry once, then keep the normal reconciliation
                    # bound during a persistent outage; never busy-poll it.
                    if self._stop.wait(0.1):
                        break
                    self._observe(reconcile=reconcile)
                self._wake.wait(self._delay(reconciliation_at))
        finally:
            with self._condition:
                self._stop.set()
                self._publish(None)

    def _delay(self, reconciliation_at):
        delay = max(0.0, reconciliation_at - monotonic())
        with self._condition:
            value = self._value
        if value is not None and value.next_due_at is not None:
            due = (utc_time(value.next_due_at) - datetime.now(UTC)).total_seconds()
            if due > 0:
                delay = min(delay, due)
        return delay

    def _observe(self, *, reconcile=False):
        with self._condition:
            if self._stop.is_set() or self._hold is not None:
                return True
            if self._fresh_on_resume:
                reconcile, self._fresh_on_resume = True, False
            self._observing = True
        value = None
        try:
            take = getattr(type(self._changes), "take_committed_agent_work", None)
            if take is not None and not reconcile:
                value = take(self._changes, self._provider)
            if value is None:
                value = self._provider.agent_work_availability(due_at=timestamp(datetime.now(UTC)))
            if type(value) is not AgentWorkAvailability:
                value = None
        except Exception:
            # Failed observation wakes consumers with failure, never with an
            # old negative hint. Their ordinary error/settlement handling owns it.
            pass
        finally:
            changed = False
            if reconcile and self._changes is not None:
                changed = self._changes.reconcile(None if value is None else value.change_clock)
            with self._condition:
                self._observing = False
                value = value if self._hold is None and not self._stop.is_set() else None
                previous = self._value
                wake_relevance = (
                    value is None
                    or previous is None
                    or value.relevance_revision is None
                    or value.relevance_revision != previous.relevance_revision
                    or reconcile
                    and (changed or self._changes is None)
                )
                callbacks = tuple(self._relevance_listeners)
                self._publish(value, force=reconcile)
            for callback in callbacks:
                with suppress(Exception):
                    callback(wake_relevance, reconcile=reconcile)
        return value is not None

    def _publish(self, value, *, force=False):
        previous = self._value
        if force or value is None:
            self._reconciliation += 1
        if (
            force
            or value is None
            or previous is None
            or value.pending_revision is None
            or value.pending_revision != previous.pending_revision
            or value.pending_inputs != previous.pending_inputs
        ):
            self._pending_sequence += 1
        if (
            force
            or value is None
            or previous is None
            or value.queued_revision is None
            or value.queued_revision != previous.queued_revision
            or value.queued_turns != previous.queued_turns
        ):
            self._queued_sequence += 1
        self._value = value
        self._sequence += 1
        self._condition.notify_all()

    def pause_for_update(self):
        with self._condition:
            if self._stop.is_set() or self._hold is not None:
                raise RuntimeError("Agent polling update pause is unavailable.")
            self._hold = hold = object()
            self._publish(None)
            self._wake.set()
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
            self._fresh_on_resume = True
            self._wake.set()

    def stop(self):
        with self._condition:
            self._stop.set()
            self._publish(None)
            self._wake.set()
        if self._thread is not None:
            self._thread.join(5)
            if self._thread.is_alive():
                raise RuntimeError("Agent polling has not released storage custody.")
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None


class _Subscription:
    def __init__(self, owner, kind):
        self._owner, self._kind, self._sequence = owner, kind, 0
        self._interrupted = False
        self._drained = None
        self._last_reconciliation = None
        self._incremental = None

    def acknowledge_queued(self, accepted_sequence):
        """The FIFO writer claimed this acceptance and found no second eligible turn."""
        if self._kind == "queued" and type(accepted_sequence) is int:
            with self._owner._condition:
                self._drained = accepted_sequence, self._owner._reconciliation

    def acknowledge_pending(self, observed):
        """The writer settled or claimed this revision's sole candidate conversation."""
        if (
            self._kind == "pending"
            and type(observed) is AgentWorkAvailability
            and observed.pending_inputs
            and observed.pending_session is not None
            and observed.pending_revision is not None
        ):
            with self._owner._condition:
                self._drained = (
                    observed.pending_revision,
                    self._last_reconciliation,
                    observed.pending_session,
                )

    def _consume_drained(self):
        owner, value = self._owner, self._owner._value
        if self._drained is None or self._interrupted or value is None:
            return False
        if self._kind == "pending":
            matches = value.pending_inputs and self._drained == (
                value.pending_revision,
                owner._reconciliation,
                value.pending_session,
            )
        else:
            matches = value.queued_turns and self._drained == (
                value.queued_revision,
                owner._reconciliation,
            )
        if matches:
            self._sequence = self._current_sequence()
            return True
        return False

    def wake(self):
        """Release this consumer for local custody work, without inventing facts."""
        with self._owner._condition:
            self._interrupted = True
            self._owner._condition.notify_all()

    def _current_sequence(self):
        if self._kind == "pending":
            return self._owner._pending_sequence
        if self._kind == "queued":
            return self._owner._queued_sequence
        return self._owner._sequence

    def read(self):
        owner = self._owner
        with owner._condition:
            while True:
                owner._condition.wait_for(
                    lambda: (
                        self._current_sequence() != self._sequence
                        or self._interrupted
                        or owner._stop.is_set()
                        or owner._hold is not None
                    )
                )
                if not self._consume_drained():
                    return self._consume()

    def read_nowait(self):
        """Coalesce only an already published hint before an explicit command scan."""
        owner = self._owner
        with owner._condition:
            if self._consume_drained():
                return None
            if (
                not owner._stop.is_set()
                and owner._hold is None
                and (
                    self._current_sequence() == self._sequence
                    and not self._interrupted
                    or owner._sequence == 0
                )
            ):
                return None
            return self._consume()

    def incremental_pending_session(self, observation):
        """One conversation selected by both inventories since our last full reconciliation."""
        with self._owner._condition:
            if (
                self._kind == "pending"
                and self._incremental is observation
                and observation is not None
                and self._last_reconciliation == self._owner._reconciliation
            ):
                return observation.pending_session
            return None

    def _consume(self):
        # Both callers hold the observation condition. A publication after this
        # exact sequence remains unread, including a commit racing the scan.
        owner = self._owner
        interrupted, self._interrupted = self._interrupted, False
        changed = self._sequence != self._current_sequence()
        self._sequence = self._current_sequence()
        value = owner._value
        self._incremental = (
            value if changed and self._last_reconciliation == owner._reconciliation else None
        )
        self._last_reconciliation = owner._reconciliation
        if value is None or owner._stop.is_set() or owner._hold is not None:
            raise CoreStorageUnavailable("Agent work observation is unavailable.")
        if interrupted and (not changed or self._kind == "pending" and self._consume_drained()):
            return None
        return value


class _QueuedTurnOffers:
    """Coalesce committed local offers while the FIFO consumer is asleep or claiming."""

    def __init__(self):
        self._lock = Lock()
        self._pending = {}
        self._claimed = {}

    def offer(self, turn_id, wake):
        with self._lock:
            if turn_id in self._claimed or turn_id in self._pending:
                return
            # An offer only requests a FIFO scan. One remaining offer suffices
            # even after a burst, since the writer returns the remaining backlog.
            if len(self._pending) >= 128:
                self._pending.pop(next(iter(self._pending)))
            self._pending[turn_id] = None
            wake()

    def take(self):
        with self._lock:
            offered = bool(self._pending)
            self._pending.clear()
            return offered

    def claimed(self, turn_id):
        with self._lock:
            self._pending.pop(turn_id, None)
            self._claimed[turn_id] = None
            if len(self._claimed) > 128:
                self._claimed.pop(next(iter(self._claimed)))

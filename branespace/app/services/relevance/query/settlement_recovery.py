"""Bounded custody of local receipt writes for observed query outcomes."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from threading import Event, Lock, Thread, current_thread
from time import monotonic


class QuerySettlementRecoveryUnavailable(RuntimeError):
    """Receipt custody cannot admit or stop bounded local settlement work."""


@dataclass(slots=True, eq=False)
class _Settlement:
    callback: Callable[[], bool] | None = None
    claimed: bool = False


class QuerySettlementRecovery:
    """Retain the first exact persistence continuation, never a provider request.

    A slot is reserved before durable operation creation and kept until its
    receipt is durable. Entries are not evicted. Claimed or retained receipts
    withhold complete reporting; exact durable operation identity supports
    conservative reconciliation after restart. Historical anonymous markers
    remain independent negative evidence outside this owner's custody.
    """

    def __init__(
        self,
        *,
        capacity: int = 256,
        max_batch: int = 4,
        poll_interval_seconds: float = 1.0,
        reconcile: Callable[[], bool] | None = None,
    ) -> None:
        if (
            type(capacity) is not int
            or capacity < 1
            or type(max_batch) is not int
            or max_batch < 1
            or type(poll_interval_seconds) not in (float, int)
            or not math.isfinite(poll_interval_seconds)
            or not 0 < poll_interval_seconds <= 60
            or (reconcile is not None and not callable(reconcile))
        ):
            raise QuerySettlementRecoveryUnavailable(
                "Query receipt worker configuration is invalid."
            )
        self._capacity = capacity
        self._max_batch = min(capacity, max_batch)
        self._poll_interval = float(poll_interval_seconds)
        self._lock = Lock()
        self._entries: dict[str, _Settlement] = {}
        self._draining = False
        self._closed = False
        self._update_hold: object | None = None
        self._reporting_revision = 0
        self._wake = Event()
        self._stop = Event()
        self._idle = Event()
        self._idle.set()
        self._thread: Thread | None = None
        self._reconcile = reconcile

    def pause_for_update(self) -> object:
        """Refuse new operations while existing local receipt work keeps settling."""
        with self._lock:
            self._require_update_owner()
            if self._update_hold is not None:
                raise QuerySettlementRecoveryUnavailable("Query receipt custody is paused.")
            self._update_hold = hold = object()
        self._wake.set()
        return hold

    def update_pause_settled(self, hold: object) -> bool:
        with self._lock:
            self._require_update_hold(hold)
            return not self._entries and not self._draining and self._reconcile is None

    def resume_after_update(self, hold: object) -> None:
        with self._lock:
            self._require_update_hold(hold)
            self._update_hold = None
        self._wake.set()

    def _require_update_owner(self) -> None:
        # All callers hold _lock. A dead or stopped owner cannot prove settlement.
        if self._closed or (self._thread is not None and not self._thread.is_alive()):
            raise QuerySettlementRecoveryUnavailable("Query receipt update pause is unavailable.")

    def _require_update_hold(self, hold: object) -> None:
        self._require_update_owner()
        if hold is None or hold is not self._update_hold:
            raise QuerySettlementRecoveryUnavailable("Query receipt update pause is unavailable.")

    @contextmanager
    def reserve(self, operation_id: str) -> Iterator[None]:
        """Reserve receipt capacity before creating or dispatching an operation."""
        with self._lock:
            if (
                self._closed
                or self._update_hold is not None
                or type(operation_id) is not str
                or not operation_id
                or operation_id in self._entries
                or len(self._entries) >= self._capacity
            ):
                raise QuerySettlementRecoveryUnavailable("Query receipt custody is unavailable.")
            entry = _Settlement()
            self._entries[operation_id] = entry
        try:
            yield
        except BaseException:
            with self._lock:
                if self._entries.get(operation_id) is entry:
                    del self._entries[operation_id]
            raise

    @contextmanager
    def claim(self, operation_id: str) -> Iterator[bool]:
        """Exclude a duplicate first settlement or a retained continuation."""
        with self._lock:
            entry = self._entries.get(operation_id)
            claimed = entry is not None and not entry.claimed and entry.callback is None
            if claimed:
                entry.claimed = True
                self._reporting_revision += 1
        try:
            yield claimed
        finally:
            if claimed:
                with self._lock:
                    if self._entries.get(operation_id) is entry:
                        entry.claimed = False
                        self._reporting_revision += 1
                        if entry.callback is not None:
                            self._wake.set()

    def recover(self, operation_id: str, callback: Callable[[], bool]) -> None:
        """Keep the first persistence-only continuation without executing it."""
        if not callable(callback):
            raise QuerySettlementRecoveryUnavailable("Query receipt continuation is unavailable.")
        with self._lock:
            entry = self._entries.get(operation_id)
            if entry is None:
                raise QuerySettlementRecoveryUnavailable(
                    "Query receipt reservation is unavailable."
                )
            if entry.callback is None:
                entry.callback = callback
                self._reporting_revision += 1
                self._wake.set()

    def settled(self, operation_id: str) -> None:
        with self._lock:
            entry = self._entries.pop(operation_id, None)
            if entry is not None and (entry.claimed or entry.callback is not None):
                self._reporting_revision += 1

    def has_custody(self, operation_id: str) -> bool:
        with self._lock:
            return operation_id in self._entries

    @property
    def reporting_complete(self) -> bool:
        with self._lock:
            return self._reporting_complete()

    def require_reporting_complete(self) -> int:
        with self._lock:
            if not self._reporting_complete():
                raise QuerySettlementRecoveryUnavailable("Query receipt reporting is incomplete.")
            return self._reporting_revision

    def _reporting_complete(self) -> bool:
        return not self._closed and not any(
            entry.claimed or entry.callback is not None for entry in self._entries.values()
        )

    @property
    def pending(self) -> int:
        with self._lock:
            return sum(entry.callback is not None for entry in self._entries.values())

    def retry_pending(self) -> int:
        """Attempt one bounded batch; a failure retains custody and ends the batch."""
        return self._drain_pending()[0]

    def reconcile_once(self) -> bool:
        """Retry only the owner's local startup reconciliation, before receipt draining."""
        with self._lock:
            if self._closed:
                return False
            callback = self._reconcile
            if callback is None:
                return True
            if self._draining:
                return False
            self._draining = True
            self._idle.clear()
        succeeded = False
        try:
            succeeded = callback() is True
        except Exception:
            # The owner reports safe diagnostics and keeps readiness incomplete.
            # A custom callback still cannot terminate this local recovery worker.
            pass
        finally:
            with self._lock:
                if succeeded and self._reconcile is callback:
                    self._reconcile = None
                self._draining = False
                self._idle.set()
        return succeeded

    def _drain_pending(self) -> tuple[int, bool]:
        with self._lock:
            if (
                self._closed
                or self._draining
                or (self._update_hold is not None and not self._entries)
            ):
                return 0, False
            self._draining = True
            self._idle.clear()
        attempts = 0
        failed = False
        try:
            while attempts < self._max_batch:
                with self._lock:
                    if self._closed:
                        break
                    selected = next(
                        (
                            (operation_id, entry)
                            for operation_id, entry in self._entries.items()
                            if entry.callback is not None and not entry.claimed
                        ),
                        None,
                    )
                    if selected is None:
                        break
                    operation_id, entry = selected
                    entry.claimed = True
                    self._reporting_revision += 1
                    callback = entry.callback
                succeeded = False
                try:
                    attempts += 1
                    succeeded = callback() is True
                except Exception:
                    # The receipt remains owned; its original failed attempt
                    # already withheld complete reporting. Never replay effects.
                    pass
                finally:
                    with self._lock:
                        if self._entries.get(operation_id) is entry:
                            self._reporting_revision += 1
                            if succeeded:
                                del self._entries[operation_id]
                            else:
                                entry.claimed = False
                                # One damaged receipt must not starve unrelated
                                # completed requests on every later batch.
                                del self._entries[operation_id]
                                self._entries[operation_id] = entry
                if not succeeded:
                    failed = True
                    break
        finally:
            with self._lock:
                self._draining = False
                self._idle.set()
        return attempts, failed

    def start(self) -> None:
        with self._lock:
            if self._closed:
                raise QuerySettlementRecoveryUnavailable("Query receipt worker is stopped.")
            if self._thread is not None:
                if self._thread.is_alive():
                    return
                raise QuerySettlementRecoveryUnavailable("Query receipt worker is unavailable.")
            if self._update_hold is not None:
                raise QuerySettlementRecoveryUnavailable("Query receipt custody is paused.")
            self._thread = Thread(
                target=self._run, name="branespace-relevance-query-settlement", daemon=True
            )
            try:
                self._thread.start()
            except BaseException:
                self._thread = None
                raise

    def stop(self, *, timeout_seconds: float = 5.0) -> None:
        if (
            type(timeout_seconds) not in (int, float)
            or not math.isfinite(timeout_seconds)
            or not 0 <= timeout_seconds <= 60
        ):
            raise QuerySettlementRecoveryUnavailable("Query receipt stop timeout is invalid.")
        with self._lock:
            self._closed = True
            self._reporting_revision += 1
            thread = self._thread
        self._stop.set()
        self._wake.set()
        deadline = monotonic() + float(timeout_seconds)
        if thread is not None:
            if thread is current_thread():
                raise QuerySettlementRecoveryUnavailable("Query receipt worker cannot join itself.")
            thread.join(max(0.0, deadline - monotonic()))
            if thread.is_alive():
                raise QuerySettlementRecoveryUnavailable("Query receipt worker did not stop.")
        if not self._idle.wait(max(0.0, deadline - monotonic())):
            raise QuerySettlementRecoveryUnavailable("Query receipt continuation did not stop.")

    def _run(self) -> None:
        backoff = self._poll_interval
        while not self._stop.is_set():
            self._wake.wait(self._poll_interval)
            self._wake.clear()
            if not self._stop.is_set():
                failed = not self.reconcile_once()
                if not failed:
                    _, failed = self._drain_pending()
                if failed:
                    # New requests may enqueue while persistence is unavailable,
                    # but cannot turn that failure into an unbounded hot loop.
                    self._stop.wait(backoff)
                    backoff = min(30.0, backoff * 2)
                else:
                    backoff = self._poll_interval

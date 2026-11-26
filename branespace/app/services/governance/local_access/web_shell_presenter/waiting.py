"""Content-free, coalescing wake hints for live review owners and their observers.

A wake never supplies facts or authority. The consumer captures a checkpoint
before its fresh read, then parks under the same lock that records every wake.
The host's shared reconciliation repairs lost commit signals and failed reads.
"""

import time
from contextlib import suppress
from datetime import datetime


class ReviewWake:
    def __init__(self, condition, *, changes=None, dependencies=None):
        self._condition, self._changes = condition, changes
        self._dependencies = dependencies
        self._version, self._causes = 0, {}
        self._failed = self._closed = False
        self._listeners, self._removers = set(), []
        self._stamp = None
        if changes is not None:
            self._removers.extend(
                (
                    changes.subscribe(self._committed),
                    changes.subscribe_reconciliation(self._reconciled),
                )
            )

    def checkpoint(self):
        with self._condition:
            if self._changes is not None:
                self._stamp = self._changes.capture(self._dependencies)
            self._failed = False
            return self._version

    def version(self):
        with self._condition:
            return self._version

    def failed(self):
        with self._condition:
            self._failed = True

    def signal(self, cause):
        # Only fixed host labels enter this bounded diagnostic map.
        if cause not in (
            "decision",
            "closed",
            "cancellation",
            "presenter_retired",
            "publication",
            "local_commit",
            "reconciliation",
            "observation_retry",
        ):
            raise ValueError("review_wake_cause_invalid")
        with self._condition:
            if self._closed:
                return
            self._version += 1
            self._causes[cause] = self._version
            self._condition.notify_all()
            for callback in tuple(self._listeners):
                # Observers only schedule an async wake; they never call Core
                # or take the presenter registry lock from this callback.
                with suppress(Exception):
                    callback()

    def wait(self, checkpoint, deadline):
        with self._condition:
            while self._version == checkpoint and not self._closed:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return ("deadline",)
                self._condition.wait(timeout=remaining)
            return tuple(
                cause for cause, version in self._causes.items() if version > checkpoint
            ) or ("closed",)

    def subscribe(self, callback):
        with self._condition:
            if self._closed:
                callback()
            else:
                self._listeners.add(callback)

        def remove():
            with self._condition:
                self._listeners.discard(callback)

        return remove

    def _committed(self):
        with self._condition:
            if not self._changes.current(
                self._stamp,
                publishing=self._dependencies is None,
            ):
                self.signal("local_commit")

    def _reconciled(self, changed):
        with self._condition:
            if changed or self._failed:
                self.signal("reconciliation" if changed else "observation_retry")

    def close(self):
        with self._condition:
            if self._closed:
                return
            self.signal("closed")
            self._closed = True
            self._listeners.clear()
        # Registry removers must run outside the condition (registry ->
        # condition is the one lock order used by proof consumption).
        for remove in self._removers:
            remove()
        self._removers.clear()

    def observe_retirement(self, registry, presenter_id):
        self._removers.append(
            registry.subscribe_retirement(
                presenter_id,
                lambda: self.signal("presenter_retired"),
            )
        )


def review_deadline(*, now, expires, monotonic_remaining):
    """Translate the existing owner's clocks; never extend a review lifetime."""
    current = datetime.fromisoformat(now)
    remaining = min((datetime.fromisoformat(value) - current).total_seconds() for value in expires)
    return time.monotonic() + max(0, min(remaining, monotonic_remaining))

"""Ephemeral waiters share an owner; the canonical authorization lease remains authority."""

import time
from threading import Event, RLock


class OAuthRefreshWaitUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("oauth_refresh_wait_unavailable")


class OAuthRefreshCoordinator:
    def __init__(self):
        self._lock = RLock()
        self._owners = {}

    def run(self, *, connection_id, pointer_digest, deadline_epoch_ms, owner, reread):
        remaining = deadline_epoch_ms / 1000 - time.time()
        if not 0 < remaining <= 60 or not callable(owner) or not callable(reread):
            raise OAuthRefreshWaitUnavailable
        cutoff = time.monotonic() + remaining
        key = connection_id, pointer_digest
        with self._lock:
            flight = self._owners.get(key)
            owns = flight is None
            if owns:
                flight = self._owners[key] = Event()
        if owns:
            try:
                return owner()
            finally:
                with self._lock:
                    self._owners.pop(key)
                    flight.set()
        if not flight.wait(max(0, cutoff - time.monotonic())):
            raise OAuthRefreshWaitUnavailable
        # Never share a private response, captured exception, credential, or cached snapshot.
        return reread()

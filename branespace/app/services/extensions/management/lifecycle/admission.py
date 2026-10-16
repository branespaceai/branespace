"""One Core's admission order for agent work, plugin changes and update holds.

The process counter closes the before-persistence window; durable turns cover
queued work, detached workers, and terminal settlement. This is not a lease or
cross-process authority and does not change any permission/currentness check.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from threading import RLock


class PluginLifecycleAgentActivity(RuntimeError):
    """The lifecycle command was refused before any lifecycle work."""


class PluginLifecycleAdmissionUnavailable(RuntimeError):
    """Activity could not be verified; no lifecycle command was attempted."""


class PluginLifecycleUpdatePaused(PluginLifecycleAdmissionUnavailable):
    """New work was refused before admission by an owned update hold."""


class PluginLifecycleAdmission:
    def __init__(self, *, has_pending_activity: Callable[[], bool] = lambda: False) -> None:
        self._has_pending_activity = has_pending_activity
        self._lock = RLock()
        self._agent_operations = 0
        self._changing = False
        self._update_pause: object | None = None

    @contextmanager
    def agent_activity(self) -> Iterator[None]:
        with self._lock:
            if self._update_pause is not None:
                raise PluginLifecycleUpdatePaused()
            if self._changing:
                # Reentrant composition must not admit an agent inside a change.
                raise RuntimeError("Agent activity is unavailable during a plugin change.")
            self._agent_operations += 1
        try:
            yield
        finally:
            with self._lock:
                self._agent_operations -= 1

    @contextmanager
    def plugin_change(self) -> Iterator[None]:
        # Retain the same lock through the complete command, including staging,
        # migrations, publication and readback. A new agent admission cannot race
        # the durable activity read. Existing agents are never waited on/stopped.
        with self._lock:
            if self._update_pause is not None:
                raise PluginLifecycleUpdatePaused()
            if self._changing or self._agent_operations:
                raise PluginLifecycleAgentActivity()
            if self._pending_activity():
                raise PluginLifecycleAgentActivity()
            self._changing = True
            try:
                yield
            finally:
                self._changing = False

    def try_pause_for_update(self) -> object | None:
        """Hold this admission group only if both process and durable work are idle.

        A busy probe leaves intake unchanged, including nested continuations of
        admitted work. The caller separately owns pauses for background sources,
        HTTP intake and other effects; this is not instance-wide readiness.
        """
        if not self._lock.acquire(blocking=False):
            return None
        try:
            if self._update_pause is not None:
                raise PluginLifecycleAdmissionUnavailable()
            if self._changing or self._agent_operations:
                return None
            self._update_pause = hold = object()
            try:
                # Keep the same admission order through the selected snapshot.
                # The tentative hold also refuses reentrant work in a reader.
                if self._pending_activity():
                    self._update_pause = None
                    return None
            except BaseException:
                self._update_pause = None
                raise
            return hold
        finally:
            self._lock.release()

    def resume_after_update(self, hold: object) -> None:
        with self._lock:
            if hold is None or hold is not self._update_pause:
                raise PluginLifecycleAdmissionUnavailable()
            self._update_pause = None

    def _pending_activity(self) -> bool:
        try:
            pending = self._has_pending_activity()
        except Exception:
            raise PluginLifecycleAdmissionUnavailable() from None
        if type(pending) is not bool:
            raise PluginLifecycleAdmissionUnavailable()
        return pending

    def run_agent[**P, T](
        self, operation: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs
    ) -> T:
        with self.agent_activity():
            return operation(*args, **kwargs)

    def change_plugin[**P, T](
        self, operation: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs
    ) -> T:
        with self.plugin_change():
            return operation(*args, **kwargs)

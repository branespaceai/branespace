"""One Core's admission order for agent activity and plugin lifecycle commands.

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


class PluginLifecycleAdmission:
    def __init__(self, *, has_pending_activity: Callable[[], bool] = lambda: False) -> None:
        self._has_pending_activity = has_pending_activity
        self._lock = RLock()
        self._agent_operations = 0
        self._changing = False

    @contextmanager
    def agent_activity(self) -> Iterator[None]:
        with self._lock:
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
            if self._changing or self._agent_operations:
                raise PluginLifecycleAgentActivity()
            try:
                pending = self._has_pending_activity()
            except Exception:
                raise PluginLifecycleAdmissionUnavailable() from None
            if pending:
                raise PluginLifecycleAgentActivity()
            self._changing = True
            try:
                yield
            finally:
                self._changing = False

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

from __future__ import annotations

from collections.abc import Callable
from threading import Event, RLock
from typing import Any, Self

PLUGIN_RUNTIME_OPERATION_SCOPE_UNAVAILABLE_REASON = "plugin runtime operation scope unavailable."


class PluginRuntimeOperationScopeUnavailable(RuntimeError):
    """Raised when work attempts to use a closed runtime operation scope."""


class PluginRuntimeOperationScope:
    """Content-free lifetime fence for one host-owned runtime operation."""

    __slots__ = ("_active", "_lock", "_release")

    def __init__(self, *, release: Callable[[PluginRuntimeOperationScope], None]) -> None:
        self._active = True
        self._lock = RLock()
        self._release: Callable[[PluginRuntimeOperationScope], None] | None = release

    @property
    def active(self) -> bool:
        with self._lock:
            return self._active

    def ensure_active(self) -> None:
        with self._lock:
            if not self._active:
                raise PluginRuntimeOperationScopeUnavailable(
                    PLUGIN_RUNTIME_OPERATION_SCOPE_UNAVAILABLE_REASON
                ) from None

    def _run_while_active(self, work: Callable[[], Any]) -> Any:
        """Linearize one host-owned callback with runtime-scope revocation."""

        if not callable(work):
            raise PluginRuntimeOperationScopeUnavailable(
                PLUGIN_RUNTIME_OPERATION_SCOPE_UNAVAILABLE_REASON
            ) from None
        with self._lock:
            if not self._active:
                raise PluginRuntimeOperationScopeUnavailable(
                    PLUGIN_RUNTIME_OPERATION_SCOPE_UNAVAILABLE_REASON
                ) from None
            return work()

    def revoke(self) -> None:
        release: Callable[[PluginRuntimeOperationScope], None] | None
        with self._lock:
            if not self._active:
                return
            self._active = False
            release = self._release
            self._release = None
        if release is not None:
            release(self)

    def __enter__(self) -> Self:
        self.ensure_active()
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self.revoke()


class PluginRuntimeOperationScopeRegistry:
    """Owns operation lifetimes for one mounted plugin runtime."""

    __slots__ = ("_accepting", "_lock", "_scopes", "_stopped")

    def __init__(self) -> None:
        self._accepting = True
        self._lock = RLock()
        self._scopes: set[PluginRuntimeOperationScope] = set()
        self._stopped = Event()

    def open_scope(self) -> PluginRuntimeOperationScope:
        with self._lock:
            if not self._accepting:
                raise PluginRuntimeOperationScopeUnavailable(
                    PLUGIN_RUNTIME_OPERATION_SCOPE_UNAVAILABLE_REASON
                ) from None
            scope = PluginRuntimeOperationScope(release=self._release)
            self._scopes.add(scope)
            return scope

    def stop(self) -> None:
        with self._lock:
            if not self._accepting:
                scopes = None
            else:
                self._accepting = False
                scopes = tuple(self._scopes)
                self._scopes.clear()
        if scopes is None:
            self._stopped.wait()
            return
        for scope in scopes:
            scope.revoke()
        self._stopped.set()

    def _release(self, scope: PluginRuntimeOperationScope) -> None:
        with self._lock:
            self._scopes.discard(scope)

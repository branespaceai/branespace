from __future__ import annotations

from collections.abc import Callable
from threading import Event, RLock, current_thread
from typing import Any, NoReturn, Self
from uuid import uuid4

PLUGIN_RUNTIME_OPERATION_SCOPE_UNAVAILABLE_REASON = "plugin runtime operation scope unavailable."
_STOP_EVIDENCE_GUARD = object()


class _PluginRuntimeStopEvidence:
    """Content-free proof minted only after one exact runtime owner stopped."""

    __slots__ = ("_owner_seal",)
    __hash__ = None

    def __init__(self, *, _guard: object, owner_seal: object) -> None:
        if _guard is not _STOP_EVIDENCE_GUARD or type(owner_seal) is not object:
            del _guard, owner_seal
            raise TypeError(PLUGIN_RUNTIME_OPERATION_SCOPE_UNAVAILABLE_REASON) from None
        object.__setattr__(self, "_owner_seal", owner_seal)

    def __copy__(self) -> NoReturn:
        raise TypeError(PLUGIN_RUNTIME_OPERATION_SCOPE_UNAVAILABLE_REASON) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        del _memo
        raise TypeError(PLUGIN_RUNTIME_OPERATION_SCOPE_UNAVAILABLE_REASON) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        del _protocol
        raise TypeError(PLUGIN_RUNTIME_OPERATION_SCOPE_UNAVAILABLE_REASON) from None

    def __repr__(self) -> str:
        return "<plugin runtime stop evidence>"

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError(PLUGIN_RUNTIME_OPERATION_SCOPE_UNAVAILABLE_REASON) from None


def _mint_plugin_runtime_stop_evidence(*, owner_seal: object) -> _PluginRuntimeStopEvidence:
    return _PluginRuntimeStopEvidence(
        _guard=_STOP_EVIDENCE_GUARD,
        owner_seal=owner_seal,
    )


def _require_plugin_runtime_stop_evidence(
    evidence: object,
    *,
    owner_seal: object,
) -> None:
    if (
        type(evidence) is not _PluginRuntimeStopEvidence
        or type(owner_seal) is not object
        or evidence._owner_seal is not owner_seal
    ):
        raise RuntimeError(PLUGIN_RUNTIME_OPERATION_SCOPE_UNAVAILABLE_REASON) from None


class PluginRuntimeOperationScopeUnavailable(RuntimeError):
    """Raised when work attempts to use a closed runtime operation scope."""


class PluginRuntimeOperationScope:
    """Content-free lifetime fence for one host-owned runtime operation."""

    __slots__ = (
        "_active",
        "_callback_depth",
        "_callback_owner_thread",
        "_lock",
        "_registry_token",
        "_release",
        "_run",
    )

    def __init__(
        self,
        *,
        registry_token: object,
        release: Callable[[PluginRuntimeOperationScope], None],
        run: Callable[[PluginRuntimeOperationScope, Callable[[], Any]], Any],
    ) -> None:
        if type(registry_token) is not object:
            raise PluginRuntimeOperationScopeUnavailable(
                PLUGIN_RUNTIME_OPERATION_SCOPE_UNAVAILABLE_REASON
            ) from None
        self._active = True
        self._callback_depth = 0
        self._callback_owner_thread = None
        self._lock = RLock()
        self._registry_token = registry_token
        self._release: Callable[[PluginRuntimeOperationScope], None] | None = release
        self._run: Callable[[PluginRuntimeOperationScope, Callable[[], Any]], Any] | None = run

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
        """Linearize one host-owned callback with runtime stop and revocation."""

        if not callable(work):
            raise PluginRuntimeOperationScopeUnavailable(
                PLUGIN_RUNTIME_OPERATION_SCOPE_UNAVAILABLE_REASON
            ) from None
        with self._lock:
            run = self._run
            if not self._active or run is None:
                raise PluginRuntimeOperationScopeUnavailable(
                    PLUGIN_RUNTIME_OPERATION_SCOPE_UNAVAILABLE_REASON
                ) from None
        return run(self, work)

    def revoke(self) -> None:
        release: Callable[[PluginRuntimeOperationScope], None] | None
        with self._lock:
            if self._callback_depth and self._callback_owner_thread is current_thread():
                raise PluginRuntimeOperationScopeUnavailable(
                    PLUGIN_RUNTIME_OPERATION_SCOPE_UNAVAILABLE_REASON
                ) from None
            if self._active:
                self._active = False
                self._run = None
            release = self._release
        if release is not None:
            release(self)
            with self._lock:
                if self._release is release:
                    self._release = None

    def __enter__(self) -> Self:
        self.ensure_active()
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self.revoke()


class PluginRuntimeOperationScopeRegistry:
    """Owns operation lifetimes for one mounted plugin runtime."""

    __slots__ = (
        "_accepting",
        "_host_generation_id",
        "_lock",
        "_registry_token",
        "_scopes",
        "_stop_evidence",
        "_stop_pending",
        "_stop_scope",
        "_stopped",
    )

    def __init__(self) -> None:
        self._accepting = True
        self._host_generation_id = str(uuid4())
        self._lock = RLock()
        self._registry_token = object()
        self._scopes: set[PluginRuntimeOperationScope] = set()
        self._stop_evidence = None
        self._stop_pending: set[PluginRuntimeOperationScope] = set()
        self._stop_scope = None
        self._stopped = Event()

    @property
    def host_generation_id(self) -> str:
        """One host lifetime, including ADR-146's empty-catalog expansion."""
        return self._host_generation_id

    def open_scope(self) -> PluginRuntimeOperationScope:
        with self._lock:
            if not self._accepting:
                raise PluginRuntimeOperationScopeUnavailable(
                    PLUGIN_RUNTIME_OPERATION_SCOPE_UNAVAILABLE_REASON
                ) from None
            scope = PluginRuntimeOperationScope(
                registry_token=self._registry_token,
                release=self._release,
                run=self._run_while_accepting,
            )
            self._scopes.add(scope)
            return scope

    def stop(self) -> None:
        while True:
            with self._lock:
                self._accepting = False
                self._stop_pending.update(self._scopes)
                scopes = tuple(self._stop_pending)
                if not scopes:
                    self._stopped.set()
                    return
            for scope in scopes:
                scope.revoke()
                with self._lock:
                    if scope.active or scope._release is not None:
                        raise PluginRuntimeOperationScopeUnavailable(
                            PLUGIN_RUNTIME_OPERATION_SCOPE_UNAVAILABLE_REASON
                        ) from None
                    self._stop_pending.discard(scope)
                    self._scopes.discard(scope)

    def _stop_with_evidence(
        self,
        *,
        expected_inactive_scope: PluginRuntimeOperationScope,
    ) -> _PluginRuntimeStopEvidence:
        if (
            type(expected_inactive_scope) is not PluginRuntimeOperationScope
            or expected_inactive_scope._registry_token is not self._registry_token
        ):
            raise PluginRuntimeOperationScopeUnavailable(
                PLUGIN_RUNTIME_OPERATION_SCOPE_UNAVAILABLE_REASON
            ) from None
        with self._lock:
            evidence = self._stop_evidence
            if evidence is not None:
                self._require_stop_evidence(
                    evidence,
                    expected_inactive_scope=expected_inactive_scope,
                )
                return evidence
            if self._stop_scope is None:
                self._stop_scope = expected_inactive_scope
            elif self._stop_scope is not expected_inactive_scope:
                raise PluginRuntimeOperationScopeUnavailable(
                    PLUGIN_RUNTIME_OPERATION_SCOPE_UNAVAILABLE_REASON
                ) from None
        expected_inactive_scope.revoke()
        self.stop()
        with self._lock:
            evidence = self._stop_evidence
            if evidence is not None:
                self._require_stop_evidence(
                    evidence,
                    expected_inactive_scope=expected_inactive_scope,
                )
                return evidence
            if (
                expected_inactive_scope.active is not False
                or expected_inactive_scope._release is not None
                or self._accepting
                or self._scopes
                or self._stop_pending
                or not self._stopped.is_set()
            ):
                raise PluginRuntimeOperationScopeUnavailable(
                    PLUGIN_RUNTIME_OPERATION_SCOPE_UNAVAILABLE_REASON
                ) from None
            evidence = _mint_plugin_runtime_stop_evidence(
                owner_seal=self._registry_token,
            )
            self._stop_evidence = evidence
            return evidence

    def _require_stop_evidence(
        self,
        evidence: object,
        *,
        expected_inactive_scope: PluginRuntimeOperationScope,
    ) -> None:
        with self._lock:
            if (
                evidence is not self._stop_evidence
                or expected_inactive_scope is not self._stop_scope
                or expected_inactive_scope.active is not False
                or expected_inactive_scope._release is not None
                or self._accepting
                or self._scopes
                or self._stop_pending
                or not self._stopped.is_set()
            ):
                raise PluginRuntimeOperationScopeUnavailable(
                    PLUGIN_RUNTIME_OPERATION_SCOPE_UNAVAILABLE_REASON
                ) from None
            _require_plugin_runtime_stop_evidence(
                evidence,
                owner_seal=self._registry_token,
            )

    def _release(self, scope: PluginRuntimeOperationScope) -> None:
        with self._lock:
            self._scopes.discard(scope)

    def _run_while_accepting(
        self,
        scope: PluginRuntimeOperationScope,
        work: Callable[[], Any],
    ) -> Any:
        """Make callback admission and accepting -> stopping one decision."""

        while True:
            with self._lock:
                if not self._accepting or scope not in self._scopes:
                    raise PluginRuntimeOperationScopeUnavailable(
                        PLUGIN_RUNTIME_OPERATION_SCOPE_UNAVAILABLE_REASON
                    ) from None
                if scope._lock.acquire(blocking=False):
                    break
            # Never retain the registry lock while waiting for another callback.
            # A concurrent revoke may need that lock after releasing this one.
            with scope._lock:
                pass
        try:
            if not scope._active:
                raise PluginRuntimeOperationScopeUnavailable(
                    PLUGIN_RUNTIME_OPERATION_SCOPE_UNAVAILABLE_REASON
                ) from None
            callback_thread = current_thread()
            if scope._callback_depth == 0:
                scope._callback_owner_thread = callback_thread
            elif scope._callback_owner_thread is not callback_thread:
                raise PluginRuntimeOperationScopeUnavailable(
                    PLUGIN_RUNTIME_OPERATION_SCOPE_UNAVAILABLE_REASON
                ) from None
            scope._callback_depth += 1
            return work()
        finally:
            if scope._callback_depth:
                scope._callback_depth -= 1
                if scope._callback_depth == 0:
                    scope._callback_owner_thread = None
            scope._lock.release()

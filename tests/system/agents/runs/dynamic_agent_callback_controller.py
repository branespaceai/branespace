from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from threading import RLock, get_ident
from typing import Any

DYNAMIC_AGENT_CALLBACK_UNAVAILABLE_REASON = "dynamic agent callback unavailable."


class DynamicAgentCallbackUnavailable(RuntimeError):
    """Raised when the test-only callback is outside its active scope."""


@dataclass(frozen=True, slots=True)
class DynamicAgentCallbackResult:
    callback_ordinal: int
    value: Any
    fatal: bool = False

    def __post_init__(self) -> None:
        if type(self.callback_ordinal) is not int or self.callback_ordinal < 1:
            raise ValueError("callback_ordinal must be a positive integer.")
        if type(self.fatal) is not bool:
            raise TypeError("fatal must be a bool.")


@dataclass(frozen=True, slots=True)
class DynamicAgentCallbackSnapshot:
    callback_attempt_count: int
    callback_completed_count: int
    poisoned: bool
    results: tuple[DynamicAgentCallbackResult, ...]


class DynamicAgentCallbackController:
    """Owns repeated callbacks within one test-composed agent invocation."""

    __slots__ = (
        "_active",
        "_attempt_count",
        "_completed_count",
        "_frozen_snapshot",
        "_host_callback",
        "_in_flight",
        "_lock",
        "_owner_thread_id",
        "_poisoned",
        "_results",
    )

    def __init__(
        self,
        host_callback: Callable[[int, Any], DynamicAgentCallbackResult],
    ) -> None:
        if not callable(host_callback):
            raise TypeError("host_callback must be callable.")
        self._active = True
        self._attempt_count = 0
        self._completed_count = 0
        self._frozen_snapshot: DynamicAgentCallbackSnapshot | None = None
        self._host_callback = host_callback
        self._in_flight = False
        self._lock = RLock()
        self._owner_thread_id = get_ident()
        self._poisoned = False
        self._results: list[DynamicAgentCallbackResult] = []

    def invoke(self, payload: Any) -> DynamicAgentCallbackResult:
        with self._lock:
            if not self._active:
                raise _unavailable()
            if get_ident() != self._owner_thread_id or self._in_flight:
                self._poison_and_revoke_locked()
                raise _unavailable()
            self._attempt_count += 1
            callback_ordinal = self._attempt_count
            self._in_flight = True
            host_callback = self._host_callback
        try:
            result = host_callback(callback_ordinal, payload)
        except Exception:
            with self._lock:
                self._in_flight = False
                self._poison_and_revoke_locked()
            raise _unavailable() from None
        with self._lock:
            self._in_flight = False
            if not self._active or self._poisoned:
                raise _unavailable()
            if (
                not isinstance(result, DynamicAgentCallbackResult)
                or result.callback_ordinal != callback_ordinal
            ):
                self._poison_and_revoke_locked()
                raise _unavailable()
            self._completed_count += 1
            self._results.append(result)
            if result.fatal:
                self._poison_and_revoke_locked()
            return result

    def revalidate_in_flight(self, callback_ordinal: int) -> None:
        """Fail closed if the host no longer owns this exact active callback."""
        with self._lock:
            if (
                type(callback_ordinal) is not int
                or callback_ordinal < 1
                or get_ident() != self._owner_thread_id
                or not self._active
                or self._poisoned
                or not self._in_flight
                or self._attempt_count != callback_ordinal
            ):
                self._poison_and_revoke_locked()
                raise _unavailable()

    def freeze_and_revoke(self) -> DynamicAgentCallbackSnapshot:
        with self._lock:
            if self._frozen_snapshot is None:
                self._active = False
                self._host_callback = _revoked_host_callback
                self._frozen_snapshot = DynamicAgentCallbackSnapshot(
                    callback_attempt_count=self._attempt_count,
                    callback_completed_count=self._completed_count,
                    poisoned=self._poisoned,
                    results=tuple(self._results),
                )
            return self._frozen_snapshot

    def _poison_and_revoke_locked(self) -> None:
        self._active = False
        self._poisoned = True
        self._host_callback = _revoked_host_callback


def _unavailable() -> DynamicAgentCallbackUnavailable:
    return DynamicAgentCallbackUnavailable(DYNAMIC_AGENT_CALLBACK_UNAVAILABLE_REASON)


def _revoked_host_callback(
    _callback_ordinal: int,
    _payload: Any,
) -> DynamicAgentCallbackResult:
    raise _unavailable()


class DynamicAgentProofContext:
    """The only host power visible to the test-composed agent callable."""

    __slots__ = ("_controller",)

    def __init__(self, controller: DynamicAgentCallbackController) -> None:
        self._controller = controller

    def invoke_bound_model_inference(self, payload: Any) -> Mapping[str, Any]:
        result = self._controller.invoke(payload)
        if result.fatal:
            raise _unavailable()
        if not isinstance(result.value, Mapping):
            raise _unavailable()
        return result.value

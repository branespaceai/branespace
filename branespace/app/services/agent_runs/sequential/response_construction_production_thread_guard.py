"""Process-local creator-thread guard for selected-v2 production owners."""

from __future__ import annotations

import os
from threading import Lock, RLock, current_thread, get_ident
from typing import NoReturn

_GUARD = object()
_UNAVAILABLE = "selected v2 production owner is unavailable."


class _SequentialResponseConstructionProductionThreadGuard:
    __slots__ = ("_owner_thread", "_owner_thread_id", "_process_id")
    __hash__ = None

    def __init__(self, *, _guard: object) -> None:
        if _guard is not _GUARD:
            raise TypeError(_UNAVAILABLE) from None
        object.__setattr__(self, "_process_id", os.getpid())
        object.__setattr__(self, "_owner_thread", current_thread())
        object.__setattr__(self, "_owner_thread_id", get_ident())

    def require_current(self) -> None:
        if (
            os.getpid() != self._process_id
            or current_thread() is not self._owner_thread
            or get_ident() != self._owner_thread_id
        ):
            raise RuntimeError(_UNAVAILABLE) from None

    def __copy__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __setattr__(self, _name: str, _value: object) -> NoReturn:
        raise AttributeError(_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<selected v2 production thread guard material=redacted>"


class _SequentialResponseConstructionProductionLock:
    """Guard-before-acquire lock used only by selected-v2 owners."""

    __slots__ = ("_guard", "_lock")
    __hash__ = None

    def __init__(
        self,
        *,
        _guard: object,
        thread_guard: _SequentialResponseConstructionProductionThreadGuard,
        reentrant: bool,
    ) -> None:
        if (
            _guard is not _GUARD
            or type(thread_guard) is not _SequentialResponseConstructionProductionThreadGuard
            or type(reentrant) is not bool
        ):
            raise TypeError(_UNAVAILABLE) from None
        self._guard = thread_guard
        self._lock = RLock() if reentrant else Lock()

    def acquire(self) -> bool:
        self._guard.require_current()
        acquired = self._lock.acquire()
        self._guard.require_current()
        return acquired

    def release(self) -> None:
        self._guard.require_current()
        self._lock.release()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, _type: object, _value: object, _traceback: object) -> None:
        self.release()

    def __copy__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<selected v2 production guarded lock material=redacted>"


def _open_sequential_response_construction_production_thread_guard() -> (
    _SequentialResponseConstructionProductionThreadGuard
):
    return _SequentialResponseConstructionProductionThreadGuard(_guard=_GUARD)


def _open_sequential_response_construction_production_lock(
    *,
    thread_guard: _SequentialResponseConstructionProductionThreadGuard,
    reentrant: bool,
) -> _SequentialResponseConstructionProductionLock:
    return _SequentialResponseConstructionProductionLock(
        _guard=_GUARD,
        thread_guard=thread_guard,
        reentrant=reentrant,
    )


__all__: tuple[str, ...] = ()

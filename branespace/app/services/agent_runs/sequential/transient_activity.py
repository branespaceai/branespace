"""Exact process-local custody for optional sequential Agent activity."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import suppress
from typing import Any, NoReturn

_ACTIVITY_SINK_GUARD = object()


class _SequentialAgentActivitySink:
    """Redacted nonserializable wrapper around one Core-owned activity sink."""

    __slots__ = ("_sink",)

    def __init__(
        self,
        sink: Callable[[str, Mapping[str, Any]], None],
        *,
        _guard: object,
    ) -> None:
        if _guard is not _ACTIVITY_SINK_GUARD or not callable(sink):
            raise TypeError("sequential Agent activity sink is invalid.")
        self._sink = sink

    def emit(self, kind: str, payload: Mapping[str, Any]) -> None:
        """Deliver presentation-only activity without affecting Run semantics."""

        with suppress(BaseException):
            self._sink(kind, payload)

    def __copy__(self) -> NoReturn:
        raise TypeError("sequential Agent activity sinks are process-local.")

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError("sequential Agent activity sinks are process-local.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("sequential Agent activity sinks are nonserializable.")

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError("sequential Agent activity sinks are nonserializable.")

    def __repr__(self) -> str:
        return "<sequential Agent activity sink>"


def _bind_sequential_agent_activity_sink(
    sink: Callable[[str, Mapping[str, Any]], None] | None,
) -> _SequentialAgentActivitySink | None:
    if sink is None:
        return None
    return _SequentialAgentActivitySink(sink, _guard=_ACTIVITY_SINK_GUARD)


def _require_sequential_agent_activity_sink(
    value: object,
) -> _SequentialAgentActivitySink | None:
    if value is not None and type(value) is not _SequentialAgentActivitySink:
        raise TypeError("sequential Agent activity sink is invalid.")
    return value


__all__: tuple[str, ...] = ()

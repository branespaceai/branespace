"""One-use publication of the live controls owned by an HTTP challenge lane."""

from __future__ import annotations

from threading import Lock, get_ident
from typing import NoReturn, Protocol

from branespace.app.services.agent_runs.sequential.http_challenge_contracts import (
    HTTP_OWNER_UNAVAILABLE,
    SequentialHttpLiveRunControl,
    canonical_uuid,
)
from branespace.app.services.agent_runs.sequential.http_live_inspection import (
    SQLiteSequentialHttpLiveInspector,
)
from branespace.app.services.agent_runs.sequential.inspection import (
    SequentialAgentRunInspection,
)


class _SequentialHttpLiveControlLane(Protocol):
    def _live_control_published(
        self,
        control: SequentialHttpLiveRunControl,
    ) -> None: ...


class SequentialHttpLiveControlPublication:
    """Owner-thread-only, one-use publication of exact live Run control."""

    __slots__ = ("__owner_thread_id", "__slot", "__used")

    def __init__(self, slot: _SequentialHttpLiveControlSlot) -> None:
        self.__owner_thread_id = get_ident()
        self.__slot = slot
        self.__used = False

    def publish(self, control: SequentialHttpLiveRunControl) -> None:
        if get_ident() != self.__owner_thread_id or self.__used:
            raise RuntimeError(HTTP_OWNER_UNAVAILABLE)
        self.__used = True
        self.__slot.publish_from_owner(control)

    def __copy__(self) -> NoReturn:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)

    def __reduce__(self) -> NoReturn:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)


class _SequentialHttpLiveControlSlot:
    __slots__ = (
        "_closed",
        "_control",
        "_lane",
        "_lock",
    )

    def __init__(self, lane: _SequentialHttpLiveControlLane) -> None:
        self._lane = lane
        self._lock = Lock()
        self._control: SequentialHttpLiveRunControl | None = None
        self._closed = False

    def publish_from_owner(self, control: SequentialHttpLiveRunControl) -> None:
        _require_live_control(control)
        with self._lock:
            if self._closed or self._control is not None:
                raise RuntimeError(HTTP_OWNER_UNAVAILABLE)
            self._lane._live_control_published(control)
            self._control = control

    def current(self) -> SequentialHttpLiveRunControl | None:
        with self._lock:
            return None if self._closed else self._control

    def inspect_current_run(
        self,
        *,
        inspector: SQLiteSequentialHttpLiveInspector,
        job_id: str,
        after_sequence: int,
        page_limit: int,
    ) -> SequentialAgentRunInspection | None:
        if type(inspector) is not SQLiteSequentialHttpLiveInspector:
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        with self._lock:
            if self._closed or self._control is None:
                return None
            control = self._control
        try:
            probe = control.inspection_probe()
        except Exception:
            return None
        with self._lock:
            if self._closed or self._control is not control or probe.job_id != job_id:
                return None
        candidate = inspector._read_live_candidate(
            probe=probe,
            job_id=job_id,
            after_sequence=after_sequence,
            page_limit=page_limit,
        )
        try:
            current_probe = control.inspection_probe()
        except Exception:
            current_probe = None
        with self._lock:
            if self._closed or self._control is not control:
                current_probe = None
        return candidate._resolve_after_revalidation(current_probe)

    def drive_host_shutdown(self) -> None:
        with self._lock:
            if self._closed or self._control is None:
                return
            control = self._control
        try:
            control.request_host_shutdown()
        except BaseException:
            return

    def close_from_owner_thread(self) -> None:
        with self._lock:
            self._closed = True
            self._control = None


def _require_live_control(value: object) -> None:
    canonical_uuid("challenge_id", getattr(value, "challenge_id", None))
    canonical_uuid("job_id", getattr(value, "job_id", None))
    canonical_uuid("run_id", getattr(value, "run_id", None))
    canonical_uuid("delegation_id", getattr(value, "delegation_id", None))
    for name in (
        "get_computer_operation_approval",
        "inspection_probe",
        "decide_computer_operation_approval",
        "cancel",
        "preflight_cancellation",
        "request_host_shutdown",
    ):
        if not callable(getattr(value, name, None)):
            raise TypeError(HTTP_OWNER_UNAVAILABLE)


__all__ = ("SequentialHttpLiveControlPublication",)

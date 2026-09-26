"""Host-sealed, operation-affine lifetime for one artifact snapshot callback."""

from __future__ import annotations

from dataclasses import dataclass
from threading import Lock
from typing import Any, NoReturn, final
from uuid import RFC_4122, UUID

from .artifact_acquisition import (
    COMPUTER_ARTIFACT_ACQUISITION_MAX_DEADLINE_NS,
    ComputerArtifactAcquisitionValidationError,
    require_acquisition_maximum_bytes,
)


class ComputerArtifactAcquisitionContextUnavailable(RuntimeError):
    pass


@dataclass(slots=True)
class _State:
    lock: Lock
    entered: bool = False
    closed: bool = False
    cancelled: bool = False

    def require_active(self) -> None:
        if not self.entered or self.closed:
            raise ComputerArtifactAcquisitionContextUnavailable(
                "artifact acquisition context unavailable."
            )


@final
class ComputerArtifactAcquisitionProviderContext:
    __slots__ = ("_operation_id", "_deadline", "_maximum_bytes", "_state")

    def __init__(self) -> None:
        raise TypeError("artifact acquisition contexts must be host-sealed.")

    def __init_subclass__(cls, **kwargs: Any) -> NoReturn:
        raise TypeError("artifact acquisition contexts cannot be subclassed.")

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        raise AttributeError("artifact acquisition context is immutable.")

    def _read(self, value: Any) -> Any:
        with self._state.lock:
            self._state.require_active()
            return value

    @property
    def operation_id(self) -> str:
        return self._read(self._operation_id)

    @property
    def deadline_monotonic_ns(self) -> int:
        return self._read(self._deadline)

    @property
    def maximum_bytes(self) -> int:
        return self._read(self._maximum_bytes)

    def cancellation_requested(self) -> bool:
        with self._state.lock:
            self._state.require_active()
            return self._state.cancelled

    def __repr__(self) -> str:
        return "<Computer artifact acquisition context redacted>"

    def __copy__(self) -> NoReturn:
        raise TypeError("artifact acquisition contexts cannot be copied.")

    def __deepcopy__(self, memo: Any) -> NoReturn:
        raise TypeError("artifact acquisition contexts cannot be copied.")

    def __reduce_ex__(self, protocol: Any) -> NoReturn:
        raise TypeError("artifact acquisition contexts cannot be serialized.")


class _Control:
    __slots__ = ("_context",)

    def __init__(self, context: ComputerArtifactAcquisitionProviderContext) -> None:
        self._context = context

    def __enter__(self) -> ComputerArtifactAcquisitionProviderContext:
        state = self._context._state
        with state.lock:
            if state.entered or state.closed:
                raise ComputerArtifactAcquisitionContextUnavailable(
                    "artifact acquisition context unavailable."
                )
            state.entered = True
        return self._context

    def __exit__(self, *exc: Any) -> bool:
        self.revoke()
        return False

    def request_cancellation(self) -> None:
        with self._context._state.lock:
            self._context._state.cancelled = True

    def revoke(self) -> None:
        with self._context._state.lock:
            self._context._state.closed = True


def seal_computer_artifact_acquisition_provider_context(
    *,
    operation_id: str,
    observed_monotonic_ns: int,
    deadline_monotonic_ns: int,
    maximum_bytes: int,
) -> _Control:
    try:
        parsed = UUID(operation_id) if type(operation_id) is str else None
    except ValueError:
        parsed = None
    if (
        parsed is None
        or str(parsed) != operation_id
        or parsed.variant != RFC_4122
        or type(observed_monotonic_ns) is not int
        or observed_monotonic_ns < 0
        or type(deadline_monotonic_ns) is not int
        or not observed_monotonic_ns
        < deadline_monotonic_ns
        <= min(2**63 - 1, observed_monotonic_ns + COMPUTER_ARTIFACT_ACQUISITION_MAX_DEADLINE_NS)
    ):
        raise ComputerArtifactAcquisitionValidationError("artifact acquisition context is invalid.")
    maximum = require_acquisition_maximum_bytes(maximum_bytes)
    context = object.__new__(ComputerArtifactAcquisitionProviderContext)
    for name, value in (
        ("_operation_id", operation_id),
        ("_deadline", deadline_monotonic_ns),
        ("_maximum_bytes", maximum),
        ("_state", _State(Lock())),
    ):
        object.__setattr__(context, name, value)
    return _Control(context)

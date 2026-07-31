from __future__ import annotations

from threading import Lock
from typing import Any, NoReturn, final
from uuid import RFC_4122, UUID

from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionLimits,
    parse_computer_execution_limits,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    ComputerResourceBindingValidationError,
)

COMPUTER_EXECUTION_PROVIDER_CONTEXT_SCHEMA_ID = "computer.execute.provider_context.v1"

_MAX_SIGNED_64_BIT_INTEGER = (1 << 63) - 1


class ComputerExecutionProviderContextValidationError(ValueError):
    """Raised when host input cannot seal an exact provider context."""


class ComputerExecutionProviderContextUnavailableError(RuntimeError):
    """Raised when a provider context is outside its one callback lifetime."""


@final
class ComputerExecutionProviderContext:
    """The complete process-local context visible to one computer callback.

    The host creates this value through
    :func:`seal_computer_execution_provider_context`. Every public read is
    guarded by the host-owned callback scope, so retaining the context cannot
    extend its lifetime beyond that callback.

    This is a cooperative membrane for a trusted provider loaded in the same
    Python interpreter, not hostile-plugin containment. Slots, the host-sealing
    factory, operation-private control, guarded reads, and copy/pickle denial
    prevent accidental extension or mutation through the supported API. The
    factory does not authenticate its Python caller; host authorship comes from
    composition retaining the private control and passing only this context to
    the selected callback. A provider-created lookalike grants no authority.
    Python reflection or ``object.__setattr__`` can subvert Python-level object
    boundaries; providers that are not trusted require an isolated runtime.
    """

    __slots__ = (
        "__deadline_monotonic_ns",
        "__limits",
        "__operation_id",
        "__state",
    )

    def __init__(self) -> None:
        raise TypeError("ComputerExecutionProviderContext values must be host-sealed.")

    def __init_subclass__(cls, **kwargs: Any) -> NoReturn:
        del cls, kwargs
        raise TypeError("ComputerExecutionProviderContext cannot be subclassed.")

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError("ComputerExecutionProviderContext is immutable.")

    @property
    def schema_id(self) -> str:
        return self.__state.read(COMPUTER_EXECUTION_PROVIDER_CONTEXT_SCHEMA_ID)

    @property
    def operation_id(self) -> str:
        return self.__state.read(self.__operation_id)

    @property
    def deadline_monotonic_ns(self) -> int:
        return self.__state.read(self.__deadline_monotonic_ns)

    @property
    def limits(self) -> ComputerExecutionLimits:
        return self.__state.read(self.__limits)

    def cancellation_requested(self) -> bool:
        """Read the exact operation-affine host cancellation signal."""

        return self.__state.cancellation_requested()

    def __repr__(self) -> str:
        return "<Computer execution provider context redacted>"

    def __copy__(self) -> NoReturn:
        raise TypeError("ComputerExecutionProviderContext cannot be copied.")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError("ComputerExecutionProviderContext cannot be copied.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("ComputerExecutionProviderContext cannot be pickled.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("ComputerExecutionProviderContext cannot be pickled.")

    def __getstate__(self) -> NoReturn:
        raise TypeError("ComputerExecutionProviderContext cannot be serialized.")


@final
class _ComputerExecutionProviderContextHostControl:
    """Host-only cancellation and callback-lifetime control for one context."""

    __slots__ = ("__context", "__control_key", "__state")

    def __init__(self) -> None:
        raise TypeError("_ComputerExecutionProviderContextHostControl values must be host-sealed.")

    def __init_subclass__(cls, **kwargs: Any) -> NoReturn:
        del cls, kwargs
        raise TypeError("_ComputerExecutionProviderContextHostControl cannot be subclassed.")

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError("_ComputerExecutionProviderContextHostControl is immutable.")

    def __enter__(self) -> ComputerExecutionProviderContext:
        self.__state.enter_callback(self.__control_key)
        return self.__context

    def __exit__(
        self,
        exception_type: object,
        exception: object,
        traceback: object,
    ) -> bool:
        del exception_type, exception, traceback
        self.__state.revoke(self.__control_key)
        return False

    def request_cancellation(self) -> None:
        """Set this operation's cancellation signal while its context is live."""

        self.__state.request_cancellation(self.__control_key)

    def revoke(self) -> None:
        """Idempotently end the context lifetime."""

        self.__state.revoke(self.__control_key)

    def __repr__(self) -> str:
        return "<Computer execution provider context host control redacted>"

    def __copy__(self) -> NoReturn:
        raise TypeError("_ComputerExecutionProviderContextHostControl cannot be copied.")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError("_ComputerExecutionProviderContextHostControl cannot be copied.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("_ComputerExecutionProviderContextHostControl cannot be pickled.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("_ComputerExecutionProviderContextHostControl cannot be pickled.")

    def __getstate__(self) -> NoReturn:
        raise TypeError("_ComputerExecutionProviderContextHostControl cannot be serialized.")


class _ComputerExecutionProviderContextState:
    __slots__ = (
        "__active",
        "__callback_entered",
        "__cancellation_requested",
        "__control_key",
        "__lock",
    )

    def __init__(self, control_key: object) -> None:
        object.__setattr__(self, "_ComputerExecutionProviderContextState__active", True)
        object.__setattr__(
            self,
            "_ComputerExecutionProviderContextState__callback_entered",
            False,
        )
        object.__setattr__(
            self,
            "_ComputerExecutionProviderContextState__cancellation_requested",
            False,
        )
        object.__setattr__(
            self,
            "_ComputerExecutionProviderContextState__control_key",
            control_key,
        )
        object.__setattr__(self, "_ComputerExecutionProviderContextState__lock", Lock())

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError("computer execution provider context state is immutable.")

    def enter_callback(self, control_key: object) -> None:
        with self.__lock:
            self._require_control(control_key)
            self._require_active()
            if self.__callback_entered:
                raise ComputerExecutionProviderContextUnavailableError(
                    "computer execution provider context callback scope is unavailable."
                )
            object.__setattr__(
                self,
                "_ComputerExecutionProviderContextState__callback_entered",
                True,
            )

    def read(self, value: Any) -> Any:
        with self.__lock:
            self._require_active()
            return value

    def cancellation_requested(self) -> bool:
        with self.__lock:
            self._require_active()
            return self.__cancellation_requested

    def request_cancellation(self, control_key: object) -> None:
        with self.__lock:
            self._require_control(control_key)
            self._require_active()
            object.__setattr__(
                self,
                "_ComputerExecutionProviderContextState__cancellation_requested",
                True,
            )

    def revoke(self, control_key: object) -> None:
        with self.__lock:
            self._require_control(control_key)
            object.__setattr__(
                self,
                "_ComputerExecutionProviderContextState__active",
                False,
            )

    def _require_control(self, control_key: object) -> None:
        if control_key is not self.__control_key:
            raise ComputerExecutionProviderContextUnavailableError(
                "computer execution provider context host control is unavailable."
            )

    def _require_active(self) -> None:
        if not self.__active:
            raise ComputerExecutionProviderContextUnavailableError(
                "computer execution provider context is unavailable."
            )


def seal_computer_execution_provider_context(
    *,
    operation_id: str,
    observed_monotonic_ns: int,
    deadline_monotonic_ns: int,
    limits: ComputerExecutionLimits,
) -> _ComputerExecutionProviderContextHostControl:
    """Seal one exact context and return only its host-side lifetime control."""

    operation_id = _require_operation_id(operation_id)
    limits_snapshot = _snapshot_limits(limits)
    observed_monotonic_ns = _require_observed_monotonic_ns(observed_monotonic_ns)
    deadline_monotonic_ns = _require_deadline_monotonic_ns(
        deadline_monotonic_ns,
        observed_monotonic_ns=observed_monotonic_ns,
        limits=limits_snapshot,
    )
    control_key = object()
    state = _ComputerExecutionProviderContextState(control_key)

    context = object.__new__(ComputerExecutionProviderContext)
    object.__setattr__(
        context,
        "_ComputerExecutionProviderContext__operation_id",
        operation_id,
    )
    object.__setattr__(
        context,
        "_ComputerExecutionProviderContext__deadline_monotonic_ns",
        deadline_monotonic_ns,
    )
    object.__setattr__(
        context,
        "_ComputerExecutionProviderContext__limits",
        limits_snapshot,
    )
    object.__setattr__(
        context,
        "_ComputerExecutionProviderContext__state",
        state,
    )

    control = object.__new__(_ComputerExecutionProviderContextHostControl)
    object.__setattr__(
        control,
        "_ComputerExecutionProviderContextHostControl__context",
        context,
    )
    object.__setattr__(
        control,
        "_ComputerExecutionProviderContextHostControl__control_key",
        control_key,
    )
    object.__setattr__(
        control,
        "_ComputerExecutionProviderContextHostControl__state",
        state,
    )
    return control


def _require_operation_id(value: Any) -> str:
    if type(value) is not str or len(value) != 36:
        raise ComputerExecutionProviderContextValidationError(
            "operation_id must be a canonical RFC 4122 UUID."
        )
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError) as exc:
        raise ComputerExecutionProviderContextValidationError(
            "operation_id must be a canonical RFC 4122 UUID."
        ) from exc
    if str(parsed) != value or parsed.variant != RFC_4122:
        raise ComputerExecutionProviderContextValidationError(
            "operation_id must be a canonical RFC 4122 UUID."
        )
    return value


def _require_observed_monotonic_ns(value: Any) -> int:
    if type(value) is not int or not 0 <= value <= _MAX_SIGNED_64_BIT_INTEGER:
        raise ComputerExecutionProviderContextValidationError(
            "observed_monotonic_ns must be a non-negative signed 64-bit integer."
        )
    return value


def _require_deadline_monotonic_ns(
    value: Any,
    *,
    observed_monotonic_ns: int,
    limits: ComputerExecutionLimits,
) -> int:
    maximum_deadline = observed_monotonic_ns + limits.deadline_milliseconds * 1_000_000
    if (
        type(value) is not int
        or not 0 <= value <= _MAX_SIGNED_64_BIT_INTEGER
        or not observed_monotonic_ns < value <= maximum_deadline
    ):
        raise ComputerExecutionProviderContextValidationError(
            "deadline_monotonic_ns must be live and no wider than the sealed limits."
        )
    return value


def _snapshot_limits(value: Any) -> ComputerExecutionLimits:
    if type(value) is not ComputerExecutionLimits:
        raise ComputerExecutionProviderContextValidationError(
            "limits must be exact sealed ComputerExecutionLimits."
        )
    try:
        return parse_computer_execution_limits(value.payload)
    except ComputerResourceBindingValidationError as exc:
        raise ComputerExecutionProviderContextValidationError(
            "limits must be exact sealed ComputerExecutionLimits."
        ) from exc

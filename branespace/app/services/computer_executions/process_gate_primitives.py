from __future__ import annotations

import math
import os
import threading
from contextlib import suppress
from dataclasses import dataclass
from enum import StrEnum
from types import TracebackType
from typing import Any, Never, Protocol, Self
from uuid import RFC_4122, UUID
from weakref import ReferenceType

from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyScope,
    CommandIdempotencyValidationError,
    validate_idempotency_key,
)

_SHA256_PREFIX = "sha256:"
_SHA256_HEX_LENGTH = 64
_LOWERCASE_HEX = frozenset("0123456789abcdef")


class ComputerExecutionProcessGateErrorCode(StrEnum):
    INVALID_ARGUMENT = "invalid_argument"
    SHUTTING_DOWN = "shutting_down"
    WAIT_TIMEOUT = "wait_timeout"
    ORDER_VIOLATION = "order_violation"
    REENTRANT_ACQUISITION = "reentrant_acquisition"
    FOREIGN_LEASE = "foreign_lease"
    FOREIGN_OWNER = "foreign_owner"
    LEASE_INACTIVE = "lease_inactive"
    FORKED_PROCESS = "forked_process"


_ERROR_MESSAGES = {
    ComputerExecutionProcessGateErrorCode.INVALID_ARGUMENT: (
        "Computer execution process-gate input is invalid."
    ),
    ComputerExecutionProcessGateErrorCode.SHUTTING_DOWN: (
        "Computer execution process gates are shutting down."
    ),
    ComputerExecutionProcessGateErrorCode.WAIT_TIMEOUT: (
        "Computer execution process-gate wait timed out."
    ),
    ComputerExecutionProcessGateErrorCode.ORDER_VIOLATION: (
        "Computer execution process-gate acquisition order was violated."
    ),
    ComputerExecutionProcessGateErrorCode.REENTRANT_ACQUISITION: (
        "Computer execution process-gate acquisition is reentrant."
    ),
    ComputerExecutionProcessGateErrorCode.FOREIGN_LEASE: (
        "Computer execution process-gate lease belongs to another gate manager."
    ),
    ComputerExecutionProcessGateErrorCode.FOREIGN_OWNER: (
        "Computer execution process-gate lease belongs to another execution owner."
    ),
    ComputerExecutionProcessGateErrorCode.LEASE_INACTIVE: (
        "Computer execution process-gate lease is no longer active."
    ),
    ComputerExecutionProcessGateErrorCode.FORKED_PROCESS: (
        "Computer execution process gates cannot cross a process fork."
    ),
}


class ComputerExecutionProcessGateError(RuntimeError):
    """A finite, non-echoing process-gate rejection."""

    __slots__ = ("code",)

    def __init__(self, code: ComputerExecutionProcessGateErrorCode) -> None:
        if type(code) is not ComputerExecutionProcessGateErrorCode:
            raise TypeError("code must be a ComputerExecutionProcessGateErrorCode.")
        self.code = code
        super().__init__(_ERROR_MESSAGES[code])

    def __repr__(self) -> str:
        return f"<ComputerExecutionProcessGateError code={self.code.value!r}>"


class PhysicalResourceGateAcquireState(StrEnum):
    ACQUIRED = "acquired"
    BUSY = "busy"
    QUARANTINED = "quarantined"


class ComputerExecutionProcessGateShutdownState(StrEnum):
    COMPLETE = "complete"
    INCOMPLETE = "incomplete"


@dataclass(frozen=True, slots=True, repr=False)
class _HttpGateKey:
    scope: CommandIdempotencyScope
    idempotency_key: str


@dataclass(frozen=True, slots=True, repr=False)
class _LeaseOwner:
    process_id: int
    thread_id: int
    context_marker: object


@dataclass(slots=True, repr=False)
class _HttpGateSlot:
    lease_id: object
    owner: _LeaseOwner
    handle_ref: ReferenceType[HttpIdempotencyGateLease]


@dataclass(slots=True, repr=False)
class _PhysicalGateSlot:
    lease_id: object
    owner: _LeaseOwner
    operation_id: str
    handle_ref: ReferenceType[PhysicalResourceGateOperationHandoff]
    quarantine_on_orphan: bool


class _ProcessGateManager(Protocol):
    def _http_lease_is_active(self, lease: HttpIdempotencyGateLease) -> bool: ...
    def _close_http_lease(self, lease: HttpIdempotencyGateLease) -> None: ...
    def _require_http_lease_owner(self, lease: HttpIdempotencyGateLease) -> None: ...
    def _retain_orphaned_http_lease(self, lease: HttpIdempotencyGateLease) -> None: ...
    def _physical_handoff_is_active(
        self, handoff: PhysicalResourceGateOperationHandoff
    ) -> bool: ...
    def _claim_physical_handoff(self, handoff: PhysicalResourceGateOperationHandoff) -> None: ...
    def _close_physical_handoff_proven_pre_t1(
        self, handoff: PhysicalResourceGateOperationHandoff
    ) -> None: ...
    def _close_physical_handoff_after_confirmed_t2(
        self, handoff: PhysicalResourceGateOperationHandoff
    ) -> None: ...
    def _quarantine_physical_handoff_post_t1(
        self, handoff: PhysicalResourceGateOperationHandoff
    ) -> None: ...
    def _abandon_physical_handoff_post_t1(
        self, handoff: PhysicalResourceGateOperationHandoff
    ) -> None: ...
    def _finalize_physical_handoff(self, handoff: PhysicalResourceGateOperationHandoff) -> None: ...
    def _shutdown_close_http_lease(
        self,
        finalizer: ComputerExecutionProcessGateShutdownFinalizer,
        lease: HttpIdempotencyGateLease,
    ) -> None: ...
    def _shutdown_close_physical_proven_pre_t1(
        self,
        finalizer: ComputerExecutionProcessGateShutdownFinalizer,
        handoff: PhysicalResourceGateOperationHandoff,
    ) -> None: ...
    def _shutdown_close_physical_after_confirmed_t2(
        self,
        finalizer: ComputerExecutionProcessGateShutdownFinalizer,
        handoff: PhysicalResourceGateOperationHandoff,
    ) -> None: ...
    def _shutdown_quarantine_physical_post_t1(
        self,
        finalizer: ComputerExecutionProcessGateShutdownFinalizer,
        handoff: PhysicalResourceGateOperationHandoff,
    ) -> None: ...
    def _shutdown_abandon_physical_post_t1(
        self,
        finalizer: ComputerExecutionProcessGateShutdownFinalizer,
        handoff: PhysicalResourceGateOperationHandoff,
    ) -> None: ...


@dataclass(frozen=True, slots=True, weakref_slot=True, repr=False, eq=False)
class HttpIdempotencyGateLease:
    _manager: _ProcessGateManager
    _key: _HttpGateKey
    _lease_id: object
    _owner: _LeaseOwner

    @property
    def active(self) -> bool:
        return self._manager._http_lease_is_active(self)

    def close(self) -> None:
        self._manager._close_http_lease(self)

    def __enter__(self) -> Self:
        self._manager._require_http_lease_owner(self)
        return self

    def __exit__(
        self,
        exception_type: type[BaseException] | None,
        exception: BaseException | None,
        traceback: TracebackType | None,
    ) -> bool:
        del exception_type, exception, traceback
        self.close()
        return False

    def __repr__(self) -> str:
        return "<HttpIdempotencyGateLease redacted>"

    def __reduce_ex__(self, protocol: int) -> Never:
        del protocol
        raise TypeError("Computer execution process-gate leases are not serializable.")

    def __del__(self) -> None:
        with suppress(BaseException):
            self._manager._retain_orphaned_http_lease(self)


class PhysicalResourceGateOperationHandoff:
    """Caller-retained custody for one physical-resource admission.

    The caller constructs and retains this handoff before acquisition.  The
    gate manager deposits exact acquired custody into it before returning a
    state-only result.  The caller may claim that custody only after observing
    the acquired result.  No raw physical-resource lease crosses the return
    boundary.

    Clean release and uncertain abandonment are intentionally separate
    operations.  A dropped unclaimed handoff is still proven pre-effect and is
    clean-released; loss after claim is conservatively quarantined.
    """

    __slots__ = (
        "__weakref__",
        "_creator_pid",
        "_lease_id",
        "_lock",
        "_manager",
        "_manager_token",
        "_operation_id",
        "_owner",
        "_physical_resource_lock_id",
        "_state",
    )

    def __init__(self) -> None:
        object.__setattr__(self, "_creator_pid", os.getpid())
        object.__setattr__(self, "_lease_id", None)
        object.__setattr__(self, "_lock", threading.RLock())
        object.__setattr__(self, "_manager", None)
        object.__setattr__(self, "_manager_token", None)
        object.__setattr__(self, "_operation_id", None)
        object.__setattr__(self, "_owner", None)
        object.__setattr__(self, "_physical_resource_lock_id", None)
        object.__setattr__(self, "_state", "new")

    @property
    def active(self) -> bool:
        if not self._is_creator_process():
            return False
        manager = object.__getattribute__(self, "_manager")
        return manager is not None and manager._physical_handoff_is_active(self)

    @property
    def operation_id(self) -> str:
        self._require_creator_process()
        with self._lock:
            operation_id = self._operation_id
            if type(operation_id) is not str:
                _raise_gate_error(ComputerExecutionProcessGateErrorCode.LEASE_INACTIVE)
            return operation_id

    def claim(self) -> None:
        """Claim exact published custody after observing an acquired result."""

        self._manager_for_operation()._claim_physical_handoff(self)

    def close_proven_pre_t1(self) -> None:
        """Clean-release custody only when the service proves T1 cannot exist."""

        manager = self._manager_for_optional_pre_t1_close()
        if manager is not None:
            manager._close_physical_handoff_proven_pre_t1(self)

    def close_after_confirmed_t2(self) -> None:
        """Clean-release custody only after exact T2 confirmation."""

        self._manager_for_operation()._close_physical_handoff_after_confirmed_t2(self)

    def quarantine_post_t1(self) -> None:
        """Record process quarantine while retaining post-T1 custody."""

        self._manager_for_operation()._quarantine_physical_handoff_post_t1(self)

    def abandon_post_t1(self) -> None:
        """Release already-quarantined post-T1 custody after external fencing."""

        self._manager_for_operation()._abandon_physical_handoff_post_t1(self)

    def _manager_for_operation(self) -> _ProcessGateManager:
        self._require_creator_process()
        with self._lock:
            manager = self._manager
        if manager is None:
            _raise_gate_error(ComputerExecutionProcessGateErrorCode.LEASE_INACTIVE)
        return manager

    def _manager_for_optional_pre_t1_close(
        self,
    ) -> _ProcessGateManager | None:
        self._require_creator_process()
        with self._lock:
            if self._state == "new":
                object.__setattr__(self, "_state", "closed_pre_t1")
                return None
            manager = self._manager
        if manager is None:
            _raise_gate_error(ComputerExecutionProcessGateErrorCode.LEASE_INACTIVE)
        return manager

    def _is_creator_process(self) -> bool:
        return self._creator_pid == os.getpid()

    def _require_creator_process(self) -> None:
        if self._is_creator_process():
            return
        self._invalidate_after_fork_without_locks()
        _raise_gate_error(ComputerExecutionProcessGateErrorCode.FORKED_PROCESS)

    def _invalidate_after_fork_without_locks(self) -> None:
        object.__setattr__(self, "_manager", None)
        object.__setattr__(self, "_manager_token", None)
        object.__setattr__(self, "_lease_id", None)
        object.__setattr__(self, "_state", "forked")

    def __repr__(self) -> str:
        return "<PhysicalResourceGateOperationHandoff redacted>"

    def __setattr__(self, name: str, value: Any) -> Never:
        del name, value
        raise AttributeError("Computer execution process-gate handoffs are immutable.")

    def __copy__(self) -> Never:
        raise TypeError("Computer execution process-gate handoffs are process-local.")

    def __deepcopy__(self, memo: dict[int, Any]) -> Never:
        del memo
        raise TypeError("Computer execution process-gate handoffs are process-local.")

    def __reduce__(self) -> Never:
        raise TypeError("Computer execution process-gate handoffs are not serializable.")

    def __reduce_ex__(self, protocol: int) -> Never:
        del protocol
        raise TypeError("Computer execution process-gate handoffs are not serializable.")

    def __del__(self) -> None:
        with suppress(BaseException):
            if not self._is_creator_process():
                self._invalidate_after_fork_without_locks()
                return
            manager = object.__getattribute__(self, "_manager")
            if manager is not None:
                manager._finalize_physical_handoff(self)


@dataclass(frozen=True, slots=True, repr=False)
class PhysicalResourceGateAcquireResult:
    state: PhysicalResourceGateAcquireState

    def __post_init__(self) -> None:
        if type(self.state) is not PhysicalResourceGateAcquireState:
            raise TypeError("state must be a PhysicalResourceGateAcquireState.")

    def __repr__(self) -> str:
        return f"<PhysicalResourceGateAcquireResult state={self.state.value!r}>"

    def __reduce_ex__(self, protocol: int) -> Never:
        del protocol
        raise TypeError("Computer execution process-gate results are not serializable.")


class ComputerExecutionProcessGateShutdownFinalizer:
    """Stable manager-issued authority for owner-neutral shutdown cleanup."""

    __slots__ = ("_creator_pid", "_manager", "_manager_token")

    def __init__(
        self,
        *,
        manager: _ProcessGateManager,
        manager_token: object,
    ) -> None:
        object.__setattr__(self, "_creator_pid", os.getpid())
        object.__setattr__(self, "_manager", manager)
        object.__setattr__(self, "_manager_token", manager_token)

    def close_http_idempotency(
        self,
        lease: HttpIdempotencyGateLease,
    ) -> None:
        self._manager._shutdown_close_http_lease(self, lease)

    def close_physical_proven_pre_t1(
        self,
        handoff: PhysicalResourceGateOperationHandoff,
    ) -> None:
        self._manager._shutdown_close_physical_proven_pre_t1(self, handoff)

    def close_physical_after_confirmed_t2(
        self,
        handoff: PhysicalResourceGateOperationHandoff,
    ) -> None:
        self._manager._shutdown_close_physical_after_confirmed_t2(self, handoff)

    def quarantine_physical_post_t1(
        self,
        handoff: PhysicalResourceGateOperationHandoff,
    ) -> None:
        self._manager._shutdown_quarantine_physical_post_t1(self, handoff)

    def abandon_physical_post_t1(
        self,
        handoff: PhysicalResourceGateOperationHandoff,
    ) -> None:
        self._manager._shutdown_abandon_physical_post_t1(self, handoff)

    def _is_creator_process(self) -> bool:
        return self._creator_pid == os.getpid()

    def __repr__(self) -> str:
        return "<ComputerExecutionProcessGateShutdownFinalizer redacted>"

    def __setattr__(self, name: str, value: Any) -> Never:
        del name, value
        raise AttributeError("Computer execution shutdown finalizers are immutable.")

    def __copy__(self) -> Never:
        raise TypeError("Computer execution shutdown finalizers are process-local.")

    def __deepcopy__(self, memo: dict[int, Any]) -> Never:
        del memo
        raise TypeError("Computer execution shutdown finalizers are process-local.")

    def __reduce__(self) -> Never:
        raise TypeError("Computer execution shutdown finalizers are not serializable.")

    def __reduce_ex__(self, protocol: int) -> Never:
        del protocol
        raise TypeError("Computer execution shutdown finalizers are not serializable.")


@dataclass(frozen=True, slots=True, repr=False)
class ComputerExecutionProcessGateShutdownResult:
    state: ComputerExecutionProcessGateShutdownState
    active_http_leases: int
    active_physical_leases: int
    newly_quarantined_physical_resources: int

    def __post_init__(self) -> None:
        if type(self.state) is not ComputerExecutionProcessGateShutdownState:
            raise TypeError("state must be a ComputerExecutionProcessGateShutdownState.")
        for field_name in (
            "active_http_leases",
            "active_physical_leases",
            "newly_quarantined_physical_resources",
        ):
            value = getattr(self, field_name)
            if type(value) is not int or value < 0:
                raise TypeError("Process-gate shutdown counts must be non-negative integers.")
        expected_state = (
            ComputerExecutionProcessGateShutdownState.COMPLETE
            if self.active_http_leases == 0 and self.active_physical_leases == 0
            else ComputerExecutionProcessGateShutdownState.INCOMPLETE
        )
        if self.state is not expected_state:
            raise TypeError("Process-gate shutdown state and active counts are incoherent.")

    def __repr__(self) -> str:
        return f"<ComputerExecutionProcessGateShutdownResult state={self.state.value!r}>"

    def __reduce_ex__(self, protocol: int) -> Never:
        del protocol
        raise TypeError("Computer execution process-gate results are not serializable.")


def _owners_share_execution_lane(
    first: _LeaseOwner,
    second: _LeaseOwner,
) -> bool:
    return first.process_id == second.process_id and (
        first.thread_id == second.thread_id or first.context_marker is second.context_marker
    )


def _raise_gate_error(code: ComputerExecutionProcessGateErrorCode) -> Never:
    raise ComputerExecutionProcessGateError(code)


def _require_http_gate_key(
    *,
    scope: CommandIdempotencyScope,
    idempotency_key: str,
) -> _HttpGateKey:
    if type(scope) is not CommandIdempotencyScope or type(idempotency_key) is not str:
        _raise_gate_error(ComputerExecutionProcessGateErrorCode.INVALID_ARGUMENT)
    try:
        scope_snapshot = CommandIdempotencyScope(
            command_name=scope.command_name,
            command_origin=scope.command_origin,
            authority_scope=scope.authority_scope,
            caller_plugin_id=scope.caller_plugin_id,
            capability_name=scope.capability_name,
            requested_provider_id=scope.requested_provider_id,
            profile_namespace=scope.profile_namespace,
        )
        key = validate_idempotency_key(idempotency_key)
    except AttributeError, CommandIdempotencyValidationError:
        _raise_gate_error(ComputerExecutionProcessGateErrorCode.INVALID_ARGUMENT)
    if scope_snapshot != scope:
        _raise_gate_error(ComputerExecutionProcessGateErrorCode.INVALID_ARGUMENT)
    return _HttpGateKey(scope=scope_snapshot, idempotency_key=key)


def _require_physical_resource_lock_id(value: str) -> str:
    if (
        type(value) is not str
        or not value.startswith(_SHA256_PREFIX)
        or len(value) != len(_SHA256_PREFIX) + _SHA256_HEX_LENGTH
        or any(character not in _LOWERCASE_HEX for character in value[len(_SHA256_PREFIX) :])
    ):
        _raise_gate_error(ComputerExecutionProcessGateErrorCode.INVALID_ARGUMENT)
    return value


def _require_operation_id(value: str) -> str:
    if type(value) is not str or len(value) != 36:
        _raise_gate_error(ComputerExecutionProcessGateErrorCode.INVALID_ARGUMENT)
    try:
        parsed = UUID(value)
    except AttributeError, ValueError:
        _raise_gate_error(ComputerExecutionProcessGateErrorCode.INVALID_ARGUMENT)
    if str(parsed) != value or parsed.variant != RFC_4122:
        _raise_gate_error(ComputerExecutionProcessGateErrorCode.INVALID_ARGUMENT)
    return value


def _require_optional_timeout(value: float | None) -> float | None:
    if value is None:
        return None
    return _require_required_timeout(value)


def _require_required_timeout(value: float) -> float:
    if type(value) not in (int, float):
        _raise_gate_error(ComputerExecutionProcessGateErrorCode.INVALID_ARGUMENT)
    try:
        timeout = float(value)
    except OverflowError:
        _raise_gate_error(ComputerExecutionProcessGateErrorCode.INVALID_ARGUMENT)
    if not math.isfinite(timeout) or timeout < 0 or timeout > threading.TIMEOUT_MAX:
        _raise_gate_error(ComputerExecutionProcessGateErrorCode.INVALID_ARGUMENT)
    return timeout

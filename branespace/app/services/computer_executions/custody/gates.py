from __future__ import annotations

import os
import threading
import time
from contextvars import ContextVar
from typing import Any
from weakref import ReferenceType, ref

from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyScope,
)

from .primitives import (
    ComputerExecutionProcessGateError,
    ComputerExecutionProcessGateErrorCode,
    ComputerExecutionProcessGateShutdownFinalizer,
    ComputerExecutionProcessGateShutdownResult,
    ComputerExecutionProcessGateShutdownState,
    HttpIdempotencyGateLease,
    PhysicalResourceGateAcquireResult,
    PhysicalResourceGateAcquireState,
    PhysicalResourceGateOperationHandoff,
    _HttpGateKey,
    _HttpGateSlot,
    _LeaseOwner,
    _owners_share_execution_lane,
    _PhysicalGateSlot,
    _raise_gate_error,
    _require_http_gate_key,
    _require_operation_id,
    _require_optional_timeout,
    _require_physical_resource_lock_id,
    _require_required_timeout,
)

_HTTP_GATE_RECHECK_SECONDS = 0.05
_OWNER_CONTEXT_MARKER: ContextVar[object | None] = ContextVar(
    "computer_execution_process_gate_owner",
    default=None,
)


class ComputerExecutionProcessGates:
    """Owns the two disjoint process-local execution admission namespaces."""

    def __init__(self) -> None:
        self._process_id = os.getpid()
        self._condition = threading.Condition(threading.RLock())
        self._manager_token = object()
        self._accepting_acquisitions = True
        self._http_slots: dict[_HttpGateKey, _HttpGateSlot] = {}
        self._physical_slots: dict[str, _PhysicalGateSlot] = {}
        self._quarantined_physical_resources: dict[str, str] = {}
        self._orphaned_http_slots: set[tuple[_HttpGateKey, object]] = set()
        self._orphaned_physical_slots: dict[tuple[str, object], bool] = {}
        self._shutdown_result: ComputerExecutionProcessGateShutdownResult | None = None
        self._shutdown_finalizer = ComputerExecutionProcessGateShutdownFinalizer(
            manager=self,
            manager_token=self._manager_token,
        )

    def __repr__(self) -> str:
        return "<ComputerExecutionProcessGates redacted>"

    def acquire_http_idempotency(
        self,
        *,
        scope: CommandIdempotencyScope,
        idempotency_key: str,
        timeout_seconds: float | None = None,
    ) -> HttpIdempotencyGateLease:
        key = _require_http_gate_key(scope=scope, idempotency_key=idempotency_key)
        timeout = _require_optional_timeout(timeout_seconds)
        deadline = None if timeout is None else time.monotonic() + timeout
        self._require_origin_process_unlocked()
        owner = self._current_owner()

        with self._condition:
            self._require_origin_process_locked()
            self._drain_orphaned_slots_locked()
            self._require_accepting_locked()
            if self._owner_has_physical_lease_locked(owner):
                _raise_gate_error(ComputerExecutionProcessGateErrorCode.ORDER_VIOLATION)

            while key in self._http_slots:
                slot = self._http_slots[key]
                if _owners_share_execution_lane(slot.owner, owner):
                    _raise_gate_error(ComputerExecutionProcessGateErrorCode.REENTRANT_ACQUISITION)
                remaining = _remaining_seconds(deadline)
                if remaining == 0.0:
                    _raise_gate_error(ComputerExecutionProcessGateErrorCode.WAIT_TIMEOUT)
                recheck_seconds = (
                    _HTTP_GATE_RECHECK_SECONDS
                    if remaining is None
                    else min(remaining, _HTTP_GATE_RECHECK_SECONDS)
                )
                self._condition.wait(recheck_seconds)
                self._require_origin_process_locked()
                self._drain_orphaned_slots_locked()
                self._require_accepting_locked()
                if self._owner_has_physical_lease_locked(owner):
                    _raise_gate_error(ComputerExecutionProcessGateErrorCode.ORDER_VIOLATION)

            lease_id = object()
            lease = HttpIdempotencyGateLease(
                _manager=self,
                _key=key,
                _lease_id=lease_id,
                _owner=owner,
            )
            self._http_slots[key] = _HttpGateSlot(
                lease_id=lease_id,
                owner=owner,
                handle_ref=ref(lease, self._dead_slot_handle_collected),
            )
            return lease

    def try_acquire_physical_resource(
        self,
        *,
        physical_resource_lock_id: str,
        operation_id: str,
        handoff: PhysicalResourceGateOperationHandoff,
        http_idempotency_lease: HttpIdempotencyGateLease | None = None,
    ) -> PhysicalResourceGateAcquireResult:
        physical_lock_id = _require_physical_resource_lock_id(physical_resource_lock_id)
        canonical_operation_id = _require_operation_id(operation_id)
        self._require_origin_process_unlocked()
        owner = self._current_owner()
        self._bind_physical_handoff(
            handoff=handoff,
            owner=owner,
            physical_resource_lock_id=physical_lock_id,
            operation_id=canonical_operation_id,
        )

        with self._condition:
            self._require_origin_process_locked()
            self._drain_orphaned_slots_locked()
            self._require_accepting_locked()
            if http_idempotency_lease is not None:
                self._require_http_lease_owner_locked(http_idempotency_lease, owner)
            if physical_lock_id in self._quarantined_physical_resources:
                self._publish_denied_physical_handoff_locked(
                    handoff,
                    state=PhysicalResourceGateAcquireState.QUARANTINED,
                )
                return PhysicalResourceGateAcquireResult(
                    state=PhysicalResourceGateAcquireState.QUARANTINED,
                )
            if physical_lock_id in self._physical_slots:
                self._publish_denied_physical_handoff_locked(
                    handoff,
                    state=PhysicalResourceGateAcquireState.BUSY,
                )
                return PhysicalResourceGateAcquireResult(
                    state=PhysicalResourceGateAcquireState.BUSY,
                )

            result = PhysicalResourceGateAcquireResult(
                state=PhysicalResourceGateAcquireState.ACQUIRED,
            )
            lease_id = object()
            self._deposit_physical_handoff_locked(
                handoff,
                lease_id=lease_id,
            )
            try:
                self._physical_slots[physical_lock_id] = _PhysicalGateSlot(
                    lease_id=lease_id,
                    owner=owner,
                    operation_id=canonical_operation_id,
                    handle_ref=ref(handoff, self._dead_slot_handle_collected),
                    quarantine_on_orphan=False,
                )
                self._publish_acquired_physical_handoff_locked(handoff)
            except BaseException:
                slot = self._physical_slots.get(physical_lock_id)
                try:
                    if (
                        slot is not None
                        and slot.lease_id is lease_id
                        and slot.handle_ref() is handoff
                    ):
                        del self._physical_slots[physical_lock_id]
                    self._close_unpublished_physical_handoff_locked(handoff)
                finally:
                    self._condition.notify_all()
                raise
            return result

    def is_physical_resource_quarantined(
        self,
        *,
        physical_resource_lock_id: str,
    ) -> bool:
        return (
            self.quarantined_operation_id(physical_resource_lock_id=physical_resource_lock_id)
            is not None
        )

    def quarantined_operation_id(
        self,
        *,
        physical_resource_lock_id: str,
    ) -> str | None:
        physical_lock_id = _require_physical_resource_lock_id(physical_resource_lock_id)
        self._require_origin_process_unlocked()
        with self._condition:
            self._require_origin_process_locked()
            return self._quarantined_physical_resources.get(physical_lock_id)

    def has_active_work(self) -> bool:
        """Observe custody without revoking acquisition or settling orphaned work."""
        self._require_origin_process_unlocked()
        with self._condition:
            self._require_origin_process_locked()
            return bool(self._http_slots or self._physical_slots)

    def begin_shutdown(self) -> ComputerExecutionProcessGateShutdownFinalizer:
        self._require_origin_process_unlocked()
        with self._condition:
            self._require_origin_process_locked()
            self._accepting_acquisitions = False
            self._drain_orphaned_slots_locked()
            self._condition.notify_all()
            return self._shutdown_finalizer

    def finish_shutdown(
        self,
        *,
        timeout_seconds: float,
    ) -> ComputerExecutionProcessGateShutdownResult:
        """Drain active leases once, allowing later calls to observe completion.

        An incomplete result is a bounded snapshot rather than a terminal cached
        answer. Physical-resource quarantine remains monotonic across retries.
        A complete result is terminal because shutdown permanently fences new
        acquisitions.
        """
        timeout = _require_required_timeout(timeout_seconds)
        deadline = time.monotonic() + timeout

        self._require_origin_process_unlocked()
        with self._condition:
            self._require_origin_process_locked()
            self._accepting_acquisitions = False
            self._drain_orphaned_slots_locked()
            self._condition.notify_all()
            while self._shutdown_result is None and (self._http_slots or self._physical_slots):
                remaining = _remaining_seconds(deadline)
                if remaining == 0.0:
                    break
                self._condition.wait(remaining)
                self._drain_orphaned_slots_locked()
            if self._shutdown_result is not None:
                return self._shutdown_result

            active_http = len(self._http_slots)
            active_physical = len(self._physical_slots)
            previously_quarantined = len(self._quarantined_physical_resources)
            for physical_lock_id, slot in self._physical_slots.items():
                self._quarantined_physical_resources.setdefault(
                    physical_lock_id,
                    slot.operation_id,
                )
            newly_quarantined = len(self._quarantined_physical_resources) - previously_quarantined
            state = (
                ComputerExecutionProcessGateShutdownState.COMPLETE
                if active_http == 0 and active_physical == 0
                else ComputerExecutionProcessGateShutdownState.INCOMPLETE
            )
            result = ComputerExecutionProcessGateShutdownResult(
                state=state,
                active_http_leases=active_http,
                active_physical_leases=active_physical,
                newly_quarantined_physical_resources=newly_quarantined,
            )
            if state is ComputerExecutionProcessGateShutdownState.COMPLETE:
                self._shutdown_result = result
            self._condition.notify_all()
            return result

    def _current_owner(self) -> _LeaseOwner:
        context_marker = _OWNER_CONTEXT_MARKER.get()
        if context_marker is None:
            context_marker = object()
            _OWNER_CONTEXT_MARKER.set(context_marker)
        return _LeaseOwner(
            process_id=os.getpid(),
            thread_id=threading.get_ident(),
            context_marker=context_marker,
        )

    def _owner_has_physical_lease_locked(self, owner: _LeaseOwner) -> bool:
        return any(
            _owners_share_execution_lane(slot.owner, owner)
            for slot in self._physical_slots.values()
        )

    def _require_origin_process_locked(self) -> None:
        self._require_origin_process_unlocked()

    def _require_origin_process_unlocked(self) -> None:
        if os.getpid() != self._process_id:
            _raise_gate_error(ComputerExecutionProcessGateErrorCode.FORKED_PROCESS)

    def _require_accepting_locked(self) -> None:
        if not self._accepting_acquisitions:
            _raise_gate_error(ComputerExecutionProcessGateErrorCode.SHUTTING_DOWN)

    def _require_http_lease_owner(
        self,
        lease: HttpIdempotencyGateLease,
    ) -> None:
        self._require_origin_process_unlocked()
        with self._condition:
            self._require_origin_process_locked()
            self._require_http_lease_owner_locked(lease, self._current_owner())

    def _require_http_lease_owner_locked(
        self,
        lease: HttpIdempotencyGateLease,
        owner: _LeaseOwner,
    ) -> _HttpGateSlot:
        if type(lease) is not HttpIdempotencyGateLease or lease._manager is not self:
            _raise_gate_error(ComputerExecutionProcessGateErrorCode.FOREIGN_LEASE)
        slot = self._http_slots.get(lease._key)
        if slot is None or slot.lease_id is not lease._lease_id or slot.handle_ref() is not lease:
            _raise_gate_error(ComputerExecutionProcessGateErrorCode.LEASE_INACTIVE)
        if slot.owner != owner or lease._owner != owner:
            _raise_gate_error(ComputerExecutionProcessGateErrorCode.FOREIGN_OWNER)
        return slot

    def _bind_physical_handoff(
        self,
        *,
        handoff: PhysicalResourceGateOperationHandoff,
        owner: _LeaseOwner,
        physical_resource_lock_id: str,
        operation_id: str,
    ) -> None:
        if type(handoff) is not PhysicalResourceGateOperationHandoff:
            _raise_gate_error(ComputerExecutionProcessGateErrorCode.FOREIGN_LEASE)
        handoff._require_creator_process()
        with handoff._lock:
            if handoff._manager is not None:
                code = (
                    ComputerExecutionProcessGateErrorCode.LEASE_INACTIVE
                    if handoff._manager is self
                    else ComputerExecutionProcessGateErrorCode.FOREIGN_LEASE
                )
                _raise_gate_error(code)
            if handoff._state != "new":
                _raise_gate_error(ComputerExecutionProcessGateErrorCode.LEASE_INACTIVE)
            object.__setattr__(handoff, "_manager", self)
            object.__setattr__(handoff, "_manager_token", self._manager_token)
            object.__setattr__(handoff, "_owner", owner)
            object.__setattr__(
                handoff,
                "_physical_resource_lock_id",
                physical_resource_lock_id,
            )
            object.__setattr__(handoff, "_operation_id", operation_id)
            object.__setattr__(handoff, "_state", "bound")

    def _publish_denied_physical_handoff_locked(
        self,
        handoff: PhysicalResourceGateOperationHandoff,
        *,
        state: PhysicalResourceGateAcquireState,
    ) -> None:
        with handoff._lock:
            self._require_bound_physical_handoff_identity_locked(handoff)
            if state is PhysicalResourceGateAcquireState.BUSY:
                terminal_state = "denied_busy"
            elif state is PhysicalResourceGateAcquireState.QUARANTINED:
                terminal_state = "denied_quarantined"
            else:
                _raise_gate_error(ComputerExecutionProcessGateErrorCode.LEASE_INACTIVE)
            object.__setattr__(handoff, "_state", terminal_state)

    def _deposit_physical_handoff_locked(
        self,
        handoff: PhysicalResourceGateOperationHandoff,
        *,
        lease_id: object,
    ) -> None:
        with handoff._lock:
            self._require_bound_physical_handoff_identity_locked(handoff)
            if handoff._lease_id is not None:
                _raise_gate_error(ComputerExecutionProcessGateErrorCode.LEASE_INACTIVE)
            object.__setattr__(handoff, "_lease_id", lease_id)
            object.__setattr__(handoff, "_state", "deposited")

    def _publish_acquired_physical_handoff_locked(
        self,
        handoff: PhysicalResourceGateOperationHandoff,
    ) -> None:
        with handoff._lock:
            self._require_physical_handoff_manager_identity_locked(handoff)
            if handoff._state != "deposited" or handoff._lease_id is None:
                _raise_gate_error(ComputerExecutionProcessGateErrorCode.LEASE_INACTIVE)
            object.__setattr__(handoff, "_state", "published")

    def _close_unpublished_physical_handoff_locked(
        self,
        handoff: PhysicalResourceGateOperationHandoff,
    ) -> None:
        with handoff._lock:
            self._require_physical_handoff_manager_identity_locked(handoff)
            if handoff._state not in {"bound", "deposited", "published"}:
                return
            object.__setattr__(handoff, "_lease_id", None)
            object.__setattr__(handoff, "_state", "closed_pre_t1")

    def _require_bound_physical_handoff_identity_locked(
        self,
        handoff: PhysicalResourceGateOperationHandoff,
    ) -> None:
        self._require_physical_handoff_manager_identity_locked(handoff)
        if (
            handoff._state != "bound"
            or handoff._owner is None
            or type(handoff._physical_resource_lock_id) is not str
            or type(handoff._operation_id) is not str
        ):
            _raise_gate_error(ComputerExecutionProcessGateErrorCode.LEASE_INACTIVE)

    def _require_physical_handoff_manager_identity_locked(
        self,
        handoff: PhysicalResourceGateOperationHandoff,
    ) -> None:
        if (
            type(handoff) is not PhysicalResourceGateOperationHandoff
            or handoff._manager is not self
            or handoff._manager_token is not self._manager_token
        ):
            _raise_gate_error(ComputerExecutionProcessGateErrorCode.FOREIGN_LEASE)

    def _physical_handoff_snapshot_locked(
        self,
        handoff: PhysicalResourceGateOperationHandoff,
        *,
        owner: _LeaseOwner | None,
    ) -> tuple[str, str, str, object | None, _LeaseOwner]:
        if type(handoff) is not PhysicalResourceGateOperationHandoff:
            _raise_gate_error(ComputerExecutionProcessGateErrorCode.FOREIGN_LEASE)
        with handoff._lock:
            self._require_physical_handoff_manager_identity_locked(handoff)
            physical_lock_id = handoff._physical_resource_lock_id
            operation_id = handoff._operation_id
            handoff_owner = handoff._owner
            if (
                type(physical_lock_id) is not str
                or type(operation_id) is not str
                or type(handoff_owner) is not _LeaseOwner
            ):
                _raise_gate_error(ComputerExecutionProcessGateErrorCode.LEASE_INACTIVE)
            if owner is not None and handoff_owner != owner:
                _raise_gate_error(ComputerExecutionProcessGateErrorCode.FOREIGN_OWNER)
            return (
                handoff._state,
                physical_lock_id,
                operation_id,
                handoff._lease_id,
                handoff_owner,
            )

    def _active_physical_handoff_slot_locked(
        self,
        handoff: PhysicalResourceGateOperationHandoff,
        *,
        owner: _LeaseOwner | None,
        allowed_states: frozenset[str],
    ) -> tuple[_PhysicalGateSlot, str, str]:
        state, physical_lock_id, operation_id, lease_id, handoff_owner = (
            self._physical_handoff_snapshot_locked(handoff, owner=owner)
        )
        if state not in allowed_states or lease_id is None:
            _raise_gate_error(ComputerExecutionProcessGateErrorCode.LEASE_INACTIVE)
        slot = self._physical_slots.get(physical_lock_id)
        if (
            slot is None
            or slot.lease_id is not lease_id
            or slot.owner != handoff_owner
            or slot.operation_id != operation_id
            or slot.handle_ref() is not handoff
        ):
            _raise_gate_error(ComputerExecutionProcessGateErrorCode.LEASE_INACTIVE)
        return slot, physical_lock_id, state

    def _claim_physical_handoff(
        self,
        handoff: PhysicalResourceGateOperationHandoff,
    ) -> None:
        self._require_origin_process_unlocked()
        with self._condition:
            self._require_origin_process_locked()
            slot, _physical_lock_id, _state = self._active_physical_handoff_slot_locked(
                handoff,
                owner=self._current_owner(),
                allowed_states=frozenset({"published"}),
            )
            slot.quarantine_on_orphan = True
            with handoff._lock:
                object.__setattr__(handoff, "_state", "claimed")

    def _close_physical_handoff_proven_pre_t1(
        self,
        handoff: PhysicalResourceGateOperationHandoff,
    ) -> None:
        self._require_origin_process_unlocked()
        with self._condition:
            self._require_origin_process_locked()
            self._close_physical_handoff_clean_locked(
                handoff,
                owner=self._current_owner(),
                terminal_state="closed_pre_t1",
                permitted_states=frozenset(
                    {
                        "bound",
                        "deposited",
                        "published",
                        "claimed",
                        "denied_busy",
                        "denied_quarantined",
                    }
                ),
            )

    def _close_physical_handoff_after_confirmed_t2(
        self,
        handoff: PhysicalResourceGateOperationHandoff,
    ) -> None:
        self._require_origin_process_unlocked()
        with self._condition:
            self._require_origin_process_locked()
            self._close_physical_handoff_clean_locked(
                handoff,
                owner=self._current_owner(),
                terminal_state="closed_confirmed_t2",
                permitted_states=frozenset({"claimed"}),
            )

    def _close_physical_handoff_clean_locked(
        self,
        handoff: PhysicalResourceGateOperationHandoff,
        *,
        owner: _LeaseOwner | None,
        terminal_state: str,
        permitted_states: frozenset[str],
    ) -> None:
        state, physical_lock_id, _operation_id, lease_id, _handoff_owner = (
            self._physical_handoff_snapshot_locked(handoff, owner=owner)
        )
        closing_state = (
            "closing_pre_t1" if terminal_state == "closed_pre_t1" else "closing_confirmed_t2"
        )
        if state == terminal_state:
            return
        if state == closing_state:
            slot = self._physical_slots.get(physical_lock_id)
            if slot is not None and slot.lease_id is lease_id and slot.handle_ref() is handoff:
                slot.quarantine_on_orphan = False
                self._release_physical_slot_locked(
                    physical_resource_lock_id=physical_lock_id,
                    slot=slot,
                )
            with handoff._lock:
                object.__setattr__(handoff, "_lease_id", None)
                object.__setattr__(handoff, "_state", terminal_state)
            self._condition.notify_all()
            return
        if state not in permitted_states:
            _raise_gate_error(ComputerExecutionProcessGateErrorCode.LEASE_INACTIVE)
        if state in {"bound", "denied_busy", "denied_quarantined"} or (
            state == "deposited" and physical_lock_id not in self._physical_slots
        ):
            with handoff._lock:
                object.__setattr__(handoff, "_lease_id", None)
                object.__setattr__(handoff, "_state", terminal_state)
            return
        slot = self._physical_slots.get(physical_lock_id)
        if slot is None or slot.lease_id is not lease_id or slot.handle_ref() is not handoff:
            _raise_gate_error(ComputerExecutionProcessGateErrorCode.LEASE_INACTIVE)
        slot.quarantine_on_orphan = False
        with handoff._lock:
            object.__setattr__(handoff, "_state", closing_state)
        self._release_physical_slot_locked(
            physical_resource_lock_id=physical_lock_id,
            slot=slot,
        )
        with handoff._lock:
            object.__setattr__(handoff, "_lease_id", None)
            object.__setattr__(handoff, "_state", terminal_state)
        self._condition.notify_all()

    def _quarantine_physical_handoff_post_t1(
        self,
        handoff: PhysicalResourceGateOperationHandoff,
    ) -> None:
        self._require_origin_process_unlocked()
        with self._condition:
            self._require_origin_process_locked()
            self._quarantine_physical_handoff_post_t1_locked(
                handoff,
                owner=self._current_owner(),
            )

    def _quarantine_physical_handoff_post_t1_locked(
        self,
        handoff: PhysicalResourceGateOperationHandoff,
        *,
        owner: _LeaseOwner | None,
    ) -> None:
        state, physical_lock_id, operation_id, _lease_id, _handoff_owner = (
            self._physical_handoff_snapshot_locked(handoff, owner=owner)
        )
        if state == "quarantined_post_t1":
            return
        slot, _physical_lock_id, _state = self._active_physical_handoff_slot_locked(
            handoff,
            owner=owner,
            allowed_states=frozenset({"claimed"}),
        )
        slot.quarantine_on_orphan = True
        existing_operation_id = self._quarantined_physical_resources.setdefault(
            physical_lock_id,
            operation_id,
        )
        if existing_operation_id != operation_id:
            _raise_gate_error(ComputerExecutionProcessGateErrorCode.LEASE_INACTIVE)
        with handoff._lock:
            object.__setattr__(handoff, "_state", "quarantined_post_t1")
        self._condition.notify_all()

    def _abandon_physical_handoff_post_t1(
        self,
        handoff: PhysicalResourceGateOperationHandoff,
    ) -> None:
        self._require_origin_process_unlocked()
        with self._condition:
            self._require_origin_process_locked()
            self._abandon_physical_handoff_post_t1_locked(
                handoff,
                owner=self._current_owner(),
            )

    def _abandon_physical_handoff_post_t1_locked(
        self,
        handoff: PhysicalResourceGateOperationHandoff,
        *,
        owner: _LeaseOwner | None,
    ) -> None:
        state, physical_lock_id, operation_id, lease_id, _handoff_owner = (
            self._physical_handoff_snapshot_locked(handoff, owner=owner)
        )
        if state == "abandoned_post_t1":
            return
        if state == "abandoning_post_t1":
            slot = self._physical_slots.get(physical_lock_id)
            if slot is not None and slot.lease_id is lease_id and slot.handle_ref() is handoff:
                slot.quarantine_on_orphan = True
                self._release_physical_slot_locked(
                    physical_resource_lock_id=physical_lock_id,
                    slot=slot,
                )
            with handoff._lock:
                object.__setattr__(handoff, "_lease_id", None)
                object.__setattr__(handoff, "_state", "abandoned_post_t1")
            self._condition.notify_all()
            return
        slot, _physical_lock_id, _state = self._active_physical_handoff_slot_locked(
            handoff,
            owner=owner,
            allowed_states=frozenset({"quarantined_post_t1"}),
        )
        if self._quarantined_physical_resources.get(physical_lock_id) != operation_id:
            _raise_gate_error(ComputerExecutionProcessGateErrorCode.LEASE_INACTIVE)
        slot.quarantine_on_orphan = True
        with handoff._lock:
            object.__setattr__(handoff, "_state", "abandoning_post_t1")
        self._release_physical_slot_locked(
            physical_resource_lock_id=physical_lock_id,
            slot=slot,
        )
        with handoff._lock:
            object.__setattr__(handoff, "_lease_id", None)
            object.__setattr__(handoff, "_state", "abandoned_post_t1")
        self._condition.notify_all()

    def _http_lease_is_active(self, lease: HttpIdempotencyGateLease) -> bool:
        if os.getpid() != self._process_id or lease._manager is not self:
            return False
        with self._condition:
            slot = self._http_slots.get(lease._key)
            return (
                slot is not None and slot.lease_id is lease._lease_id and slot.handle_ref() is lease
            )

    def _physical_handoff_is_active(
        self,
        handoff: PhysicalResourceGateOperationHandoff,
    ) -> bool:
        if os.getpid() != self._process_id:
            return False
        with self._condition:
            try:
                _state, physical_lock_id, _operation_id, lease_id, _owner = (
                    self._physical_handoff_snapshot_locked(handoff, owner=None)
                )
            except ComputerExecutionProcessGateError:
                return False
            slot = self._physical_slots.get(physical_lock_id)
            return (
                slot is not None
                and lease_id is not None
                and slot.lease_id is lease_id
                and slot.handle_ref() is handoff
            )

    def _close_http_lease(self, lease: HttpIdempotencyGateLease) -> None:
        self._require_origin_process_unlocked()
        with self._condition:
            self._require_origin_process_locked()
            slot = self._require_http_lease_owner_locked(lease, self._current_owner())
            self._release_http_slot_locked(key=lease._key, slot=slot)
            self._orphaned_http_slots.discard((lease._key, lease._lease_id))
            self._condition.notify_all()

    def _retain_orphaned_http_lease(self, lease: HttpIdempotencyGateLease) -> None:
        if os.getpid() != self._process_id or lease._manager is not self:
            return
        with self._condition:
            slot = self._http_slots.get(lease._key)
            if (
                slot is None
                or slot.lease_id is not lease._lease_id
                or slot.handle_ref() is not lease
            ):
                return
            self._orphaned_http_slots.add((lease._key, lease._lease_id))
            self._drain_orphaned_http_slots_locked()
            self._condition.notify_all()

    def _finalize_physical_handoff(
        self,
        handoff: PhysicalResourceGateOperationHandoff,
    ) -> None:
        if os.getpid() != self._process_id:
            return
        with self._condition:
            try:
                state, physical_lock_id, _operation_id, lease_id, _owner = (
                    self._physical_handoff_snapshot_locked(handoff, owner=None)
                )
            except ComputerExecutionProcessGateError:
                return
            if state in {
                "closed_pre_t1",
                "closed_confirmed_t2",
                "abandoned_post_t1",
                "forked",
            }:
                return
            slot = self._physical_slots.get(physical_lock_id)
            if slot is None or slot.lease_id is not lease_id or slot.handle_ref() is not handoff:
                return
            quarantine = slot.quarantine_on_orphan
            orphan_key = (physical_lock_id, lease_id)
            self._orphaned_physical_slots[orphan_key] = (
                self._orphaned_physical_slots.get(orphan_key, False) or quarantine
            )
            self._drain_orphaned_physical_slots_locked()
            self._condition.notify_all()

    def _dead_slot_handle_collected(
        self,
        handle_ref: ReferenceType[Any],
    ) -> None:
        del handle_ref
        try:
            if os.getpid() != self._process_id:
                return
            with self._condition:
                self._drain_orphaned_slots_locked()
                self._condition.notify_all()
        except BaseException:
            return

    def _drain_orphaned_slots_locked(self) -> None:
        self._observe_dead_slot_handles_locked()
        http_mutated = self._drain_orphaned_http_slots_locked()
        physical_mutated = self._drain_orphaned_physical_slots_locked()
        if http_mutated or physical_mutated:
            self._condition.notify_all()

    def _observe_dead_slot_handles_locked(self) -> None:
        for key, slot in tuple(self._http_slots.items()):
            if slot.handle_ref() is None:
                self._orphaned_http_slots.add((key, slot.lease_id))
        for physical_lock_id, slot in tuple(self._physical_slots.items()):
            if slot.handle_ref() is None:
                orphan_key = (physical_lock_id, slot.lease_id)
                self._orphaned_physical_slots[orphan_key] = (
                    self._orphaned_physical_slots.get(orphan_key, False)
                    or slot.quarantine_on_orphan
                )

    def _drain_orphaned_http_slots_locked(self) -> bool:
        mutated = False
        for key, lease_id in tuple(self._orphaned_http_slots):
            slot = self._http_slots.get(key)
            if slot is None or slot.lease_id is not lease_id:
                self._orphaned_http_slots.discard((key, lease_id))
                continue
            try:
                self._release_http_slot_locked(key=key, slot=slot)
            except BaseException:
                if self._http_slots.get(key) is not slot:
                    mutated = True
                    self._orphaned_http_slots.discard((key, lease_id))
                continue
            mutated = True
            self._orphaned_http_slots.discard((key, lease_id))
        return mutated

    def _drain_orphaned_physical_slots_locked(self) -> bool:
        mutated = False
        for orphan_key, quarantine in tuple(self._orphaned_physical_slots.items()):
            physical_lock_id, lease_id = orphan_key
            slot = self._physical_slots.get(physical_lock_id)
            if slot is None or slot.lease_id is not lease_id:
                self._orphaned_physical_slots.pop(orphan_key, None)
                continue
            try:
                if quarantine:
                    self._quarantined_physical_resources.setdefault(
                        physical_lock_id,
                        slot.operation_id,
                    )
                self._release_physical_slot_locked(
                    physical_resource_lock_id=physical_lock_id,
                    slot=slot,
                )
            except BaseException:
                if self._physical_slots.get(physical_lock_id) is not slot:
                    mutated = True
                    self._orphaned_physical_slots.pop(orphan_key, None)
                continue
            mutated = True
            self._orphaned_physical_slots.pop(orphan_key, None)
        return mutated

    def _require_shutdown_finalizer_locked(
        self,
        finalizer: ComputerExecutionProcessGateShutdownFinalizer,
    ) -> None:
        if (
            type(finalizer) is not ComputerExecutionProcessGateShutdownFinalizer
            or finalizer is not self._shutdown_finalizer
            or finalizer._manager is not self
            or finalizer._manager_token is not self._manager_token
        ):
            _raise_gate_error(ComputerExecutionProcessGateErrorCode.FOREIGN_LEASE)
        if not finalizer._is_creator_process():
            _raise_gate_error(ComputerExecutionProcessGateErrorCode.FORKED_PROCESS)
        if self._accepting_acquisitions:
            _raise_gate_error(ComputerExecutionProcessGateErrorCode.ORDER_VIOLATION)

    def _shutdown_close_http_lease(
        self,
        finalizer: ComputerExecutionProcessGateShutdownFinalizer,
        lease: HttpIdempotencyGateLease,
    ) -> None:
        self._require_origin_process_unlocked()
        with self._condition:
            self._require_origin_process_locked()
            self._require_shutdown_finalizer_locked(finalizer)
            if type(lease) is not HttpIdempotencyGateLease or lease._manager is not self:
                _raise_gate_error(ComputerExecutionProcessGateErrorCode.FOREIGN_LEASE)
            slot = self._http_slots.get(lease._key)
            if slot is None:
                return
            if (
                slot.lease_id is not lease._lease_id
                or slot.owner != lease._owner
                or slot.handle_ref() is not lease
            ):
                _raise_gate_error(ComputerExecutionProcessGateErrorCode.FOREIGN_LEASE)
            self._release_http_slot_locked(key=lease._key, slot=slot)
            self._orphaned_http_slots.discard((lease._key, lease._lease_id))
            self._condition.notify_all()

    def _shutdown_close_physical_proven_pre_t1(
        self,
        finalizer: ComputerExecutionProcessGateShutdownFinalizer,
        handoff: PhysicalResourceGateOperationHandoff,
    ) -> None:
        self._require_origin_process_unlocked()
        with self._condition:
            self._require_origin_process_locked()
            self._require_shutdown_finalizer_locked(finalizer)
            self._close_physical_handoff_clean_locked(
                handoff,
                owner=None,
                terminal_state="closed_pre_t1",
                permitted_states=frozenset(
                    {
                        "bound",
                        "deposited",
                        "published",
                        "claimed",
                        "denied_busy",
                        "denied_quarantined",
                    }
                ),
            )

    def _shutdown_close_physical_after_confirmed_t2(
        self,
        finalizer: ComputerExecutionProcessGateShutdownFinalizer,
        handoff: PhysicalResourceGateOperationHandoff,
    ) -> None:
        self._require_origin_process_unlocked()
        with self._condition:
            self._require_origin_process_locked()
            self._require_shutdown_finalizer_locked(finalizer)
            self._close_physical_handoff_clean_locked(
                handoff,
                owner=None,
                terminal_state="closed_confirmed_t2",
                permitted_states=frozenset({"claimed"}),
            )

    def _shutdown_quarantine_physical_post_t1(
        self,
        finalizer: ComputerExecutionProcessGateShutdownFinalizer,
        handoff: PhysicalResourceGateOperationHandoff,
    ) -> None:
        self._require_origin_process_unlocked()
        with self._condition:
            self._require_origin_process_locked()
            self._require_shutdown_finalizer_locked(finalizer)
            self._quarantine_physical_handoff_post_t1_locked(
                handoff,
                owner=None,
            )

    def _shutdown_abandon_physical_post_t1(
        self,
        finalizer: ComputerExecutionProcessGateShutdownFinalizer,
        handoff: PhysicalResourceGateOperationHandoff,
    ) -> None:
        self._require_origin_process_unlocked()
        with self._condition:
            self._require_origin_process_locked()
            self._require_shutdown_finalizer_locked(finalizer)
            self._abandon_physical_handoff_post_t1_locked(
                handoff,
                owner=None,
            )

    def _release_physical_slot_locked(
        self,
        *,
        physical_resource_lock_id: str,
        slot: _PhysicalGateSlot,
    ) -> None:
        current = self._physical_slots.get(physical_resource_lock_id)
        if current is not slot:
            _raise_gate_error(ComputerExecutionProcessGateErrorCode.LEASE_INACTIVE)
        try:
            del self._physical_slots[physical_resource_lock_id]
        finally:
            self._condition.notify_all()

    def _release_http_slot_locked(
        self,
        *,
        key: _HttpGateKey,
        slot: _HttpGateSlot,
    ) -> None:
        current = self._http_slots.get(key)
        if current is not slot:
            _raise_gate_error(ComputerExecutionProcessGateErrorCode.LEASE_INACTIVE)
        try:
            del self._http_slots[key]
        finally:
            self._condition.notify_all()


def _remaining_seconds(deadline: float | None) -> float | None:
    if deadline is None:
        return None
    return max(0.0, deadline - time.monotonic())

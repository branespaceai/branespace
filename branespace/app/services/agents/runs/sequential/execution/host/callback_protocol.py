"""Run-affine callback admission, frame delivery, and uncertainty state.

The host supplies its existing RLock so callback delivery and cancellation stay
one serialized decision. This owner retains no callback effect or content.
"""

from __future__ import annotations

from _thread import RLock
from collections.abc import Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from threading import get_ident
from typing import Any

from branespace.app.runtime.plugins.snapshot_imports import plugin_runtime_callback_gate
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.callback import (
    SequentialComputerDeferredResult,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveRole,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_worker_contracts import (
    AgentRunSequentialCallbackError,
)
from branespace.kernel.domain.extensions.runtime import Move

from .session_contracts import (
    SequentialAgentHostSessionState,
    SequentialAgentWorkerHostSessionUnavailable,
)
from .session_values import (
    _InitializedSessionPredicate,
    _PendingFrame,
    _terminal_move_matches,
)

_UNAVAILABLE_MESSAGE = "sequential agent worker-host session is unavailable."

_OPERATIONS = frozenset(
    {
        "seal_base",
        "seal_transient",
        "skill_catalog",
        "skill_read",
        "emit_activity",
        "memory_recall",
        "model_inference",
        "computer_execution",
        "image_generation",
        "web_search",
    }
)


class _SequentialHostCallbackProtocol:
    """The ordered one-in-flight callback state machine, under the host lock."""

    __slots__ = (
        "_run_id",
        "_lock",
        "_owner_thread_id",
        "_predicate",
        "_semantic_operation_count",
        "_durable_callback_attempt_count",
        "_delivered_frame_count",
        "_operation_active",
        "_pending_frame",
        "_last_fatal_callback",
        "_last_fatal_failure_code",
        "_frozen",
        "_cancellation_revoked",
        "_poisoned",
        "_outcome_unknown",
    )

    def __init__(
        self,
        *,
        run_id: str,
        lock: RLock,
        owner_thread_id: int,
        predicate: _InitializedSessionPredicate,
    ) -> None:
        self._run_id = run_id
        self._lock = lock
        self._owner_thread_id = owner_thread_id
        self._predicate = predicate
        self._semantic_operation_count = 0
        self._durable_callback_attempt_count = 0
        self._delivered_frame_count = 0
        self._operation_active: tuple[str, int] | None = None
        self._pending_frame: _PendingFrame | None = None
        self._last_fatal_callback: tuple[str, str] | None = None
        self._last_fatal_failure_code: str | None = None
        self._frozen = False
        self._cancellation_revoked = False
        self._poisoned = False
        self._outcome_unknown = False

    def callback_delivery_window(
        self,
        *,
        operation: str,
        operation_ordinal: int,
    ) -> AbstractContextManager[bool]:
        """Hold cancellation exclusion through the pump's exact frame enqueue."""

        @contextmanager
        def window() -> Iterator[bool]:
            with plugin_runtime_callback_gate(), self._lock:
                pending = self._pending_frame
                if (
                    operation not in _OPERATIONS
                    or type(operation_ordinal) is not int
                    or pending is None
                    or pending.operation != operation
                    or pending.semantic_ordinal != operation_ordinal
                ):
                    self.poison_locked(outcome_unknown=False)
                    raise _unavailable()
                current = not self._cancellation_revoked and not self._frozen
                if current and pending.requires_durable_currentness:
                    if pending.role is None or pending.durable_ordinal is None:
                        self.poison_locked(outcome_unknown=True)
                        raise _unavailable()
                    try:
                        current = self._predicate.frame_delivery_is_current(
                            role=pending.role,
                            callback_ordinal=pending.durable_ordinal,
                        )
                    except Exception:
                        self.poison_locked(outcome_unknown=True)
                        raise _unavailable() from None
                    if type(current) is not bool:
                        self.poison_locked(outcome_unknown=True)
                        raise _unavailable()
                send_failed = False
                try:
                    yield current
                except BaseException:
                    send_failed = True
                    self.poison_locked(outcome_unknown=current)
                    raise
                finally:
                    self._pending_frame = None
                    if current and not send_failed:
                        self._delivered_frame_count += 1
                    if not current or pending.fatal:
                        self._frozen = True

        return window()

    def begin_operation(self, operation: str, semantic_ordinal: int) -> None:
        with self._lock:
            if (
                get_ident() != self._owner_thread_id
                or operation not in _OPERATIONS
                or type(semantic_ordinal) is not int
                or semantic_ordinal != self._semantic_operation_count + 1
                or self._frozen
                or self._poisoned
                or self._operation_active is not None
                or self._pending_frame is not None
            ):
                self.poison_locked(outcome_unknown=self._operation_active is not None)
                raise _unavailable()
            self._semantic_operation_count = semantic_ordinal
            self._operation_active = (operation, semantic_ordinal)

    def next_durable_ordinal_locked(self) -> int:
        self._durable_callback_attempt_count += 1
        return self._durable_callback_attempt_count

    def finish_success(
        self,
        *,
        operation: str,
        semantic_ordinal: int,
        role: SequentialMoveRole | None,
        durable_ordinal: int | None,
        requires_durable_currentness: bool,
        result: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        with self._lock:
            self.require_active_locked(operation, semantic_ordinal)
            self._operation_active = None
            self._pending_frame = _PendingFrame(
                operation=operation,
                semantic_ordinal=semantic_ordinal,
                role=role,
                durable_ordinal=durable_ordinal,
                requires_durable_currentness=requires_durable_currentness,
                fatal=False,
            )
            return result

    def finish_computer_success(
        self,
        *,
        semantic_ordinal: int,
        durable_ordinal: int,
        result: SequentialComputerDeferredResult,
    ) -> SequentialComputerDeferredResult:
        with self._lock:
            self.require_active_locked("computer_execution", semantic_ordinal)
            self._operation_active = None
            self._pending_frame = _PendingFrame(
                operation="computer_execution",
                semantic_ordinal=semantic_ordinal,
                role=SequentialMoveRole.COMPUTER_EXECUTION,
                durable_ordinal=durable_ordinal,
                requires_durable_currentness=True,
                fatal=False,
            )
            return result

    def finish_failure(
        self,
        *,
        operation: str,
        semantic_ordinal: int,
        role: str,
        reason: str,
        outcome_unknown: bool = False,
        failure_code: str | None = None,
        durable_ordinal: int | None = None,
        terminal_move: Move | None = None,
    ) -> Mapping[str, Any]:
        with self._lock:
            return self.finish_failure_locked(
                operation=operation,
                semantic_ordinal=semantic_ordinal,
                role=role,
                reason=reason,
                outcome_unknown=outcome_unknown,
                failure_code=failure_code,
                durable_ordinal=durable_ordinal,
                terminal_move=terminal_move,
            )

    def finish_failure_locked(
        self,
        *,
        operation: str,
        semantic_ordinal: int,
        role: str,
        reason: str,
        outcome_unknown: bool = False,
        failure_code: str | None = None,
        durable_ordinal: int | None = None,
        terminal_move: Move | None = None,
    ) -> Mapping[str, Any]:
        self.require_active_locked(operation, semantic_ordinal)
        error = AgentRunSequentialCallbackError(
            {
                "schema_id": "agent.run.sequential.callback_error.v1",
                "schema_version": 1,
                "role": role,
                "reason": reason,
            }
        ).payload
        self._operation_active = None
        self._poisoned = True
        self._outcome_unknown = self._outcome_unknown or outcome_unknown
        if self._last_fatal_callback is None:
            self._last_fatal_callback = (role, reason)
            self._last_fatal_failure_code = failure_code
        callback_role = SequentialMoveRole(role)
        durable_terminal = _terminal_move_matches(
            terminal_move,
            run_id=self._run_id,
            role=callback_role,
            durable_ordinal=durable_ordinal,
        )
        self._pending_frame = _PendingFrame(
            operation=operation,
            semantic_ordinal=semantic_ordinal,
            role=callback_role if durable_terminal else None,
            durable_ordinal=durable_ordinal if durable_terminal else None,
            requires_durable_currentness=durable_terminal,
            fatal=True,
        )
        return error

    def finish_raised_protocol_failure(
        self,
        *,
        operation: str,
        semantic_ordinal: int,
    ) -> None:
        with self._lock:
            self._operation_active = None
            self.poison_locked(outcome_unknown=False)
        raise _unavailable()

    def require_active_locked(self, operation: str, semantic_ordinal: int) -> None:
        if self._operation_active != (operation, semantic_ordinal):
            self.poison_locked(outcome_unknown=True)
            raise _unavailable()

    def poison_locked(self, *, outcome_unknown: bool) -> None:
        self._frozen = True
        self._poisoned = True
        self._outcome_unknown = self._outcome_unknown or outcome_unknown

    @property
    def last_fatal_callback(self) -> tuple[str, str] | None:
        with self._lock:
            return self._last_fatal_callback

    @property
    def last_fatal_failure_code(self) -> str | None:
        with self._lock:
            return self._last_fatal_failure_code

    def revoke_for_cancellation_locked(self) -> bool:
        """Revoke admission/delivery once; the host then retires effect custody."""
        if self._cancellation_revoked:
            return False
        self._cancellation_revoked = True
        self._frozen = True
        return True

    def record_uncertainty_locked(self) -> None:
        self._outcome_unknown = True

    def cancellation_quiescent_locked(self) -> bool:
        return self._cancellation_revoked and self._operation_active is None

    def begin_freeze_locked(self) -> None:
        if get_ident() != self._owner_thread_id or self._operation_active is not None:
            self.poison_locked(outcome_unknown=True)
            raise _unavailable()
        if self._pending_frame is not None:
            self.poison_locked(outcome_unknown=True)
            raise _unavailable()
        self._frozen = True

    def relevant_effect_outcomes_are_known(self) -> bool:
        with self._lock:
            return self._operation_active is None and not self._outcome_unknown

    def prior_effect_or_commit_uncertainty_recorded(self) -> bool:
        with self._lock:
            return self._outcome_unknown

    def state_snapshot(
        self,
        *,
        base_handle_count: int,
        memory_handle_count: int,
        transient_handle_count: int,
        memory_recalled: bool,
    ) -> SequentialAgentHostSessionState:
        with self._lock:
            return SequentialAgentHostSessionState(
                semantic_operation_count=self._semantic_operation_count,
                durable_callback_attempt_count=self._durable_callback_attempt_count,
                delivered_frame_count=self._delivered_frame_count,
                base_handle_count=base_handle_count,
                memory_handle_count=memory_handle_count,
                transient_handle_count=transient_handle_count,
                memory_recalled=memory_recalled,
                operation_active=self._operation_active is not None,
                frame_pending=self._pending_frame is not None,
                frozen=self._frozen,
                cancellation_revoked=self._cancellation_revoked,
                poisoned=self._poisoned,
                outcome_unknown=self._outcome_unknown,
            )


def _unavailable() -> SequentialAgentWorkerHostSessionUnavailable:
    return SequentialAgentWorkerHostSessionUnavailable(_UNAVAILABLE_MESSAGE)

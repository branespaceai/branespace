"""Controlled approval and cancellation collaborators for terminalization tests."""

from __future__ import annotations

from contextlib import contextmanager
from threading import RLock
from typing import Any

from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveLifecycleSnapshot,
)


class _ApprovalLookup:
    def __init__(self, value: object = None, *, error: Exception | None = None) -> None:
        self._value = value
        self._error = error

    def get_nonterminal_for_run(self, run_id: str) -> object:
        del run_id
        if self._error is not None:
            raise self._error
        return self._value


class _NoopTerminalFence:
    def require_terminalizable_in_current_transaction(self, **kwargs: Any) -> None:
        self.last_reason_code = kwargs["reason_code"]

    def require_terminal_readback(self, **kwargs: Any) -> None:
        self.last_reason_code = kwargs["reason_code"]


class _NoopCancellationFence:
    def __init__(self) -> None:
        self.invalidate_count = 0

    def require_cancellation_current_in_transaction(self, **kwargs: Any) -> None:
        del kwargs

    def invalidate_pending_computer_approval_in_transaction(
        self,
        **kwargs: Any,
    ) -> None:
        del kwargs
        self.invalidate_count += 1


class _Lifecycle:
    def __init__(self, *, cancellation_revoked: bool, poisoned: bool = False) -> None:
        self._snapshot = SequentialMoveLifecycleSnapshot(
            callback_attempt_count=0,
            callback_return_count=0,
            records=(),
            poisoned=poisoned,
            outcome_unknown=False,
            cancellation_revoked=cancellation_revoked,
        )

    def freeze(self) -> SequentialMoveLifecycleSnapshot:
        return self._snapshot


class _CancellationOwner(_Lifecycle):
    def __init__(
        self,
        *,
        host_generation_id: str,
        worker_session: Any,
        runtime_evidence: object,
        callbacks: Any,
        effects_known: bool,
    ) -> None:
        super().__init__(cancellation_revoked=True)
        self.host_generation_id = host_generation_id
        self.worker_session = worker_session
        self.runtime_evidence = runtime_evidence
        self.callbacks = callbacks
        self.effects_known = effects_known
        self.revoke_count = 0
        self.terminate_count = 0
        self._lock = RLock()

    @contextmanager
    def cancellation_delivery_window(self):
        with self._lock:
            yield None

    def revoke_callbacks_for_cancellation(
        self,
        *,
        active_computer_operation_id: str | None = None,
    ) -> None:
        del active_computer_operation_id
        self.revoke_count += 1

    def terminate_and_reap_worker(
        self,
        *,
        reason_code: str,
    ) -> object:
        self.assert_reason = reason_code
        self.terminate_count += 1
        return self.runtime_evidence

    def cancellation_freeze_proof(self):
        return self.callbacks

    def prior_effect_or_commit_uncertainty_recorded(self) -> bool:
        return False

    def relevant_effect_outcomes_are_known(self) -> bool:
        return self.effects_known

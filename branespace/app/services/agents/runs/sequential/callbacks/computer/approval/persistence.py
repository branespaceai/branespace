"""Explicit phase participants for computer approval and its one-use custody."""

from contextlib import contextmanager
from dataclasses import dataclass

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.execution.currentness.transactions import (
    runtime_currentness_transaction,
)

from .validation import require_approval_store, require_delegation_store, require_transactions


@dataclass(frozen=True, slots=True)
class ApprovalParticipants:
    transactions: object
    approvals: object
    delegations: object = None


class ApprovalPersistence:
    def __init__(self, *, storage=None, transactions=None, approvals=None, delegations=None):
        if storage is not None:
            if type(storage) is not RunStorage or any(
                item is not None for item in (transactions, approvals, delegations)
            ):
                raise TypeError("Logical approval custody cannot retain session participants.")
            self.legacy = None
        else:
            require_transactions(transactions)
            require_approval_store(approvals)
            if delegations is not None:
                require_delegation_store(delegations)
            self.legacy = ApprovalParticipants(transactions, approvals, delegations)
        self.storage = storage

    def for_phase(self, phase, *, scope=None):
        if self.storage is None:
            if phase is not None:
                raise ValueError("Legacy approval custody has no logical phase.")
            return self.legacy
        self.storage.require_phase(phase, scope=scope)
        session = phase.session
        return ApprovalParticipants(
            session.transactions, session.sequential_computer_approvals,
            session.sequential_delegations,
        )

    @contextmanager
    def read(self, operation):
        if self.storage is None:
            yield self.legacy
            return
        with self.storage.read(operation) as phase:
            yield self.for_phase(phase)

    @contextmanager
    def write(self, operation):
        if self.storage is None:
            with runtime_currentness_transaction(self.legacy.transactions) as scope:
                yield None, scope, self.legacy
            return
        with self.storage.write(operation) as phase:
            yield phase, phase.scope, self.for_phase(phase, scope=phase.scope)

    def require_rolled_back(self, phase, scope):
        if self.storage is None:
            self.legacy.transactions.require_rolled_back(scope)
        elif phase is None:
            raise ValueError("Approval write has no rollback receipt.")
        else:
            phase.require_rolled_back()

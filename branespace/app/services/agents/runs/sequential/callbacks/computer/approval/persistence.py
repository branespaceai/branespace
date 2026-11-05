"""Explicit phase participants for computer approval and its one-use custody."""

from contextlib import contextmanager
from dataclasses import dataclass

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage


@dataclass(frozen=True, slots=True)
class ApprovalParticipants:
    transactions: object
    approvals: object
    delegations: object


class ApprovalPersistence:
    def __init__(self, *, storage: RunStorage):
        if type(storage) is not RunStorage:
            raise TypeError("Approval custody requires its Run storage owner.")
        self.storage = storage

    def for_phase(self, phase, *, scope=None):
        self.storage.require_phase(phase, scope=scope)
        session = phase.session
        return ApprovalParticipants(
            session.transactions, session.sequential_computer_approvals,
            session.sequential_delegations,
        )

    @contextmanager
    def read(self, operation):
        with self.storage.read(operation) as phase:
            yield self.for_phase(phase)

    @contextmanager
    def write(self, operation):
        with self.storage.write(operation) as phase:
            yield phase, phase.scope, self.for_phase(phase, scope=phase.scope)

    def require_rolled_back(self, phase, scope):
        if phase is None:
            raise ValueError("Approval write has no rollback receipt.")
        else:
            phase.require_rolled_back()

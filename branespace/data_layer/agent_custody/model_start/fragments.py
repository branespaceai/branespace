"""Shared fixed Move-start fragments poison their whole writer on any failure."""

from contextlib import contextmanager

from branespace.data_layer.transactions.phase import (
    StorageObservationPhase,
    _ClosedCommandPhase,
    poison_failed_fragment,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class MoveStartPhase(_ClosedCommandPhase):
    def require_admitted_checkpoint(self, admitted):
        if (
            type(admitted) is not StorageObservationPhase or admitted.session is not self.session
            or admitted.scope is not self.scope or admitted._initial[0] is not admitted
            or admitted._initial[1] != self.witness()
        ):
            self.close()
            raise TransactionScopeError("Model start acquisition changed its original admission.")
        admitted._require_lifetime(self.scope)

    @contextmanager
    def fragment(self):
        with poison_failed_fragment(self):
            yield


class MoveStartRuntime:
    """Only RuntimeService's concrete create/start participants are admitted."""

    def __init__(self, phase, *, run):
        self._phase = phase
        self._runtime = phase.session.runtime
        self._run, self._move = run, None

    def get_run(self, run_id):
        self._phase.require_scope(self._phase.scope)
        if run_id != self._run.id:
            raise TransactionScopeError("Move start cannot acquire another Run.")
        return self._run

    def get_move(self, move_id):
        self._phase.require_scope(self._phase.scope)
        if self._move is None or move_id != self._move.id:
            raise TransactionScopeError("Move start cannot acquire another Move.")
        return self._move

    def create_move(self, **values):
        with self._phase.fragment():
            if self._move is not None or values["run_id"] != self._run.id:
                raise TransactionScopeError("Move start can create only its own next Move.")
            self._move = self._runtime.create_move(**values)
            return self._move

    def update_move_state(self, **values):
        with self._phase.fragment():
            if self._move is None or values["move_id"] != self._move.id:
                raise TransactionScopeError("Move start cannot update another Move.")
            self._move = self._runtime.update_move_state(**values)
            return self._move


class MoveStartEvents:
    def __init__(self, phase):
        self._phase = phase
        self._events = phase.session.events

    def append(self, **values):
        with self._phase.fragment():
            return self._events.append(**values)

"""Exactly the existing terminal event, delegation CAS and Run/Job transitions."""

from contextlib import contextmanager
from dataclasses import replace

from branespace.data_layer.transactions.observations import same_canonical_facts
from branespace.data_layer.transactions.phase import (
    StorageObservationPhase,
    poison_failed_fragment,
    repository_write,
)
from branespace.kernel.ports.agents.sequential_run_delegations import (
    SequentialRunTerminalCommand,
    SequentialRunTerminalResult,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.extensions.runtime.service import RuntimeService


class _TerminalWrites:
    def __init__(self, session, phase):
        self.session, self.phase = session, phase
        self._transactions = session.transactions

    @contextmanager
    def fragment(self):
        with poison_failed_fragment(self.phase), repository_write(self, self.phase.scope):
            yield

    def apply(self, command):
        session, scope = self.session, self.phase.scope
        runtime = RuntimeService(runtime=session.runtime, events=session.events,
                                 transactions=session.transactions)
        with self.fragment():
            event = session.events.append(event_type=command.event_type,
                actor_id=command.event_actor_id, source=command.event_source,
                payload=command.event_payload)
        with self.fragment():
            delegation = session.sequential_delegations.compare_and_set(scope=scope,
                expected_revision=command.delegation.revision,
                expected_state=command.delegation.state, replacement=command.replacement)
        with self.fragment():
            run = runtime.transition_run_in_current_transaction(scope=scope,
                run_id=command.run.id, state=command.run_state, actor_id=command.run_actor_id)
        with self.fragment():
            job = runtime.transition_job_in_current_transaction(scope=scope,
                job_id=command.job.id, state=command.job_state, actor_id=command.job_actor_id)
        return SequentialRunTerminalResult(command, event, delegation, run, job)


def apply_sequential_terminal(session, command, *, scope):
    phase = session.transactions._storage_phase
    if (
        type(phase) is not StorageObservationPhase or phase.session is not session
        or scope is None or phase.scope is not scope or session.transactions._scope is not scope
    ):
        raise TransactionScopeError("Terminal command requires its original admitted writer.")
    with poison_failed_fragment(phase):
        phase.require_unchanged(scope, phase._initial)
        if type(command) is not SequentialRunTerminalCommand:
            raise ValueError("Sequential terminal command is invalid.")
        original = command
        command = command.detached_for_apply()
        if not same_canonical_facts(command.history, phase.observation.history):
            raise TransactionScopeError("Terminal command belongs to another history.")
        session._require_read_participants()
        if not same_canonical_facts((session.runtime.get_job(command.job.id),
                           session.runtime.get_run(command.run.id),
                           session.sequential_delegations.get(command.delegation.delegation_id)),
                          (command.job, command.run, command.delegation)):
            raise TransactionScopeError("Terminal command parents or delegation changed.")
        phase.require_unchanged(scope, phase._initial)
        result = _TerminalWrites(session, phase).apply(command)
        session._require_read_participants()
        phase.finish()
        return replace(result, command=original)

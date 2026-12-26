"""Exactly the existing terminal event, delegation CAS and Run/Job transitions."""

from contextlib import contextmanager
from dataclasses import dataclass, replace
from sys import modules as loaded_modules
from types import FunctionType

from branespace.data_layer.common.runtime import runtime_rows
from branespace.data_layer.common.transactions.observations import (
    graph_reader_implementations,
    native_readers_match,
    same_canonical_facts,
)
from branespace.data_layer.common.transactions.phase import (
    StorageObservationPhase,
    _ClosedWriterExit,
    poison_failed_fragment,
    repository_write,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.extensions.runtime import Job, Run, RunState
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.agents.sequential_run_delegations import (
    SequentialRunTerminalCommand,
    SequentialRunTerminalFacts,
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
        self._job, self._run = command.job, command.run
        runtime = RuntimeService(
            runtime=self, events=session.events, transactions=session.transactions
        )
        with self.fragment():
            event = session.events.append(
                event_type=command.event_type,
                actor_id=command.event_actor_id,
                source=command.event_source,
                payload=command.event_payload,
            )
        delegation = session.sequential_delegations.compare_and_set(
            scope=scope,
            expected_revision=command.delegation.revision,
            expected_state=command.delegation.state,
            replacement=command.replacement,
        )
        with self.fragment():
            run = runtime.transition_run_in_current_transaction(
                scope=scope,
                run_id=command.run.id,
                state=command.run_state,
                actor_id=command.run_actor_id,
            )
        with self.fragment():
            job = runtime.transition_job_in_current_transaction(
                scope=scope,
                job_id=command.job.id,
                state=command.job_state,
                actor_id=command.job_actor_id,
            )
        return SequentialRunTerminalResult(command, event, delegation, run, job)

    def get_job(self, job_id):
        self.phase.require_scope(self.phase.scope)
        if job_id != self._job.id:
            raise TransactionScopeError("Terminal command cannot read another Job.")
        return self._job

    def get_run(self, run_id):
        self.phase.require_scope(self.phase.scope)
        if run_id != self._run.id:
            raise TransactionScopeError("Terminal command cannot read another Run.")
        return self._run

    def update_job_state(self, *, job_id, state):
        self.get_job(job_id)
        self._job = self.session.runtime.update_job_state(job_id=job_id, state=state)
        return self._job

    def update_run_state(self, *, run_id, state):
        self.get_run(run_id)
        self._run = self.session.runtime.update_run_state(run_id=run_id, state=state)
        return self._run


@dataclass(frozen=True, init=False)
class TerminalCommandAdapter:
    """Import-time native participants for this one callback-free command.

    Substituted repositories, methods and native helpers retain their ordinary
    per-fragment guards. No writer lifetime extends into a receipt validator.
    """

    participants: tuple
    functions: tuple

    def __init__(self, runtime, events, delegations, transactions, *, native_helpers=()):
        classes = runtime, events, delegations, transactions
        object.__setattr__(self, "participants", graph_reader_implementations(*classes))
        modules = {loaded_modules[cls.__module__] for cls in (*classes, RuntimeService)}
        modules.add(runtime_rows)
        modules.update(native_helpers)
        object.__setattr__(
            self,
            "functions",
            tuple(
                (module, name, value)
                for module in modules
                for name, value in vars(module).items()
                if type(value) is FunctionType
            ),
        )

    def matches(self, session):
        owners = (
            session.runtime,
            session.events,
            session.sequential_delegations,
            session.transactions,
        )
        return (
            _TerminalWrites is _FIXED_IMPLEMENTATIONS[0][0]
            and RuntimeService is _FIXED_IMPLEMENTATIONS[1][0]
            and native_readers_match(owners, self.participants, session._connection)
            and all(owner._transactions is session.transactions for owner in owners[:3])
            and all(getattr(module, name) is value for module, name, value in self.functions)
            and all(
                vars(cls).get(name) is value
                for cls, methods in _FIXED_IMPLEMENTATIONS
                for name, value in methods
            )
        )

    def apply(self, session, command, *, scope):
        return apply_sequential_terminal(session, command, scope=scope, _native_adapter=self)


def _apply_fixed_writes(session, phase, command, adapter):
    if (
        type(adapter) is not TerminalCommandAdapter
        or not adapter.matches(session)
        or (command.run_state, command.event_type, command.event_source) not in _FIXED_TERMINALS
        or getattr(session.transactions, "_closed_writer_lifetime", None) is not None
    ):
        return _TerminalWrites(session, phase).apply(command)
    phase.finish()
    owner = _ClosedWriterExit(session.transactions, phase.scope, command_phase=phase)
    try:
        result = _TerminalWrites(session, phase).apply(command)
        if not adapter.matches(session):
            raise TransactionScopeError("Terminal command changed its native participants.")
        owner.observe_command(phase.checkpoint(phase.scope))
        return result
    finally:
        owner.close()


def apply_sequential_terminal(session, command, *, scope, _native_adapter=None):
    phase = session.transactions._storage_phase
    if (
        type(phase) is not StorageObservationPhase
        or phase.session is not session
        or scope is None
        or phase.scope is not scope
        or session.transactions._scope is not scope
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
        facts = getattr(phase, "_terminal_facts", None)
        if type(facts) is not SequentialRunTerminalFacts or not same_canonical_facts(
            (facts.history, facts.job, facts.run, facts.delegation),
            (command.history, command.job, command.run, command.delegation),
        ):
            raise TransactionScopeError("Terminal command differs from its original writer facts.")
        phase._terminal_facts = None
        phase.require_unchanged(scope, phase._initial)
        result = _apply_fixed_writes(session, phase, command, _native_adapter)
        _require_result(command, result)
        session._require_read_participants()
        phase.finish()
        return replace(result, command=original)


def _require_result(command, result):
    """Validate exact native results without reading the written rows again."""
    if (
        type(result) is not SequentialRunTerminalResult
        or result.command is not command
        or type(result.event) is not Event
        or type(result.job) is not Job
        or type(result.run) is not Run
        or result.job.state is not command.job_state
        or result.run.state is not command.run_state
    ):
        raise TransactionScopeError("Terminal command returned invalid native results.")
    if not same_canonical_facts(
        (
            result.delegation,
            replace(result.job, state=command.job.state, updated_at=command.job.updated_at),
            replace(result.run, state=command.run.state, updated_at=command.run.updated_at),
            result.event.event_type,
            result.event.actor_id,
            result.event.source,
            result.event.payload,
        ),
        (
            command.replacement,
            command.job,
            command.run,
            command.event_type,
            command.event_actor_id,
            command.event_source,
            command.event_payload,
        ),
    ):
        raise TransactionScopeError("Terminal command results differ from its fixed writes.")


_FIXED_IMPLEMENTATIONS = graph_reader_implementations(_TerminalWrites, RuntimeService)
_FIXED_TERMINALS = (
    (
        RunState.COMPLETED,
        CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
        CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    ),
    (RunState.FAILED, "kernel.agent.run.sequential.failure_closed", "kernel.agent.runtime"),
    (RunState.CANCELLED, "kernel.agent.run.sequential.cancellation_closed", "kernel.agent.runtime"),
)

"""Compound runtime writes inside one selected native writer."""

from importlib import import_module

from branespace.data_layer.agent_custody.graph_sets.ordered_events import append_runtime_events
from branespace.data_layer.agent_custody.graph_sets.write import (
    RelationProjectionWriter,
    relation_set_savepoint,
)
from branespace.kernel.domain.extensions.runtime import RUNTIME_EVENT_SOURCE
from branespace.kernel.domain.substrate.events import (
    validate_event_payload,
    validate_optional_actor_id,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.extensions.runtime import RuntimeAllocation
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.extensions.runtime.service import (
    RuntimeService,
    finish_single_move,
    start_initial_move,
)


class _RuntimeRows:
    """Fixed command reads of its own freshly acquired or written rows."""

    def __init__(self, store):
        self.store = store
        self.job = self.run = self.move = None

    def create_job(self, **values):
        self.job = self.store.create_job(**values)
        return self.job

    def create_run(self, **values):
        self.run = self.store.create_run(**values)
        return self.run

    def create_move(self, **values):
        self.move = self.store.create_move(**values)
        return self.move

    def update_job_state(self, **values):
        self.job = self.store.update_job_state(**values)
        return self.job

    def update_run_state(self, **values):
        self.run = self.store.update_run_state(**values)
        return self.run

    def update_move_state(self, **values):
        self.move = self.store.update_move_state(**values)
        return self.move

    def get_job(self, identity):
        return self.job if self.job.id == identity else None

    def get_run(self, identity):
        return self.run if self.run.id == identity else None

    def get_move(self, identity):
        return self.move if self.move.id == identity else None


class _RuntimeEvents:
    def __init__(self):
        self.events = []

    def append(self, *, event_type, actor_id, source, payload):
        if source != RUNTIME_EVENT_SOURCE or len(self.events) >= 6:
            raise TransactionScopeError("Runtime command has unexpected events.")
        validate_optional_actor_id(actor_id)
        validate_event_payload(event_type, source, payload)
        self.events.append(dict(event_type=event_type, actor_id=actor_id, source=source, payload=payload))


def _runtime_writer(commands, scope, program):
    from branespace.data_layer.transactions.canonical_commands import (
        command_implementations_current,
    )

    dialect = commands._dialect
    if dialect is None:
        return None
    runtime, events, manager = commands._runtime, commands._events, commands._transactions
    phase = getattr(manager, "_storage_phase", None)
    if (phase is None or phase.scope is not scope or phase.session.runtime_commands is not commands
            or phase.session.runtime is not runtime or phase.session.events is not events
            or commands._service._runtime is not runtime or commands._service._events is not events
            or commands._service._transactions is not manager):
        return None
    base = f"branespace.data_layer.{dialect}"
    runtime_path = ".extensions.runtime.store" if dialect == "sqlite" else ".extensions.runtime"
    native_runtime = import_module(base + runtime_path)
    native_events = import_module(base + (".substrate.events.store" if dialect == "sqlite" else ".substrate.events"))
    runtime_cls, bindings = native_runtime._INITIAL_RUNTIME_IMPLEMENTATIONS
    event_type = getattr(native_events, runtime_cls.__name__.removesuffix("RuntimeStore") + "EventStore")
    if (type(runtime) is not runtime_cls or type(events) is not event_type
            or type(commands._service) is not RuntimeService
            or not command_implementations_current(program, participants=(commands, commands._service))
            or not command_implementations_current(bindings, participants=(runtime,))
            or not command_implementations_current(
                native_events._EVENT_COMMAND_IMPLEMENTATIONS, participants=(events,))):
        return None
    commands._require_participants()
    return RelationProjectionWriter(runtime._connection, manager, dialect)


def initialize_runtime(commands, allocation, *, scope, job_type, job_payload, move_type, move_payload,
                       job_actor, run_actor, program):
    from branespace.data_layer.transactions.phase import repository_write

    if type(allocation) is not RuntimeAllocation:
        return NotImplemented
    writer = _runtime_writer(commands, scope, program)
    if writer is None:
        return NotImplemented
    if any(value is not None for value in (allocation.job, allocation.run, allocation.move)):
        raise ValueError("Initial runtime allocation was already used.")
    options = dict(scope=scope, job_type=str.__str__(job_type), move_type=str.__str__(move_type),
                   job_payload=to_json_compatible(job_payload), move_payload=to_json_compatible(move_payload),
                   job_actor=validate_optional_actor_id(job_actor), run_actor=validate_optional_actor_id(run_actor))
    with (repository_write(commands, scope, history_unchanged=True, prompt_unchanged=("catalog", "authorization")),
          relation_set_savepoint(writer)):
        rows, pending = _RuntimeRows(commands._runtime), _RuntimeEvents()
        service = RuntimeService(runtime=rows, events=pending, transactions=writer.transactions)
        start_initial_move(service, allocation, **options)
        append_runtime_events(writer, commands._events, pending.events)
    return True

def settle_runtime(commands, *, scope, job_id, run_id, move_id, move_state, run_state, job_state,
                   job_actor, run_actor, program):
    from branespace.data_layer.transactions.observations import fixed_writer_reads_excluded
    from branespace.data_layer.transactions.phase import repository_write
    from branespace.kernel.domain.extensions.runtime import JobState, MoveState, RunState

    if (any(type(key) is not str or not key for key in (job_id, run_id, move_id))
            or (type(job_state), type(run_state), type(move_state)) != (JobState, RunState, MoveState)
            or len({job_state.value, run_state.value, move_state.value}) != 1
            or job_state not in (JobState.COMPLETED, JobState.FAILED)):
        return NotImplemented
    writer = _runtime_writer(commands, scope, program)
    if writer is None:
        return NotImplemented
    actors = dict(job_actor=validate_optional_actor_id(job_actor), run_actor=validate_optional_actor_id(run_actor))
    runtime = commands._runtime
    if fixed_writer_reads_excluded(writer.transactions._storage_phase.session):
        current = runtime.single_move_rows(job_id)
        if (current is NotImplemented or current.job is None or current.run is None or current.move is None
                or (current.job.id, current.run.id, current.move.id) != (job_id, run_id, move_id)):
            return NotImplemented
        runtime = _RuntimeRows(runtime)
        runtime.job, runtime.run, runtime.move = current.job, current.run, current.move
    with (repository_write(commands, scope, history_unchanged=True, prompt_unchanged=("catalog", "authorization")),
          relation_set_savepoint(writer)):
        pending = _RuntimeEvents()
        service = RuntimeService(runtime=runtime, events=pending, transactions=writer.transactions)
        result = finish_single_move(service, scope=scope, job_id=job_id, run_id=run_id, move_id=move_id,
                                    move_state=move_state, run_state=run_state, job_state=job_state, **actors)
        append_runtime_events(writer, commands._events, pending.events, terminal=True)
    return result

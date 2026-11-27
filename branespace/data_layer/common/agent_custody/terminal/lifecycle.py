"""Compound runtime writes inside one selected native writer."""

from dataclasses import replace
from importlib import import_module

from branespace.data_layer.common.agent_custody.graph_sets.events import (
    _ordered_values,
    append_runtime_events,
    runtime_event_kinds,
)
from branespace.data_layer.common.agent_custody.graph_sets.write import (
    RelationProjectionWriter,
    relation_set_savepoint,
)
from branespace.data_layer.common.agent_custody.terminal import (
    runtime_batch,
    sequence_move,
    single_move_start,
)
from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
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
    start_job_and_run,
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


class _AllocatedRows:
    """Run the existing domain transitions over the three rows acquired in this writer."""

    def __init__(self, records):
        self.job, self.run = records[:2]
        self.move = records[2] if len(records) == 3 else None

    def create_job(self, *, job_type, payload):
        if (
            self.job.job_type != job_type
            or to_json_compatible(self.job.payload) != to_json_compatible(payload)
            or self.job.state.value != "queued"
        ):
            raise TransactionScopeError("Job allocation differs from its command.")
        return self.job

    def create_run(self, *, job_id):
        if self.run.job_id != job_id or self.run.state.value != "queued":
            raise TransactionScopeError("Run allocation differs from its Job.")
        return self.run

    def create_move(self, *, run_id, move_type, payload):
        if (
            self.move.run_id != run_id
            or self.move.move_type != move_type
            or to_json_compatible(self.move.payload) != to_json_compatible(payload)
            or self.move.sequence != 1
            or self.move.state.value != "pending"
        ):
            raise TransactionScopeError("Move allocation differs from its Run.")
        return self.move

    get_job = _RuntimeRows.get_job
    get_run = _RuntimeRows.get_run
    get_move = _RuntimeRows.get_move

    def update_job_state(self, *, job_id, state):
        self.job = replace(self.job, state=state)
        return self.job

    def update_run_state(self, *, run_id, state):
        self.run = replace(self.run, state=state)
        return self.run

    def update_move_state(self, *, move_id, state):
        self.move = replace(self.move, state=state)
        return self.move


def _write_transitions(writer, records, plan, pending, *, opening, closing=None):
    parents = len(records) == 2
    allowed = runtime_event_kinds(pending.events, terminal=not opening, parents=parents)
    values = _ordered_values(writer.dialect, pending.events, allowed)
    if values is None:
        raise TransactionScopeError("Runtime program exceeds its admitted event envelope.")
    before = tuple(zip(("job", "run") if parents else ("job", "run", "move"), records, strict=True))
    runtime_batch.advance(writer, before, plan.job.state.value, values, opening=opening)
    result = runtime_batch.read_receipt(
        writer,
        tuple(record.id for record in records),
        events=values,
        expected=pending.events,
        closing=closing,
    )
    planned = (plan.job, plan.run) if parents else (plan.job, plan.run, plan.move)
    for actual, wanted in zip(result, planned, strict=True):
        if replace(actual, updated_at=wanted.updated_at) != wanted:
            raise TransactionScopeError("Runtime state differs from its acknowledged command.")
    return result


class _RuntimeEvents:
    def __init__(self):
        self.events = []

    def append(self, *, event_type, actor_id, source, payload):
        if source != RUNTIME_EVENT_SOURCE or len(self.events) >= 6:
            raise TransactionScopeError("Runtime command has unexpected events.")
        validate_optional_actor_id(actor_id)
        validate_event_payload(event_type, source, payload)
        self.events.append(
            dict(event_type=event_type, actor_id=actor_id, source=source, payload=payload)
        )


def _runtime_writer(commands, scope, program):
    from branespace.data_layer.common.transactions.canonical_commands import (
        command_implementations_current,
    )

    dialect = commands._dialect
    if dialect is None:
        return None
    runtime, events, manager = commands._runtime, commands._events, commands._transactions
    phase = getattr(manager, "_storage_phase", None)
    if (
        phase is None
        or phase.scope is not scope
        or phase.session.runtime_commands is not commands
        or phase.session.runtime is not runtime
        or phase.session.events is not events
        or commands._service._runtime is not runtime
        or commands._service._events is not events
        or commands._service._transactions is not manager
    ):
        return None
    base = f"branespace.data_layer.{dialect}"
    runtime_path = ".extensions.runtime.store" if dialect == "sqlite" else ".extensions.runtime"
    native_runtime = import_module(base + runtime_path)
    native_events = import_module(
        base + (".substrate.events.store" if dialect == "sqlite" else ".substrate.events")
    )
    runtime_cls, bindings = native_runtime._INITIAL_RUNTIME_IMPLEMENTATIONS
    event_type = getattr(
        native_events, runtime_cls.__name__.removesuffix("RuntimeStore") + "EventStore"
    )
    if (
        type(runtime) is not runtime_cls
        or type(events) is not event_type
        or type(commands._service) is not RuntimeService
        or not command_implementations_current(program, participants=(commands, commands._service))
        or not all(command_implementations_current(bindings) for bindings in _LIFECYCLE_PROGRAMS)
        or not command_implementations_current(bindings, participants=(runtime,))
        or not command_implementations_current(
            native_events._EVENT_COMMAND_IMPLEMENTATIONS, participants=(events,)
        )
    ):
        return None
    commands._require_participants()
    return RelationProjectionWriter(runtime._connection, manager, dialect)


def advance_sequence_move(commands, *, scope, program, **fields):
    from branespace.data_layer.common.transactions.phase import repository_write

    writer = _runtime_writer(commands, scope, program)
    if writer is None:
        return NotImplemented
    with (
        repository_write(
            commands, scope, history_unchanged=True, prompt_unchanged=("catalog", "authorization")
        ),
        relation_set_savepoint(writer),
    ):
        return sequence_move.write_move(writer, **fields)


def initialize_running_move(commands, *, scope, identities, program, **fields):
    from branespace.data_layer.common.transactions.phase import repository_write

    writer = _runtime_writer(commands, scope, program)
    if writer is None:
        return NotImplemented
    with (
        repository_write(
            commands, scope, history_unchanged=True, prompt_unchanged=("catalog", "authorization")
        ),
        relation_set_savepoint(writer),
    ):
        return single_move_start.initialize(writer, identities, **fields)


def initialize_runtime(
    commands,
    allocation,
    *,
    scope,
    job_type,
    job_payload,
    move_type,
    move_payload,
    job_actor,
    run_actor,
    program,
):
    from branespace.data_layer.common.transactions.phase import repository_write

    if type(allocation) is not RuntimeAllocation:
        return NotImplemented
    writer = _runtime_writer(commands, scope, program)
    if writer is None:
        return NotImplemented
    if any(value is not None for value in (allocation.job, allocation.run, allocation.move)):
        raise ValueError("Initial runtime allocation was already used.")
    options = dict(
        scope=scope,
        job_type=str.__str__(job_type),
        move_type=str.__str__(move_type),
        job_payload=to_json_compatible(job_payload),
        move_payload=to_json_compatible(move_payload),
        job_actor=validate_optional_actor_id(job_actor),
        run_actor=validate_optional_actor_id(run_actor),
    )
    with (
        repository_write(
            commands, scope, history_unchanged=True, prompt_unchanged=("catalog", "authorization")
        ),
        relation_set_savepoint(writer),
    ):
        identities = runtime_batch.allocate(
            writer,
            job_type=options["job_type"],
            job_payload=options["job_payload"],
            move_type=options["move_type"],
            move_payload=options["move_payload"],
        )
        if identities is not None:
            records = runtime_batch.read_receipt(writer, identities)
            rows, pending = _AllocatedRows(records), _RuntimeEvents()
            service = RuntimeService(runtime=rows, events=pending, transactions=writer.transactions)
            start_initial_move(service, allocation, **options)
            _write_transitions(writer, records, rows, pending, opening=True)
            return True
        rows, pending = _RuntimeRows(commands._runtime), _RuntimeEvents()
        service = RuntimeService(runtime=rows, events=pending, transactions=writer.transactions)
        start_initial_move(service, allocation, **options)
        append_runtime_events(writer, commands._events, pending.events)
    return True


def initialize_sequential_parents(
    commands, *, scope, job_type, job_payload, job_actor, run_actor, program
):
    """Allocate the exact one-use parent IDs and verify their four lifecycle events together."""
    from branespace.data_layer.common.agent_custody.graph_sets.events import original_event_store
    from branespace.data_layer.common.transactions.canonical_commands import (
        command_implementations_current,
    )
    from branespace.data_layer.common.transactions.phase import repository_write
    from branespace.kernel.domain.extensions.runtime import RuntimeValidationError

    store, manager, dialect = commands._runtime, commands._transactions, commands._dialect
    phase = getattr(manager, "_storage_phase", None)
    if (
        dialect is None
        or phase is None
        or phase.scope is not scope
        or phase.session.events is not commands._events
    ):
        return NotImplemented
    pinned = import_module(
        f"branespace.data_layer.{dialect}."
        + ("agents.delegations.store" if dialect == "sqlite" else "sequential.initialization")
    )
    cls, bindings = pinned._PINNED_RUNTIME_IMPLEMENTATIONS
    if (
        type(store) is not cls
        or commands._service._runtime is not store
        or commands._service._events is not commands._events
        or commands._service._transactions is not manager
        or not command_implementations_current(program, participants=(commands, commands._service))
        or not command_implementations_current(bindings, participants=(store,))
        or not all(command_implementations_current(entry) for entry in _LIFECYCLE_PROGRAMS)
    ):
        return NotImplemented
    if dialect == "sqlite":
        owner, bound = store._initialization_transactions, store._initialization_scope
    else:
        owner, bound = store._transactions, store._scope
    if (
        owner is not manager
        or bound is not scope
        or phase.session._connection is not store._connection
    ):
        raise TransactionScopeError("Preallocated lifecycle belongs to another writer.")
    manager.require_active_for_connection(scope, connection=store._connection)
    writer = RelationProjectionWriter(store._connection, manager, dialect)
    if not original_event_store(writer, commands._events):
        return NotImplemented
    if store._job_created or store._run_created:
        raise RuntimeValidationError("Preallocated runtime identity was already consumed.")
    payload = to_json_compatible(job_payload)
    with (
        repository_write(
            commands, scope, history_unchanged=True, prompt_unchanged=("catalog", "authorization")
        ),
        relation_set_savepoint(writer),
    ):
        identities = runtime_batch.allocate(
            writer,
            job_type=job_type,
            job_payload=payload,
            parent_ids=(store._pinned_job_id, store._pinned_run_id),
        )
        if identities is None:
            return NotImplemented
        records = runtime_batch.read_receipt(writer, identities)
        rows, pending = _AllocatedRows(records), _RuntimeEvents()
        service = RuntimeService(runtime=rows, events=pending, transactions=manager)
        start_job_and_run(
            service,
            scope=scope,
            job_type=job_type,
            job_payload=payload,
            job_actor=job_actor,
            run_actor=run_actor,
        )
        result = _write_transitions(writer, records, rows, pending, opening=True)
    store._job_created = store._run_created = True
    return result


def settle_runtime(
    commands,
    *,
    scope,
    job_id,
    run_id,
    move_id,
    move_state,
    run_state,
    job_state,
    job_actor,
    run_actor,
    program,
    expected_records=None,
    closing=None,
):
    from branespace.data_layer.common.transactions.phase import repository_write
    from branespace.kernel.domain.extensions.runtime import (
        Job,
        JobState,
        Move,
        MoveState,
        Run,
        RunState,
    )

    if (
        any(type(key) is not str or not key for key in (job_id, run_id, move_id))
        or (type(job_state), type(run_state), type(move_state)) != (JobState, RunState, MoveState)
        or len({job_state.value, run_state.value, move_state.value}) != 1
        or job_state not in (JobState.COMPLETED, JobState.FAILED)
    ):
        return NotImplemented
    writer = _runtime_writer(commands, scope, program)
    if writer is None:
        return NotImplemented
    actors = dict(
        job_actor=validate_optional_actor_id(job_actor),
        run_actor=validate_optional_actor_id(run_actor),
    )
    if expected_records is None:
        current = commands._runtime.single_move_rows(job_id)
        if (
            current is NotImplemented
            or current.job is None
            or current.run is None
            or current.move is None
        ):
            return NotImplemented
        records = current.job, current.run, current.move
    else:
        # These are optimistic preconditions from the caller's running-prefix
        # validation. The UPDATEs compare the durable states and parent links.
        # Their post-trigger receipt checks every surviving field before commit.
        if type(expected_records) is not tuple or tuple(map(type, expected_records)) != (
            Job,
            Run,
            Move,
        ):
            raise TransactionScopeError("Runtime closure requires an exact Job, Run and Move.")
        records = expected_records
    job, run, move = records
    if (
        (job.id, run.id, move.id) != (job_id, run_id, move_id)
        or run.job_id != job.id
        or move.run_id != run.id
    ):
        if expected_records is None:
            return NotImplemented
        raise TransactionScopeError("Runtime closure parentage differs from its command.")
    if expected_records is not None and any(record.state.value != "running" for record in records):
        raise TransactionScopeError("Runtime closure requires its checked running parents.")
    runtime = _AllocatedRows(records)
    with (
        repository_write(
            commands, scope, history_unchanged=True, prompt_unchanged=("catalog", "authorization")
        ),
        relation_set_savepoint(writer),
    ):
        pending = _RuntimeEvents()
        service = RuntimeService(runtime=runtime, events=pending, transactions=writer.transactions)
        finish_single_move(
            service,
            scope=scope,
            job_id=job_id,
            run_id=run_id,
            move_id=move_id,
            move_state=move_state,
            run_state=run_state,
            job_state=job_state,
            **actors,
        )
        job, run, move = _write_transitions(
            writer, records, runtime, pending, opening=False, closing=closing
        )
        return move, run, job


_LIFECYCLE_PROGRAMS = tuple(
    capture_command_implementations(namespace)
    for namespace in (
        globals(),
        vars(runtime_batch),
        vars(sequence_move),
        vars(single_move_start),
    )
)

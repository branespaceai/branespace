"""One closed successful model-settlement fragment, before Context/readback."""

from dataclasses import dataclass, replace
from importlib import import_module
from sys import modules as loaded_modules
from types import FunctionType
from uuid import uuid4

from branespace.data_layer.common.agent_custody.currentness import parents
from branespace.data_layer.common.agent_custody.graph_sets.command import (
    original_graph_command,
    write_graph,
)
from branespace.data_layer.common.agent_custody.graph_sets.write import RelationProjectionWriter
from branespace.data_layer.common.agent_custody.terminal.model_move_completion import (
    ModelMoveCompletion,
)
from branespace.data_layer.common.runtime import runtime_rows
from branespace.data_layer.common.transactions.canonical_commands import (
    ObservedBraneCommands,
    ObservedRuntimeCommands,
)
from branespace.data_layer.common.transactions.observations import (
    graph_reader_implementations,
    native_readers_match,
    prompt_domain_command,
    same_canonical_facts,
)
from branespace.data_layer.common.transactions.phase import (
    StorageObservationPhase,
    _ClosedCommandPhase,
)
from branespace.data_layer.common.transactions.query_parts import statement
from branespace.kernel.domain.agents.runs.agent_run_facts import (
    agent_run_model_inference_relation_participants,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
)
from branespace.kernel.domain.substrate.branes import RelationDraft
from branespace.kernel.ports.substrate.relations import RelationTargetWindow
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.ports.tools.model_settlement import (
    FunctionToolModelSettlementCommand,
    FunctionToolModelSettlementResult,
)
from branespace.kernel.services.branes.service import (
    BraneRegistryService,
    existing_relation_brane_ids,
    prepare_relation_creation_events,
)
from branespace.kernel.services.extensions.runtime.service import RuntimeService


class _ModelSettlementRuntime:
    def __init__(self, phase, move):
        self.phase, self.move = phase, move

    def get_move(self, move_id):
        self.phase.require_scope(self.phase.scope)
        if move_id != self.move.id:
            raise TransactionScopeError("Model settlement cannot read another Move.")
        return self.move

    def update_move_state(self, *, move_id, state):
        self.get_move(move_id)
        self.move = self.phase.session.runtime.update_move_state(move_id=move_id, state=state)
        return self.move


def _implementations(*classes):
    # Include inherited command methods: replacing an instance's inherited
    # append/transition API must not be silently bypassed by this exact path.
    return tuple(
        (
            cls,
            tuple(
                {
                    name: value
                    for base in reversed(cls.__mro__)
                    for name, value in vars(base).items()
                    if type(value) in (FunctionType, staticmethod, classmethod)
                }.items()
            ),
        )
        for cls in classes
    )


def _methods_match(owner, implementation):
    cls, methods = implementation
    if type(owner) is not cls:
        return False
    for name, original in methods:
        actual = getattr(owner, name)
        expected = original if type(original) is FunctionType else original.__func__
        if (
            getattr(actual, "__func__", actual) is not expected
            or type(original) is FunctionType
            and getattr(actual, "__self__", None) is not owner
        ):
            return False
    return True


def _commands_match(session):
    runtime, graph = session.runtime_commands, session.brane_commands
    if not all(
        _methods_match(owner, original)
        for owner, original in zip((runtime, graph), _COMMAND_IMPLEMENTATIONS[:2], strict=True)
    ):
        return False
    return (
        all(
            _methods_match(owner, original)
            for owner, original in zip(
                (runtime._service, graph._service), _COMMAND_IMPLEMENTATIONS[2:], strict=True
            )
        )
        and runtime._runtime is session.runtime
        and runtime._events is session.events
        and graph._branes is session.branes
        and graph._relations is session.relations
        and graph._events is session.events
        and runtime._transactions is session.transactions
        and graph._transactions is session.transactions
        and runtime._service._runtime is session.runtime
        and runtime._service._events is session.events
        and runtime._service._transactions is session.transactions
        and graph._service._branes is session.branes
        and graph._service._relations is session.relations
        and graph._service._events is session.events
        and graph._service._transactions is session.transactions
    )


def _parents(session, command, *, dialect):
    # Reuse the exact parent/prefix SQL and native decoders without acquiring
    # unrelated delegation facts or making a new post-effect authority decision.
    parts = parents._parts(command, dialect)
    bound = len(command.prefix) + 3
    sql, parameters = statement((parts[0], parts[1], parts[4]), dialect=dialect, maximum_rows=bound)
    records = parents._read(session._connection, sql, parameters, dialect=dialect, bound=bound)
    job, run, _, moves, _ = parents.decode_parents(
        records, command, dialect=dialect, include_moves=True
    )
    if not same_canonical_facts((job, run, moves), (command.job, command.run, command.prefix)):
        raise TransactionScopeError("Model settlement parents or complete prefix changed.")
    return moves[-1]


def _relation_windows(session, participants):
    return session.relations.read_matches(
        tuple(
            RelationTargetWindow(
                item.target_type.value,
                item.target_id,
                (AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,),
                2,
            )
            for item in participants
        )
    )


def _model_participants(command, move, terminal_id, trace_id):
    return agent_run_model_inference_relation_participants(
        move_id=move.id,
        model_inference_intent_event_id=command.intent_id,
        model_invocation_started_event_id=command.started_id,
        model_invocation_terminal_event_id=terminal_id,
        model_inference_trace_event_id=trace_id,
    )


def _settlement_graph(phase, command, move, terminal_fields, trace_fields):
    if not original_graph_command():
        return NotImplemented
    session = phase.session
    terminal_id, trace_id = str(uuid4()), str(uuid4())
    participants = _model_participants(command, move, terminal_id, trace_id)
    draft = RelationDraft(AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE, participants)
    ((relation_id, relation_fields),) = prepare_relation_creation_events(
        drafts=(draft,),
        existing_brane_ids=existing_relation_brane_ids(session.branes, participants),
        actor_id=command.actor_id,
    )
    completion = ModelMoveCompletion(move, command.job.id)
    facts = terminal_fields, trace_fields, relation_fields, completion.event(command.actor_id)
    writer = RelationProjectionWriter(session._connection, session.transactions, phase._dialect)
    receipt = write_graph(
        writer,
        session.events,
        facts,
        nodes=(),
        links=((relation_id, draft, 2),),
        allowed={(fact["event_type"], fact["source"]) for fact in facts},
        event_id_prefix=(terminal_id, trace_id),
        model_move=completion,
    )
    if receipt is NotImplemented:
        return NotImplemented
    (terminal, trace, _, _), _, links = receipt
    if completion.completed is None:
        raise TransactionScopeError("Model settlement lacks its completed Move.")
    return FunctionToolModelSettlementResult(
        command, completion.completed, terminal, trace, links[relation_id]
    )


def _scalar_graph(phase, command, move, terminal_fields, trace_fields):
    session = phase.session
    terminal = session.events.append(**terminal_fields)
    trace = session.events.append(**trace_fields)
    participants = _model_participants(command, move, terminal.id, trace.id)
    windows = _relation_windows(session, participants)
    if len(windows) != len(participants) or any(windows):
        raise TransactionScopeError("Model relation participant is already used.")
    branes = BraneRegistryService(
        branes=session.branes,
        relations=session.relations,
        events=session.events,
        transactions=session.transactions,
    )
    relation = branes.create_relation_in_current_transaction(
        scope=phase.scope,
        relation_type=AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
        participants=participants,
        actor_id=command.actor_id,
    )
    return terminal, trace, relation


def _write(phase, command, move):
    session, scope = phase.session, phase.scope
    terminal_fields = dict(
        event_type=MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
        actor_id=command.actor_id,
        source=MODEL_INVOCATION_EVENT_SOURCE,
        payload=command.terminal_payload,
    )
    trace_fields = dict(
        event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
        actor_id=command.actor_id,
        source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
        payload=command.trace_payload,
    )
    settled = _settlement_graph(phase, command, move, terminal_fields, trace_fields)
    if settled is not NotImplemented:
        return settled
    terminal, trace, relation = _scalar_graph(phase, command, move, terminal_fields, trace_fields)
    runtime = RuntimeService(
        runtime=_ModelSettlementRuntime(phase, move),
        events=session.events,
        transactions=session.transactions,
    )
    move = runtime.transition_move_in_current_transaction(
        scope=scope, move_id=move.id, state=MoveState.COMPLETED, actor_id=command.actor_id
    )
    return FunctionToolModelSettlementResult(command, move, terminal, trace, relation)


@dataclass(frozen=True, init=False)
class ModelSettlementAdapter:
    """Import-time exact participants; substituted/custom paths stay ordinary."""

    dialect: str
    participants: tuple
    functions: tuple

    def __init__(self, dialect, runtime, events, relations, branes, transactions):
        object.__setattr__(self, "dialect", dialect)
        classes = runtime, events, relations, branes, transactions
        object.__setattr__(self, "participants", _implementations(*classes))
        modules = {
            loaded_modules[cls.__module__]
            for cls in (
                *classes,
                RuntimeService,
                BraneRegistryService,
                FunctionToolModelSettlementCommand,
            )
        }
        modules.update(
            (
                parents,
                loaded_modules[statement.__module__],
                loaded_modules[ModelMoveCompletion.__module__],
                import_module("branespace.data_layer.common.agent_custody.graph_sets.read"),
            )
        )
        if dialect != "sqlite":
            modules.add(runtime_rows)
        if dialect in ("mysql", "oracle", "sqlserver"):
            modules.add(import_module(f"branespace.data_layer.{dialect}.database.statements"))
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
            session.relations,
            session.branes,
            session.transactions,
        )
        return (
            native_readers_match(owners, self.participants, session._connection)
            and _commands_match(session)
            and all(
                getattr(owner, "_transactions", session.transactions) is session.transactions
                for owner in owners[:4]
            )
            and all(getattr(module, name) is value for module, name, value in self.functions)
            and all(globals().get(name) is value for name, value in _FIXED_FUNCTIONS)
            and all(
                vars(cls).get(name) is value
                for cls, methods in _FIXED_IMPLEMENTATIONS
                for name, value in methods
            )
        )

    def apply(self, session, command, *, scope):
        admitted = session.transactions._storage_phase
        if (
            type(admitted) is not StorageObservationPhase
            or admitted.session is not session
            or scope is None
            or admitted.scope is not scope
            or session.transactions._scope is not scope
        ):
            raise TransactionScopeError("Model settlement requires its original admitted writer.")
        if not self.matches(session):
            return None
        fixed = None
        try:
            if type(command) is not FunctionToolModelSettlementCommand:
                raise ValueError("Model settlement requires its exact command.")
            original, command = command, command.detached_for_apply()
            session._require_read_participants()
            admitted.require_unchanged(scope, admitted._initial)
            if not same_canonical_facts(command.history, admitted.observation.history):
                raise TransactionScopeError("Model settlement belongs to another history.")
            fixed = _ClosedCommandPhase(session, scope, admitted.observation, self.dialect)
            session.transactions._storage_phase = fixed
            move = _parents(session, command, dialect=self.dialect)
            # The complete native write program was pinned above. It appends
            # this Move's model facts/relationship and settles the Move only.
            # Its trace shares the authorization invocation-id selector, so
            # authorization proofs are deliberately invalidated even here.
            with prompt_domain_command(session.transactions, preserved=("catalog",)):
                result = _write(fixed, command, move)
            if not self.matches(session):
                raise TransactionScopeError("Model settlement changed its native participants.")
            witness = fixed.witness()
            fixed.close()
            session.transactions._storage_phase = admitted
            session._require_read_participants()
            admitted.require_scope(scope)
            admitted._accepted = admitted, witness
            return replace(result, command=original)
        except BaseException:
            admitted.close()
            raise
        finally:
            if fixed is not None:
                fixed.close()
            session.transactions._storage_phase = admitted


_FIXED_IMPLEMENTATIONS = graph_reader_implementations(
    _ModelSettlementRuntime,
    ModelMoveCompletion,
    RuntimeService,
    BraneRegistryService,
    FunctionToolModelSettlementCommand,
)
_COMMAND_IMPLEMENTATIONS = _implementations(
    ObservedRuntimeCommands,
    ObservedBraneCommands,
    RuntimeService,
    BraneRegistryService,
)

_FIXED_FUNCTIONS = tuple(
    (name, value) for name, value in tuple(globals().items()) if type(value) is FunctionType
)


def append_single_model_start(session, intent, started, *, scope, dialect):
    from branespace.data_layer.common.agent_custody.graph_sets.command import (
        original_graph_command,
        write_graph,
    )
    from branespace.data_layer.common.agent_custody.graph_sets.events import original_event_store
    from branespace.data_layer.common.agent_custody.graph_sets.write import RelationProjectionWriter
    from branespace.data_layer.common.transactions.phase import (
        poison_failed_fragment,
        repository_write,
    )
    from branespace.kernel.domain.agents.runs.agent_run_primitives import (
        AGENT_RUN_EVENT_SOURCE,
        AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    )
    from branespace.kernel.domain.models.model_invocations import (
        MODEL_INVOCATION_EVENT_SOURCE,
        MODEL_INVOCATION_STARTED_EVENT_TYPE,
    )
    from branespace.kernel.domain.substrate.events import validate_optional_actor_id

    phase = session.transactions._storage_phase
    writer = RelationProjectionWriter(session._connection, session.transactions, dialect)
    if (
        type(phase) is not StorageObservationPhase
        or phase.session is not session
        or scope is None
        or phase.scope is not scope
        or not original_graph_command()
        or not original_event_store(writer, session.events)
    ):
        return NotImplemented
    events = (intent, started)
    kinds = (
        (AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE, AGENT_RUN_EVENT_SOURCE),
        (MODEL_INVOCATION_STARTED_EVENT_TYPE, MODEL_INVOCATION_EVENT_SOURCE),
    )
    if (
        any(
            type(event) is not dict or set(event) != {"event_type", "source", "actor_id", "payload"}
            for event in events
        )
        or tuple((event["event_type"], event["source"]) for event in events) != kinds
        or intent["actor_id"] != started["actor_id"]
        or intent["payload"]["child_model_invocation_id"] != started["payload"]["invocation_id"]
    ):
        raise TransactionScopeError("Model start differs from its ordered inference intent.")
    validate_optional_actor_id(intent["actor_id"])
    phase.require_scope(scope)
    session.transactions.require_active_for_connection(scope, connection=session._connection)
    store = session.events
    preserved = frozenset.intersection(
        *(
            frozenset(
                store._prompt_event_preserved(
                    event["event_type"], event["source"], event["payload"]
                )
            )
            for event in events
        )
    )
    with poison_failed_fragment(phase), repository_write(store, scope, prompt_unchanged=preserved):
        result = write_graph(
            writer, store, events, allowed=set(kinds), nodes=(), links=(), confirm_writer=True
        )
    return result if result is NotImplemented else result[0]

"""Fixed canonical commands sharing one selected-storage writer."""

from contextlib import contextmanager
from itertools import islice

from branespace.data_layer.agent_custody.graph_sets.ordered_events import prepare_relation_events
from branespace.data_layer.agent_custody.graph_sets.write import (
    RelationProjectionWriter,
    _graph_bind,
    _graph_rows,
    _graph_table,
    project_relations,
    relation_set_savepoint,
)
from branespace.data_layer.transactions import ImplementationBindings
from branespace.data_layer.transactions.phase import repository_write
from branespace.kernel.domain.extensions.runtime import (
    require_non_empty,
    validate_job_state,
    validate_move_state_value,
    validate_payload,
    validate_run_state_value,
)
from branespace.kernel.domain.substrate.branes import (
    BraneValidationError,
    RelationDraft,
    RelationParticipant,
    relation_brane_target_ids,
    validate_relation_participants,
    validate_relation_schema_version,
    validate_relation_weight,
)
from branespace.kernel.domain.substrate.events import validate_optional_actor_id
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.branes.service import (
    BraneRegistryService,
    prepare_relation_creation_events,
)
from branespace.kernel.services.extensions.runtime.service import RuntimeService


def capture_command_implementations(namespace):
    """Pin fixed command programs at import; retain no facts or authority."""
    from types import FunctionType

    bindings, seen = [], set()

    def append(owner, name, value):
        key = id(owner), name
        if key not in seen:
            seen.add(key)
            bindings.append((owner, name, value))

    for name, value in tuple(namespace.items()):
        if not callable(value):
            continue
        append(namespace, name, value)
        if isinstance(value, type):
            for cls in value.__mro__:
                if cls.__module__.startswith("branespace."):
                    members = vars(cls)
                    for key, member in members.items():
                        if type(member) in (FunctionType, staticmethod, classmethod):
                            append(members, key, member)
    return ImplementationBindings(bindings)


def command_implementations_current(bindings, *, participants=()):
    """Substituted helpers keep ordinary execution, without write-set reuse."""
    from types import FunctionType

    if type(bindings) is ImplementationBindings:
        current = bindings.current()
    else:
        current = all(namespace.get(name) is original for namespace, name, original in bindings)
    if not current:
        return False
    for participant in participants:
        if any(
            type(vars(cls).get(name)) in (FunctionType, staticmethod, classmethod)
            for name in vars(participant)
            for cls in type(participant).__mro__
        ):
            return False
    return True


def current_message_content(session, store, *, dialect):
    """Only the selected adapter's unchanged content reader can lend verified bodies."""
    from importlib import import_module

    prefix = {
        "sqlite": "SQLite",
        "postgresql": "PostgreSQL",
        "mysql": "MySQL",
        "oracle": "Oracle",
        "sqlserver": "SQLServer",
    }[dialect]
    path = ".substrate.content.store" if dialect == "sqlite" else ".substrate.content"
    module = import_module(f"branespace.data_layer.{dialect}{path}")
    if store is not session.structured_content or type(store) is not getattr(
        module, prefix + "StructuredContentStore"
    ):
        return False
    readable = store._require_readable
    return (
        store._connection is session._connection
        and store._transactions is session.transactions
        and getattr(readable, "__self__", None) is session
        and getattr(readable, "__func__", None)
        is getattr(session.require_coherent_read, "__func__", None)
        and command_implementations_current(
            module._PROMPT_CONTENT_IMPLEMENTATIONS, participants=(store,)
        )
    )


class FixedPromptObservation:
    """Private loan from an admitted writer to its exact captured command.

    The protected SQLite/Oracle interval excludes other writers. Only explicit
    callback-free fragments can advance the native frontier; between fragments
    it must remain unchanged. No authority result or native witness leaves this
    command, and unclassified commands never acquire this loan.
    """

    def __init__(self, admitted, fixed, *, domains, program):
        from importlib import import_module

        from . import observations
        from .observations import TransactionObservations, _PromptWriteInterval

        self.phase, self.admitted, self.program = fixed, admitted, program
        self._program = program
        self.transactions = fixed.session.transactions
        self.interval = getattr(self.transactions, "_prompt_write_interval", None)
        self.proofs, self.active, self.writing = {}, False, False
        self.records = TransactionObservations(self._read_witness)
        if (
            not domains
            or getattr(fixed.session, "_prompt_observations", None) is None
            or type(self.interval) is not _PromptWriteInterval
            or self.interval.dialect not in ("sqlite", "oracle")
            or self.interval.session is not fixed.session
            or self.interval.scope is not fixed.scope
            or self.interval.depth
            or self.transactions._storage_phase is not admitted
            or not program()
        ):
            return
        admitted.require_scope(fixed.scope)
        batch = getattr(fixed.session, "_observe_prompt_read_set", None)
        path = (
            "sqlite.agents.conversation_turns.composition"
            if self.interval.dialect == "sqlite"
            else "oracle.agents.composition.session"
        )
        native = import_module("branespace.data_layer." + path)
        original_batch = getattr(native, "_PROMPT_READ_SET_OBSERVER", None)
        original = (
            original_batch is not None
            and getattr(batch, "__self__", None) is fixed.session
            and getattr(batch, "__func__", None) is original_batch
            and observations.observe_prompt_read_set is observations._PROMPT_READ_SET_IMPLEMENTATION
        )
        acquired = (
            batch(domains)
            if original
            else {
                domain: fixed.session.observe_prompt_reads(dependency=domain) for domain in domains
            }
        )
        self.proofs = {domain: proof for domain, proof in acquired.items() if proof is not None}
        if not self.proofs:
            return
        self.generation = next(iter(self.proofs.values())).local_owner.prompt_generation
        self.frontier = self.interval._witness()

    @contextmanager
    def activate(self):
        if not self.proofs:
            yield
            return
        self.active = True
        self.phase._prompt_observation_loan = self
        try:
            yield
        finally:
            if not self.program():
                self._retire()
            self.active = False
            self.proofs.clear()
            self.records.clear()
            self.phase._prompt_observation_loan = None

    def _retire(self):
        # Losing this command's eligibility also ends preservation for OTHER
        # prompt keys at commit, not merely the entries borrowed by this loan.
        self.interval.safe = False
        self.proofs.clear()
        self.records.clear()

    def _eligible(self, dependency):
        phase, interval = self.phase, self.interval
        if dependency not in self.proofs:
            return False
        if not self.active or self.writing or interval.depth != 1:
            self.records.clear()
            return False
        if (
            self.transactions._storage_phase is not phase
            or getattr(phase, "_prompt_observation_loan", None) is not self
            or not interval.safe
            or dependency not in interval.preserved
            or not self.program()
            or getattr(getattr(phase, "_exit_owner", None), "_suspended", False)
        ):
            self._retire()
            return False
        phase.require_scope(phase.scope)
        # Session context and custody are sampled at native boundaries; this
        # local eligibility still rejects a retired physical profile.
        if interval.dialect == "oracle" and not self.transactions._writer_change_tracking():
            self._retire()
            return False
        if not self._fixed_native_segment() and interval._witness() != self.frontier:
            self._retire()
            raise TransactionScopeError("Fixed command changed outside its owned fragment.")
        proof = self.proofs.get(dependency)
        return proof is not None and proof.local_owner.prompt_generation == self.generation

    def _fixed_native_segment(self):
        """Only the captured invocation program can omit internal native probes."""
        from .observations import _PROMPT_INTERVAL_HANDOFF_METHODS, _PromptWriteInterval
        from .phase import _ClosedCommandPhase, closed_writer_lifetime_active

        phase, interval = self.phase, self.interval
        if (
            interval.dialect != "oracle"
            or type(interval) is not _PromptWriteInterval
            or self.program is not self._program
            or type(phase) is not _ClosedCommandPhase
            or getattr(phase, "_invocation_observations", None) is not self
            or getattr(phase, "_invocation_store", None) is None
            or any(
                getattr(getattr(interval, name), "__self__", None) is not interval
                or getattr(getattr(interval, name), "__func__", None) is not original
                for name, original in _PROMPT_INTERVAL_HANDOFF_METHODS
            )
        ):
            return False
        return closed_writer_lifetime_active(self.transactions, phase.scope)

    def proof(self, dependency):
        return self.proofs.get(dependency) if self._eligible(dependency) else None

    def _read_witness(self):
        return self.frontier if self._eligible("authorization") else None

    @contextmanager
    def owned_fragment(self):
        # Only the captured command calls this around its known writes. The
        # command's eligibility is checked before and after, never inherited by
        # a public callback or a nested replacement program.
        eligible = self._eligible("authorization") if self.proofs else False
        self.writing = True
        self.records.clear()
        try:
            yield
        except BaseException:
            if self.interval is not None:
                self.interval.safe = False
            raise
        finally:
            self.writing = False
        current = self.program()
        if not current and self.interval is not None:
            self._retire()
        elif eligible and self.interval.safe:
            self.frontier = self.interval._witness()
        else:
            self.proofs.clear()


def eligible_fixed_observation(transactions, *, dependency="authorization"):
    """Return only the exact enrolled command with a live unchanged proof."""
    phase = getattr(transactions, "_storage_phase", None)
    loan = getattr(phase, "_prompt_observation_loan", None)
    return (
        phase
        if type(loan) is FixedPromptObservation and loan.proof(dependency) is not None
        else None
    )


def read_prompt_authorization(session, observations, key, read, **retention):
    """On a closed writer, a miss belongs to its original adapter reader."""
    from .phase import _ClosedCommandPhase

    phase = getattr(getattr(session, "transactions", None), "_storage_phase", None)
    if type(phase) is _ClosedCommandPhase:
        value = observations.retained_in_session(session, key, dependency="authorization")
        return read() if value is NotImplemented else value
    # The fixed authorization readers acquire provenance and ceremony facts.
    # Credential release and permission checks use their own current authority.
    return observations.read_in_session(
        session,
        key,
        read,
        dependency="authorization",
        allow_snapshot_result=True,
        **retention,
    )


def read_phase_authority(transactions, connection, key, read):
    """Read raw boundary rows once per unchanged native phase, never a verdict."""
    from .admission_rows import phase_record_observations
    from .phase import StorageObservationPhase

    phase = getattr(transactions, "_storage_phase", None)
    if type(phase) is StorageObservationPhase:
        records = phase_record_observations(phase)
        if records is None:
            return read()
    elif eligible_fixed_observation(transactions) is not None:
        records = phase._prompt_observation_loan.records
    else:
        return read()
    if (
        phase.session.transactions is not transactions
        or phase.session._connection is not connection
        or transactions._connection is not connection
    ):
        raise TransactionScopeError("Current rows belong to another native owner.")
    phase.require_scope(phase.scope)
    return records.read(("direct_authority_rows", key), read)


class ObservedRuntimeCommands:
    """Keep domain rules in RuntimeService and SQL ownership in the adapter.

    No provider or application callback runs inside a command. Detach caller
    mappings before entering the fixed write boundary; prior unowned mutations
    and failures are never acknowledged by a later successful command.
    """

    def __init__(self, *, runtime, events, transactions, dialect=None):
        self._dialect = dialect
        self._transactions = transactions
        self._runtime, self._events = runtime, events
        self._service = RuntimeService(runtime=runtime, events=events, transactions=transactions)

    def initialize_first_move(self, allocation, **options):
        from branespace.data_layer.agent_custody.terminal.lifecycle import initialize_runtime

        return initialize_runtime(self, allocation, program=_INITIAL_COMMAND_PROGRAM, **options)

    def initialize_running_move(self, identities, **options):
        from branespace.data_layer.agent_custody.terminal.lifecycle import initialize_running_move

        return initialize_running_move(
            self, identities=identities, program=_INITIAL_COMMAND_PROGRAM, **options
        )

    def advance_sequence_move(self, **options):
        from branespace.data_layer.agent_custody.terminal.lifecycle import advance_sequence_move

        return advance_sequence_move(self, program=_INITIAL_COMMAND_PROGRAM, **options)

    def initialize_sequential_parents(self, **options):
        from branespace.data_layer.agent_custody.terminal.lifecycle import (
            initialize_sequential_parents,
        )

        return initialize_sequential_parents(self, program=_INITIAL_COMMAND_PROGRAM, **options)

    def finish_single_move(self, **options):
        from branespace.data_layer.agent_custody.terminal.lifecycle import settle_runtime

        return settle_runtime(self, program=_INITIAL_COMMAND_PROGRAM, **options)

    def finish_observed_single_move(self, *, expected_records, **options):
        from branespace.data_layer.agent_custody.terminal.lifecycle import settle_runtime

        return settle_runtime(
            self, expected_records=expected_records, program=_INITIAL_COMMAND_PROGRAM, **options
        )

    def finish_validated_agent_run(self, *, closing, expected_records, **options):
        from branespace.data_layer.agent_custody.terminal.lifecycle import settle_runtime

        return settle_runtime(
            self,
            expected_records=expected_records,
            closing=closing,
            program=_INITIAL_COMMAND_PROGRAM,
            **options,
        )

    def _require_participants(self):
        for participant in (self._runtime, self._events):
            if (
                participant._connection is not self._transactions._connection
                or getattr(participant, "_transactions", self._transactions)
                is not self._transactions
            ):
                raise TransactionScopeError("Runtime command participants belong to another owner.")

    def create_job_in_current_transaction(self, *, scope, job_type, payload, actor_id):
        job_type = str.__str__(require_non_empty("job_type", job_type))
        payload = to_json_compatible(payload)
        validate_payload(payload)
        actor_id = validate_optional_actor_id(actor_id)
        actor_id = None if actor_id is None else str.__str__(actor_id)
        self._require_participants()
        with repository_write(
            self, scope, history_unchanged=True, prompt_unchanged=("catalog", "authorization")
        ):
            return self._service.create_job_in_current_transaction(
                scope=scope, job_type=job_type, payload=payload, actor_id=actor_id
            )

    def transition_job_in_current_transaction(self, *, scope, job_id, state, actor_id):
        job_id = str.__str__(require_non_empty("job_id", job_id))
        state = validate_job_state(state)
        actor_id = validate_optional_actor_id(actor_id)
        actor_id = None if actor_id is None else str.__str__(actor_id)
        self._require_participants()
        with repository_write(
            self, scope, history_unchanged=True, prompt_unchanged=("catalog", "authorization")
        ):
            return self._service.transition_job_in_current_transaction(
                scope=scope, job_id=job_id, state=state, actor_id=actor_id
            )

    def create_run_in_current_transaction(self, *, scope, job_id, actor_id):
        job_id = str.__str__(require_non_empty("job_id", job_id))
        actor_id = _actor_id(actor_id)
        self._require_participants()
        with repository_write(
            self, scope, history_unchanged=True, prompt_unchanged=("catalog", "authorization")
        ):
            return self._service.create_run_in_current_transaction(
                scope=scope,
                job_id=job_id,
                actor_id=actor_id,
            )

    def transition_run_in_current_transaction(self, *, scope, run_id, state, actor_id):
        run_id = str.__str__(require_non_empty("run_id", run_id))
        state, actor_id = validate_run_state_value(state), _actor_id(actor_id)
        self._require_participants()
        with repository_write(
            self, scope, history_unchanged=True, prompt_unchanged=("catalog", "authorization")
        ):
            return self._service.transition_run_in_current_transaction(
                scope=scope,
                run_id=run_id,
                state=state,
                actor_id=actor_id,
            )

    def create_move_in_current_transaction(self, *, scope, run_id, move_type, payload, actor_id):
        run_id = str.__str__(require_non_empty("run_id", run_id))
        move_type = str.__str__(require_non_empty("move_type", move_type))
        payload = to_json_compatible(payload)
        validate_payload(payload)
        actor_id = _actor_id(actor_id)
        self._require_participants()
        with repository_write(
            self, scope, history_unchanged=True, prompt_unchanged=("catalog", "authorization")
        ):
            return self._service.create_move_in_current_transaction(
                scope=scope,
                run_id=run_id,
                move_type=move_type,
                payload=payload,
                actor_id=actor_id,
            )

    def transition_move_in_current_transaction(self, *, scope, move_id, state, actor_id):
        move_id = str.__str__(require_non_empty("move_id", move_id))
        state, actor_id = validate_move_state_value(state), _actor_id(actor_id)
        self._require_participants()
        with repository_write(
            self, scope, history_unchanged=True, prompt_unchanged=("catalog", "authorization")
        ):
            return self._service.transition_move_in_current_transaction(
                scope=scope,
                move_id=move_id,
                state=state,
                actor_id=actor_id,
            )


_INITIAL_COMMAND_PROGRAM = capture_command_implementations(
    {
        "commands": ObservedRuntimeCommands,
        "runtime": RuntimeService,
    }
)


class ObservedBraneCommands:
    """Canonical graph writes sharing kernel validation and one selected writer."""

    def __init__(self, *, branes, relations, events, transactions, dialect, write_program=None):
        if dialect not in {"sqlite", "postgresql", "mysql", "oracle", "sqlserver"}:
            raise ValueError("Canonical graph adapter is unavailable.")
        self._dialect, self._write_program = dialect, write_program
        self._transactions = transactions
        self._branes, self._relations, self._events = branes, relations, events
        self._service = BraneRegistryService(
            branes=branes,
            relations=relations,
            events=events,
            transactions=transactions,
        )

    def _require_participants(self):
        for participant in (self._branes, self._relations, self._events):
            if (
                participant._connection is not self._transactions._connection
                or getattr(participant, "_transactions", self._transactions)
                is not self._transactions
            ):
                raise TransactionScopeError("Graph command participants belong to another owner.")

    def create_brane_in_current_transaction(self, *, scope, brane_type, actor_id):
        brane_type = str.__str__(require_non_empty("brane_type", brane_type))
        actor_id = _actor_id(actor_id)
        self._require_participants()
        with repository_write(self, scope):
            return self._service.create_brane_in_current_transaction(
                scope=scope,
                brane_type=brane_type,
                actor_id=actor_id,
            )

    def create_relation_in_current_transaction(
        self,
        *,
        scope,
        relation_type,
        participants,
        actor_id,
        weight=1.0,
        schema_version=1,
    ):
        relation_type = str.__str__(require_non_empty("relation_type", relation_type))
        participants = tuple(participants)
        validate_relation_participants(participants)
        participants = tuple(_participant(item) for item in participants)
        validate_relation_participants(participants)
        weight = validate_relation_weight(weight)
        schema_version = int.__int__(validate_relation_schema_version(schema_version))
        actor_id = _actor_id(actor_id)
        self._require_participants()
        preserved = self._prompt_relation_domains(relation_type, participants)
        if len(participants) <= 1000 and self._native_graph_available():
            from branespace.kernel.services.branes.service import existing_relation_brane_ids

            self._transactions.require_active(scope)
            draft = RelationDraft(relation_type, participants, weight, schema_version)
            existing = existing_relation_brane_ids(self._branes, participants)
            return self._write_relation_drafts(
                scope,
                (draft,),
                actor_id,
                existing=existing,
                preserved=preserved,
            )[0]
        with repository_write(self, scope, prompt_unchanged=preserved):
            return self._service.create_relation_in_current_transaction(
                scope=scope,
                relation_type=relation_type,
                participants=participants,
                actor_id=actor_id,
                weight=weight,
                schema_version=schema_version,
            )

    def supports_linked_brane_creation(self, scope):
        from branespace.data_layer.agent_custody.graph_sets.command import original_graph_command

        self._transactions.require_active(scope)
        return self._native_graph_available() and original_graph_command()

    def publish_agent_run_provenance(self, *, scope, participants, actor_id, trace):
        from branespace.data_layer.agent_custody.graph_sets.command import write_graph
        from branespace.data_layer.agent_custody.graph_sets.write import (
            RelationProjectionWriter,
            relation_set_savepoint,
        )
        from branespace.kernel.domain.agents.runs.agent_run_facts import (
            validate_agent_run_model_inference_relation_participants,
        )
        from branespace.kernel.domain.agents.runs.agent_run_primitives import (
            AGENT_RUN_CAPABILITY_NAME,
            AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
        )
        from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
            CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
            CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
            parse_capability_invocation_trace_payload_union,
        )
        from branespace.kernel.services.branes.service import prepare_relation_creation_events

        if not self.supports_linked_brane_creation(scope):
            return NotImplemented
        self._require_participants()
        draft = RelationDraft(
            AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
            validate_agent_run_model_inference_relation_participants(participants),
        )
        (edge,) = prepare_relation_creation_events(
            drafts=(draft,), existing_brane_ids=(), actor_id=_actor_id(actor_id)
        )
        payload = parse_capability_invocation_trace_payload_union(trace["payload"])
        trace = dict(
            trace, actor_id=_actor_id(trace["actor_id"]), payload=to_json_compatible(payload)
        )
        if (
            (trace["event_type"], trace["source"])
            != (CAPABILITY_INVOCATION_TRACED_EVENT_TYPE, CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE)
            or trace["payload"].get("capability_name") != AGENT_RUN_CAPABILITY_NAME
            or trace["payload"].get("selected_provider_plugin_id") != actor_id
            or trace["payload"].get("invocation_state") != "succeeded"
        ):
            raise TransactionScopeError("Agent Run trace differs from its successful provenance.")
        writer = RelationProjectionWriter(
            self._events._connection, self._transactions, self._dialect
        )
        allowed = {
            (edge[1]["event_type"], edge[1]["source"]),
            (trace["event_type"], trace["source"]),
        }
        with (
            repository_write(
                self, scope, history_unchanged=True, prompt_unchanged=("catalog", "authorization")
            ),
            relation_set_savepoint(writer),
        ):
            result = write_graph(
                writer,
                self._events,
                (edge[1], trace),
                allowed=allowed,
                nodes=(),
                links=((edge[0], draft, 0),),
            )
        return NotImplemented if result is NotImplemented else result[0][1]

    def supports_preceding_relations(self, scope):
        return self.supports_linked_brane_creation(scope)

    def supports_linked_content(self, scope, content_store):
        if not self.supports_linked_brane_creation(scope):
            return False
        phase = self._transactions._storage_phase
        return phase is not None and current_message_content(
            phase.session, content_store, dialect=self._dialect
        )

    def create_linked_branes_in_current_transaction(
        self,
        *,
        scope,
        nodes,
        relations,
        parent,
        actor_id,
        preceding_relations=(),
        preceding_actor_id=None,
        required_branes=(),
        structured_content=None,
    ):
        """Create named branes and their adjacent relations in canonical order."""
        return self._publish_linked_graph(
            scope=scope,
            nodes=nodes,
            relations=relations,
            parent=parent,
            actor_id=actor_id,
            preceding_relations=preceding_relations,
            preceding_actor_id=preceding_actor_id,
            required_branes=required_branes,
            structured_content=structured_content,
        )

    def _publish_linked_graph(
        self,
        *,
        scope,
        nodes,
        relations,
        parent,
        actor_id,
        preceding_relations,
        preceding_actor_id,
        required_branes,
        structured_content,
        turn=None,
    ):
        from branespace.data_layer.agent_custody.graph_sets.command import GraphBody, write_graph
        from branespace.kernel.domain.substrate.branes import (
            BRANE_CREATED_EVENT_TYPE,
            BRANE_EVENT_SOURCE,
            RELATION_CREATED_EVENT_TYPE,
            RELATION_EVENT_SOURCE,
        )

        self._require_participants()
        if not self.supports_linked_brane_creation(scope):
            raise TransactionScopeError("Linked graph changed its original writer.")
        if (
            type(nodes) is not tuple
            or not 1 <= len(nodes) <= 2
            or type(parent) is not tuple
            or len(parent) != 2
            or type(relations) is not tuple
            or type(preceding_relations) is not tuple
            or not relations
            or len(relations) + len(preceding_relations) > 100
            or type(required_branes) is not tuple
            or len(required_branes) > 100
        ):
            raise BraneValidationError("Linked graph has invalid selectors.")
        for key, kind in (*nodes, parent, *required_branes):
            if type(key) is not str or type(kind) is not str or not key or not kind:
                raise BraneValidationError(
                    "Linked graph branes require exact identities and types."
                )
        node_ids = {key for key, _ in nodes}
        if (
            len(node_ids) != len(nodes)
            or parent[0] in node_ids
            or any(key in node_ids for key, _ in required_branes)
            or any(type(draft) is not RelationDraft for draft in (*preceding_relations, *relations))
        ):
            raise BraneValidationError("Linked graph branes or relation drafts are ambiguous.")
        for draft in (*preceding_relations, *relations):
            draft.__post_init__()
        if sum(len(draft.participants) for draft in (*preceding_relations, *relations)) > 1000:
            raise BraneValidationError("Relation participant set exceeds its bound.")
        # The mandatory parent and all preexisting brane endpoints are read
        # together. Event/object/Run endpoints retain their normal kernel rules.
        required = {
            target
            for draft in relations
            for target in relation_brane_target_ids(draft.participants)
        }
        earlier = {
            target
            for draft in preceding_relations
            for target in relation_brane_target_ids(draft.participants)
        }
        if earlier & node_ids:
            raise BraneValidationError(
                "A preceding relation references a brane before its creation."
            )
        keys = tuple(
            sorted(
                ({parent[0]} | required | earlier | {key for key, _ in required_branes}) - node_ids
            )
        )
        from branespace.data_layer.agent_custody.graph_sets.read import graph_target_types

        existing = graph_target_types(self._branes, keys, self._transactions._storage_phase)
        if existing[parent[0]] != parent[1]:
            raise BraneValidationError("Linked graph parent has a different brane type.")
        if any(existing[key] != kind for key, kind in required_branes):
            raise BraneValidationError("Linked graph target has a different brane type.")
        body = None
        if structured_content is not None:
            store, content_brane, schema, content = structured_content
            if content_brane not in node_ids or not self.supports_linked_content(scope, store):
                raise TransactionScopeError("Graph content changed its publication owner.")
            body = GraphBody.prepare(content_brane, schema, content)
        actor_id = _actor_id(actor_id)
        preceding_actor_id = _actor_id(preceding_actor_id)
        prefix = prepare_relation_creation_events(
            drafts=preceding_relations,
            existing_brane_ids=existing.keys(),
            actor_id=preceding_actor_id,
        )
        prepared = prepare_relation_creation_events(
            drafts=relations, existing_brane_ids=node_ids | existing.keys(), actor_id=actor_id
        )
        creations = tuple(
            dict(
                event_type=BRANE_CREATED_EVENT_TYPE,
                source=BRANE_EVENT_SOURCE,
                actor_id=actor_id,
                payload={"brane_id": key, "brane_type": kind},
            )
            for key, kind in nodes
        )
        writer = RelationProjectionWriter(
            self._transactions._connection, self._transactions, self._dialect
        )
        turn_events = (
            ()
            if turn is None
            else ((turn.fields,) if turn.construction is None else (turn.construction, turn.fields))
        )
        with repository_write(self, scope), relation_set_savepoint(writer):
            result = write_graph(
                writer,
                self._events,
                (
                    *(fields for _, fields in prefix),
                    *creations,
                    *(fields for _, fields in prepared),
                    *turn_events,
                ),
                allowed={
                    (BRANE_CREATED_EVENT_TYPE, BRANE_EVENT_SOURCE),
                    (RELATION_CREATED_EVENT_TYPE, RELATION_EVENT_SOURCE),
                }
                | {(event["event_type"], event["source"]) for event in turn_events},
                nodes=tuple((key, kind, i) for i, (key, kind) in enumerate(nodes, len(prefix))),
                body=body,
                turn=turn,
                links=tuple(
                    (key, draft, i)
                    for i, ((key, _), draft) in enumerate(
                        zip(prefix, preceding_relations, strict=True)
                    )
                )
                + tuple(
                    (key, draft, i)
                    for i, ((key, _), draft) in enumerate(
                        zip(prepared, relations, strict=True), len(prefix) + len(nodes)
                    )
                ),
            )
            if turn is not None:
                if result is NotImplemented:
                    return NotImplemented
                event_index = -1 if turn.handoff is None else -2
                return result[0][event_index], result[3]
            if result is not NotImplemented:
                _, branes, links = result
                return tuple(branes[key] for key, _ in nodes), tuple(
                    links[key] for key, _ in prepared
                )
            # Large valid envelopes keep the same assigned node IDs and kernel
            # relation policy. No application link producer is invoked again.
            if preceding_relations:
                _create_relation_set(
                    self, preceding_relations, preceding_actor_id, existing=existing.keys()
                )
            branes = []
            for (key, kind), fields in zip(nodes, creations, strict=True):
                event = self._events.append(**fields)
                branes.append(
                    self._branes.create_brane(
                        brane_id=key, brane_type=kind, source_event_id=event.id
                    )
                )
            links = _create_relation_set(
                self, relations, actor_id, existing=node_ids | existing.keys()
            )
            if body is not None:
                stored = store.publish(
                    brane_id=content_brane, schema_id=schema, content=content, scope=scope
                )
                if stored != body.stored:
                    raise TransactionScopeError("Graph content differs from its publication.")
            return tuple(branes), links

    def _native_graph_available(self, *, ordinary_writer=False):
        from branespace.data_layer.agent_custody.terminal.model_settlement import (
            ModelSettlementAdapter,
        )

        phase = getattr(self._transactions, "_storage_phase", None)
        session = getattr(phase, "session", None)
        if phase is None and ordinary_writer and self._transactions._scope is not None:
            session = getattr(self._transactions, "_prompt_session", None)
        return (
            session is not None
            and session.brane_commands is self
            and type(self._write_program) is ModelSettlementAdapter
            and self._write_program.dialect == self._dialect
            and self._write_program.matches(session)
            and command_implementations_current(_COMMAND_IMPLEMENTATIONS)
        )

    def _prompt_relation_domains(self, kind, participants):
        # Catalog/authorization graph closures follow BRANE anchors. The exact
        # Memory recall relation has only Move/event targets, so cannot add a
        # touching relation to either closure. A caller's generic BRANE target
        # cannot be assumed to name a Context generation instead of an authority.
        if (
            kind == "core.move.attempted_memory_recall"
            and len(participants) == 3
            and tuple((item.role, item.target_type.value, item.position) for item in participants)
            == (
                ("move", "move", 1),
                ("memory_recall_intent_event", "event", 2),
                ("memory_recall_outcome_event", "event", 3),
            )
            and self._native_graph_available()
        ):
            return ("catalog", "authorization")
        return ()

    def get_brane(self, brane_id):
        self._require_participants()
        return self._service.get_brane(brane_id)

    def get_branes(self, brane_ids):
        self._require_participants()
        return self._branes.get_branes(brane_ids)

    def create_relations_in_current_transaction(self, *, scope, relations, actor_id):
        # Materialize and validate caller values before the fixed native command.
        drafts = tuple(islice(relations, 101))
        if len(drafts) > 100 or any(type(item) is not RelationDraft for item in drafts):
            raise BraneValidationError("Relation set is invalid or exceeds its bound.")
        captured, remaining = [], 1000
        for item in drafts:
            participants = tuple(islice(item.participants, remaining + 1))
            if len(participants) > remaining:
                raise BraneValidationError("Relation participant set exceeds its bound.")
            remaining -= len(participants)
            captured.append(
                RelationDraft(
                    str.__str__(item.relation_type),
                    tuple(_participant(p) for p in participants),
                    validate_relation_weight(item.weight),
                    int.__int__(validate_relation_schema_version(item.schema_version)),
                )
            )
        drafts = tuple(captured)
        actor_id = _actor_id(actor_id)
        self._require_participants()
        self._transactions.require_active(scope)
        if not drafts:
            return ()
        return self._write_relation_drafts(scope, drafts, actor_id)

    def _write_relation_drafts(self, scope, drafts, actor_id, *, existing=None, preserved=()):
        phase = self._transactions._storage_phase
        try:
            writer = RelationProjectionWriter(
                self._transactions._connection, self._transactions, self._dialect
            )
            with (
                repository_write(self, scope, prompt_unchanged=preserved),
                relation_set_savepoint(writer),
            ):
                return _create_relation_set(self, drafts, actor_id, existing=existing)
        except BaseException:
            # A caught failure may not turn a partial/rolled-back command into
            # acknowledged phase writes. The enclosing admitted writer aborts.
            if phase is not None:
                phase.close()
            raise


def _sealed_prompt_writer_exit(interval):
    """Borrow, never consume, the exact closed phase's immediate exit receipt."""
    from threading import get_ident

    from .phase import _ClosedWriterExit, _ConfirmedWriterExit

    if interval.dialect != "oracle":
        return None
    scope, manager = interval.scope, interval.transactions
    receipt = getattr(scope, "_closed_writer_exit", None)
    if receipt is None:
        return None
    if type(receipt) is not _ConfirmedWriterExit or type(receipt.issuer) is not _ClosedWriterExit:
        raise TransactionScopeError("Prompt writer exit evidence is invalid.")
    issuer = receipt.issuer
    if (
        issuer._receipt is not receipt
        or not issuer._closed
        or issuer._suspended
        or issuer.transactions is not manager
        or issuer.scope is not scope
        or issuer.connection is not manager._connection
        or issuer.thread != get_ident()
        or receipt.transactions is not manager
        or receipt.scope is not scope
        or receipt.connection is not manager._connection
        or receipt.thread != get_ident()
        or receipt.native_witness is None
        or manager._storage_phase is not None
        or manager._scope is not scope
        or scope.manager is not manager
        or scope.connection is not manager._connection
        or scope.thread_id != get_ident()
        or scope.outcome != "active"
        or manager._uncertain
        or getattr(manager, "_observation_retired", False)
        or manager._connection.autocommit
        or not manager._connection.transaction_in_progress
        or interval.session.transactions is not manager
        or interval.session._connection is not manager._connection
    ):
        raise TransactionScopeError("Prompt writer exit evidence lost its checked owner.")
    return receipt


def _fixed_prompt_finish(interval):
    if interval.dialect != "oracle":
        return False
    from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork

    from .fact_readers import clock_components, fixed_fact_program
    from .observations import _PROMPT_INTERVAL_HANDOFF_METHODS, _PromptWriteInterval

    return (
        type(interval) is _PromptWriteInterval
        and interval.dialect == "oracle"
        and type(interval.transactions) is OracleUnitOfWork
        and interval.transactions._prompt_write_interval is interval
        and not interval.depth
        and interval.safe
        and all(
            getattr(getattr(interval, name), "__self__", None) is interval
            and getattr(getattr(interval, name), "__func__", None) is original
            for name, original in _PROMPT_INTERVAL_HANDOFF_METHODS
        )
        and command_implementations_current(_COMMAND_IMPLEMENTATIONS)
        and fixed_fact_program(interval.components)
        and interval.components.clock == clock_components("oracle")
    )


def settle_prompt_write_interval(interval):
    """Only this callback-free native-wrapper handoff lends the sealed witness."""
    receipt = _sealed_prompt_writer_exit(interval)
    if receipt is not None and _fixed_prompt_finish(interval):
        return interval.finish(_sealed=receipt)
    result = interval.finish()
    # A substituted finish is an outside callback, including work AFTER it
    # invokes the original implementation. It cannot renew the prior seal.
    if receipt is not None and interval._witness() != receipt.native_witness:
        raise TransactionScopeError("A callback changed the sealed prompt writer.")
    return result


def finish_prompt_write_interval(interval, *, sealed=None):
    """Finalize the protected counter under its existing fixed writer custody."""
    from .query_parts import statement

    receipt = _sealed_prompt_writer_exit(interval)
    borrowed = sealed is not None
    if borrowed and sealed is not receipt:
        raise TransactionScopeError("Prompt writer cannot borrow this sealed exit.")
    initial = receipt.native_witness if borrowed else None
    preserved = interval.unchanged(_checked=initial)
    if not borrowed and (
        receipt is not None or not (interval.safe and interval._counter_value is not None)
    ):
        initial = interval._witness()
    if receipt is not None and initial != receipt.native_witness:
        raise TransactionScopeError("The prompt writer changed after its sealed exit.")
    if interval.safe and interval._counter_value is not None:
        clock = interval._counter_value
    else:
        sql, parameters = statement(
            (interval.components.clock.parts(),), dialect=interval.dialect, maximum_rows=1
        )
        records = interval.components.read(interval.session._connection, sql, parameters)
        clock = interval.components.clock.decode(records)
        final = initial if borrowed else interval._witness()
        if receipt is not None and final != initial:
            raise TransactionScopeError("A clock reader changed the sealed prompt writer.")
        if final != initial:
            preserved = frozenset()
    return interval.before, clock[:2] if interval.dialect == "oracle" else clock, preserved


def _existing_targets(writer, drafts):
    targets = tuple(
        sorted(
            {
                target_id
                for draft in drafts
                for target_id in relation_brane_target_ids(draft.participants)
            }
        )
    )
    existing = set()
    for offset in range(0, len(targets), 100):
        selected = targets[offset : offset + 100]
        parameters = {f"id{i}": value for i, value in enumerate(selected)}
        rows = _graph_rows(
            writer,
            "SELECT id FROM "
            + _graph_table(writer, "branes")
            + " WHERE id IN ("
            + ",".join(_graph_bind(writer, key) for key in parameters)
            + ")",
            parameters,
        )
        existing.update(row["id"] for row in rows)
    return existing


def _create_relation_set(owner, drafts, actor_id, *, existing=None):
    writer = RelationProjectionWriter(
        owner._transactions._connection, owner._transactions, owner._dialect
    )
    prepared = prepare_relation_creation_events(
        drafts=drafts,
        existing_brane_ids=_existing_targets(writer, drafts) if existing is None else existing,
        actor_id=actor_id,
    )
    values = prepare_relation_events(writer, owner._events, prepared)
    event_ids = (
        tuple(row[0] for row in values)
        if values is not None
        else tuple(owner._events.append(**fields).id for _, fields in prepared)
    )
    created = tuple(
        (identity, event_id, draft)
        for (identity, _), event_id, draft in zip(prepared, event_ids, drafts, strict=True)
    )
    return project_relations(
        writer,
        created,
        source_fields=prepared if values is not None else (),
        new_events=values or (),
    )


def _actor_id(value):
    value = validate_optional_actor_id(value)
    return None if value is None else str.__str__(value)


def _participant(item):
    captured = RelationParticipant(
        str.__str__(item.role),
        item.target_type,
        str.__str__(item.target_id),
        item.position,
    )
    return RelationParticipant(
        captured.role, captured.target_type, captured.target_id, int.__int__(captured.position)
    )


_COMMAND_IMPLEMENTATIONS = capture_command_implementations(globals())

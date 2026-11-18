"""Fixed canonical commands sharing one selected-storage writer."""

from contextlib import contextmanager
from itertools import islice

from branespace.data_layer.agent_custody.graph_sets.write import (
    RelationProjectionWriter,
    _graph_bind,
    _graph_rows,
    _graph_table,
    project_relations,
    relation_set_savepoint,
)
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
    return tuple(bindings)


def command_implementations_current(bindings, *, participants=()):
    """Substituted helpers keep ordinary execution, without write-set reuse."""
    from types import FunctionType

    if any(namespace.get(name) is not original for namespace, name, original in bindings):
        return False
    for participant in participants:
        shadows = vars(participant)
        if any(name in shadows for cls in type(participant).__mro__
               for name, value in vars(cls).items()
               if type(value) in (FunctionType, staticmethod, classmethod)):
            return False
    return True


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
        if (not domains or getattr(fixed.session, "_prompt_observations", None) is None
                or type(self.interval) is not _PromptWriteInterval
                or self.interval.dialect not in ("sqlite", "oracle")
                or self.interval.session is not fixed.session
                or self.interval.scope is not fixed.scope or self.interval.depth
                or self.transactions._storage_phase is not admitted or not program()):
            return
        admitted.require_scope(fixed.scope)
        batch = getattr(fixed.session, "_observe_prompt_read_set", None)
        path = ("sqlite.agents.conversation_turns.composition" if self.interval.dialect == "sqlite"
                else "oracle.agents.composition.session")
        native = import_module("branespace.data_layer." + path)
        original_batch = getattr(native, "_PROMPT_READ_SET_OBSERVER", None)
        original = (original_batch is not None and getattr(batch, "__self__", None) is fixed.session
                    and getattr(batch, "__func__", None) is original_batch
                    and observations.observe_prompt_read_set is observations._PROMPT_READ_SET_IMPLEMENTATION)
        acquired = (batch(domains) if original else {
            domain: fixed.session.observe_prompt_reads(dependency=domain) for domain in domains
        })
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
        if (self.transactions._storage_phase is not phase
                or getattr(phase, "_prompt_observation_loan", None) is not self
                or not interval.safe or dependency not in interval.preserved or not self.program()
                or getattr(getattr(phase, "_exit_owner", None), "_suspended", False)):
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
        if (interval.dialect != "oracle" or type(interval) is not _PromptWriteInterval
                or self.program is not self._program
                or type(phase) is not _ClosedCommandPhase
                or getattr(phase, "_invocation_observations", None) is not self
                or getattr(phase, "_invocation_store", None) is None
                or any(getattr(getattr(interval, name), "__self__", None) is not interval
                       or getattr(getattr(interval, name), "__func__", None) is not original
                       for name, original in _PROMPT_INTERVAL_HANDOFF_METHODS)):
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
    return phase if type(loan) is FixedPromptObservation and loan.proof(dependency) is not None else None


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
    if (phase.session.transactions is not transactions
            or phase.session._connection is not connection
            or transactions._connection is not connection):
        raise TransactionScopeError("Current rows belong to another native owner.")
    phase.require_scope(phase.scope)
    return records.read(("direct_authority_rows", key), read)


class ObservedRuntimeCommands:
    """Keep domain rules in RuntimeService and SQL ownership in the adapter.

    No provider or application callback runs inside a command. Detach caller
    mappings before entering the fixed write boundary; prior unowned mutations
    and failures are never acknowledged by a later successful command.
    """

    def __init__(self, *, runtime, events, transactions):
        self._transactions = transactions
        self._runtime, self._events = runtime, events
        self._service = RuntimeService(runtime=runtime, events=events, transactions=transactions)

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
        with repository_write(self, scope, history_unchanged=True,
                              prompt_unchanged=("catalog", "authorization")):
            return self._service.create_job_in_current_transaction(
                scope=scope, job_type=job_type, payload=payload, actor_id=actor_id
            )

    def transition_job_in_current_transaction(self, *, scope, job_id, state, actor_id):
        job_id = str.__str__(require_non_empty("job_id", job_id))
        state = validate_job_state(state)
        actor_id = validate_optional_actor_id(actor_id)
        actor_id = None if actor_id is None else str.__str__(actor_id)
        self._require_participants()
        with repository_write(self, scope, history_unchanged=True,
                              prompt_unchanged=("catalog", "authorization")):
            return self._service.transition_job_in_current_transaction(
                scope=scope, job_id=job_id, state=state, actor_id=actor_id
            )

    def create_run_in_current_transaction(self, *, scope, job_id, actor_id):
        job_id = str.__str__(require_non_empty("job_id", job_id))
        actor_id = _actor_id(actor_id)
        self._require_participants()
        with repository_write(self, scope, history_unchanged=True,
                              prompt_unchanged=("catalog", "authorization")):
            return self._service.create_run_in_current_transaction(
                scope=scope, job_id=job_id, actor_id=actor_id,
            )

    def transition_run_in_current_transaction(self, *, scope, run_id, state, actor_id):
        run_id = str.__str__(require_non_empty("run_id", run_id))
        state, actor_id = validate_run_state_value(state), _actor_id(actor_id)
        self._require_participants()
        with repository_write(self, scope, history_unchanged=True,
                              prompt_unchanged=("catalog", "authorization")):
            return self._service.transition_run_in_current_transaction(
                scope=scope, run_id=run_id, state=state, actor_id=actor_id,
            )

    def create_move_in_current_transaction(self, *, scope, run_id, move_type, payload, actor_id):
        run_id = str.__str__(require_non_empty("run_id", run_id))
        move_type = str.__str__(require_non_empty("move_type", move_type))
        payload = to_json_compatible(payload)
        validate_payload(payload)
        actor_id = _actor_id(actor_id)
        self._require_participants()
        with repository_write(self, scope, history_unchanged=True,
                              prompt_unchanged=("catalog", "authorization")):
            return self._service.create_move_in_current_transaction(
                scope=scope, run_id=run_id, move_type=move_type, payload=payload, actor_id=actor_id,
            )

    def transition_move_in_current_transaction(self, *, scope, move_id, state, actor_id):
        move_id = str.__str__(require_non_empty("move_id", move_id))
        state, actor_id = validate_move_state_value(state), _actor_id(actor_id)
        self._require_participants()
        with repository_write(self, scope, history_unchanged=True,
                              prompt_unchanged=("catalog", "authorization")):
            return self._service.transition_move_in_current_transaction(
                scope=scope, move_id=move_id, state=state, actor_id=actor_id,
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
            branes=branes, relations=relations, events=events, transactions=transactions,
        )

    def _require_participants(self):
        for participant in (self._branes, self._relations, self._events):
            if (participant._connection is not self._transactions._connection
                    or getattr(participant, "_transactions", self._transactions) is not self._transactions):
                raise TransactionScopeError("Graph command participants belong to another owner.")

    def create_brane_in_current_transaction(self, *, scope, brane_type, actor_id):
        brane_type = str.__str__(require_non_empty("brane_type", brane_type))
        actor_id = _actor_id(actor_id)
        self._require_participants()
        with repository_write(self, scope):
            return self._service.create_brane_in_current_transaction(
                scope=scope, brane_type=brane_type, actor_id=actor_id,
            )

    def create_relation_in_current_transaction(
        self, *, scope, relation_type, participants, actor_id, weight=1.0, schema_version=1,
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
        with repository_write(self, scope, prompt_unchanged=preserved):
            return self._service.create_relation_in_current_transaction(
                scope=scope, relation_type=relation_type, participants=participants,
                actor_id=actor_id, weight=weight, schema_version=schema_version,
            )

    def _prompt_relation_domains(self, kind, participants):
        from branespace.data_layer.agent_custody.terminal.model_settlement import (
            ModelSettlementAdapter,
        )

        phase = getattr(self._transactions, "_storage_phase", None)
        session = getattr(phase, "session", None)
        # Catalog/authorization graph closures follow BRANE anchors. The exact
        # Memory recall relation has only Move/event targets, so cannot add a
        # touching relation to either closure. A caller's generic BRANE target
        # cannot be assumed to name a Context generation instead of an authority.
        if (kind == "core.move.attempted_memory_recall" and len(participants) == 3
                and tuple((item.role, item.target_type.value, item.position) for item in participants)
                    == (("move", "move", 1), ("memory_recall_intent_event", "event", 2),
                        ("memory_recall_outcome_event", "event", 3))
                and session is not None and session.brane_commands is self
                and type(self._write_program) is ModelSettlementAdapter
                and self._write_program.dialect == self._dialect
                and self._write_program.matches(session)
                and command_implementations_current(_COMMAND_IMPLEMENTATIONS)):
            return ("catalog", "authorization")
        return ()

    def get_brane(self, brane_id):
        self._require_participants()
        return self._service.get_brane(brane_id)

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
        phase = self._transactions._storage_phase
        try:
            with repository_write(self, scope), relation_set_savepoint(RelationProjectionWriter(
                self._transactions._connection, self._transactions, self._dialect,
            )):
                return _create_relation_set(self, drafts, actor_id)
        except BaseException:
            # A caught failure may not turn a partial/rolled-back command into
            # acknowledged phase writes. The enclosing admitted writer aborts.
            if phase is not None:
                phase.close()
            raise


def _create_relation_set(owner, drafts, actor_id):
    writer = RelationProjectionWriter(owner._transactions._connection, owner._transactions, owner._dialect)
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
    prepared = prepare_relation_creation_events(
        drafts=drafts, existing_brane_ids=existing, actor_id=actor_id,
    )
    created = []
    for draft, (identity, fields) in zip(drafts, prepared, strict=True):
        event = owner._events.append(**fields)
        created.append((identity, event.id, draft))
    return project_relations(writer, tuple(created))


def _actor_id(value):
    value = validate_optional_actor_id(value)
    return None if value is None else str.__str__(value)


def _participant(item):
    captured = RelationParticipant(
        str.__str__(item.role), item.target_type, str.__str__(item.target_id), item.position,
    )
    return RelationParticipant(captured.role, captured.target_type, captured.target_id,
                               int.__int__(captured.position))


_COMMAND_IMPLEMENTATIONS = capture_command_implementations(globals())

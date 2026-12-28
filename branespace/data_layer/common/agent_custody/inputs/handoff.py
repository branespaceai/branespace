"""Personal queue handoff and receipt operations under the native reader."""

from contextlib import closing
from functools import wraps
from threading import get_ident

from branespace.data_layer.common.transactions.phase import StorageObservationPhase
from branespace.kernel.domain.agents.routing.attempts import RoutingAttemptConflict
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SUPPORTED_SEQUENTIAL_EXECUTION_PROFILES,
    AGENT_RUN_SUPPORTED_SINGLE_MOVE_EXECUTION_PROFILES,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    ACTIVE_INPUT_STATES,
    INPUT_BRANE,
    INPUT_EVENT,
    INPUT_SOURCE,
    PendingInput,
    PendingInputConflict,
)
from branespace.kernel.domain.agents.sessions.personal_turns import require_local_scope
from branespace.kernel.domain.agents.sessions.session_turns import validate_uuid
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.runtime.direct_intake import (
    require_personal_pending_intake_available,
)

_PROFILES = tuple(
    dict.fromkeys(
        (
            *AGENT_RUN_SUPPORTED_SINGLE_MOVE_EXECUTION_PROFILES,
            *AGENT_RUN_SUPPORTED_SEQUENTIAL_EXECUTION_PROFILES,
        )
    )
)


def native_operation(method):
    """Reuse immutable custody only inside one native call; never across calls."""

    @wraps(method)
    def invoke(self, *args, **kwargs):
        outer = self._operation_admission
        if outer is None:
            current = self._require()
            self._operation_admission = (current, set(), {})
        try:
            self._require()
            return method(self, *args, **kwargs)
        finally:
            if outer is None:
                self._operation_admission = None

    return invoke


class PersonalInputReceiptReads:
    """Read detached handoff facts in the existing native operation on each backend."""

    def pending_signal_at_entry(self):
        """Return the scheduling selectors already acquired by this writer."""
        phase = getattr(self._transactions, "_storage_phase", None)
        if (
            type(phase) is StorageObservationPhase
            and phase.scope is self._scope
            and self._scope is not None
            and phase._entry_visit is phase.observation
            and self._transactions.pristine_writer(self._scope)
        ):
            phase.require_scope(self._scope)
            return phase.observation.work_signal
        return None

    def preparation_input(self, principal, session_id, input_id):
        """Supply both current rows to the host's pending-input cancellation guard."""
        if not self._input_reads.session_reads_current(self):
            return NotImplemented
        with self.reader(principal) as inputs:
            try:
                current = inputs.get(input_id)
            except Exception:
                # A missing conversation takes precedence over a broken or foreign
                # input, just as it does when the two readers are called separately.
                if self._ownership.get_owned(session_id, principal) is None:
                    return None, None
                raise
            ownership = self._ownership.get_owned(session_id, principal)
        return ownership, current

    def submission_session(self, session_id):
        from branespace.data_layer.common.agent_custody.inputs.snapshot import (
            read_submission_session,
        )

        return read_submission_session(self, session_id)

    @native_operation
    def snapshot_for_enqueue(self, session_id, input_id):
        from branespace.data_layer.common.agent_custody.inputs.snapshot import read_snapshot_facts

        validate_uuid("input_id", input_id)
        adapter = self._input_reads
        if (
            adapter.eligible(self)
            and getattr(self.snapshot_facts, "__func__", None) is adapter.snapshot_reader
        ):
            facts = read_snapshot_facts(self, session_id, requested_input_id=input_id)
        else:
            facts = self.snapshot_facts(session_id)
        return facts, self.get(input_id)

    @native_operation
    def snapshot_for_claim(self, session_id):
        from branespace.data_layer.common.agent_custody.inputs.snapshot import read_snapshot_facts

        adapter = self._input_reads
        if (
            adapter.eligible(self)
            and adapter.original_claim_readers(self)
            and getattr(self.snapshot_facts, "__func__", None) is adapter.snapshot_reader
        ):
            return read_snapshot_facts(self, session_id, include_claim_command=True)
        return self.snapshot_facts(session_id)

    @native_operation
    def settle_linked_input(self, session_id, input_id, revision, turn_id):
        """Settle one acknowledged handoff against the exact current input and private turn."""
        from branespace.data_layer.common.agent_custody.inputs.snapshot import (
            read_latest_turn_facts,
        )

        adapter = self._input_reads
        if not adapter.eligible(self) or not adapter.session_reads_current(self):
            return NotImplemented
        self._require_writer()
        floor = self._require().transition_sequence or 0
        phase = self._transactions._storage_phase
        cut = phase.read_checkpoint(self._scope) if type(phase) is StorageObservationPhase else None
        session, turns, presence = read_latest_turn_facts(
            self,
            session_id,
            history_floor=floor,
            inventory=True,
        )
        if presence is not None and presence[2] == 0:
            phase.require_read_unchanged(self._scope, cut)
            self._operation_admission[2][session_id, self._principal_scope] = False
        turn = turns.get(turn_id) or self.get_turn(turn_id)
        if (
            turn is None
            or turn.conversation_id != session_id
            or turn.state != "completed"
            or turn.accepted_event_sequence <= floor
        ):
            return NotImplemented
        # Include other pending inputs in the ordinary reconciliation. An
        # independently submitted turn does not supersede this exact receipt.
        known_turns = {**turns, turn_id: turn}
        from .personal_reads import read_personal_list

        inputs = read_personal_list(
            self, session_id, active=True, adapter=adapter, known_turns=known_turns
        )
        record = next((item for item in inputs if item.input_id == input_id), None)
        if record is None:
            # A different worker may have acknowledged this exact completion
            # before the local terminal signal arrived. A matching committed
            # revision retires that signal without writing a second event.
            prior, current = adapter.read(self, (input_id,), known_turns={turn_id: turn})[0]
            if (
                current
                and prior is not None
                and prior.session_id == session_id
                and prior.mode == "queue"
                and prior.state == "completed"
                and prior.revision == revision + 1
                and prior.turn_id == turn_id
            ):
                drained = (
                    not inputs
                    and presence == (0, 0, 0)
                    and session.active_turn_id is None
                    and session.latest_turn_id == turn_id
                    and session.latest_turn_state == "completed"
                )
                return prior, drained
            return NotImplemented
        if (
            record.session_id != session_id
            or record.revision != revision
            or record.turn_id != turn_id
            or record.state != "running"
            or record.mode != "queue"
        ):
            return NotImplemented
        result = self.advance(record, state="completed", reason=None)
        if result != record.advance(state="completed", reason=None):
            raise PendingInputConflict("Completed input differs from its linked turn.")
        drained = (
            len(inputs) == 1
            and presence == (0, 0, 0)
            and session.active_turn_id is None
            and session.latest_turn_id == turn_id
            and session.latest_turn_state == "completed"
        )
        return result, drained

    @native_operation
    def link_accepted_turn(self, record, accepted):
        """Use the accepting writer's checked private turn for the input handoff."""
        from branespace.data_layer.common.agent_custody.turns.personal_reads import (
            PersonalTurnReadAdapter,
        )
        from branespace.kernel.domain.agents.sessions.session_turns import (
            AgentSessionTurnRecord,
            AgentSessionTurnState,
        )

        personal = self._personal_turns
        adapter = getattr(personal, "_read_adapter", None)
        if (
            type(record) is not PendingInput
            or record.mode != "queue"
            or record.state != "dispatching"
            or record.turn_id is not None
            or type(accepted) is not AgentSessionTurnRecord
            or accepted.state is not AgentSessionTurnState.QUEUED
            or accepted.attachments
            or accepted.command_origin != "local.http"
            or accepted.conversation_id != record.session_id
            or type(adapter) is not PersonalTurnReadAdapter
            or not self._input_reads.eligible(self)
            or not adapter._current_readers(personal, self._require())
            or not adapter._share_records(personal)
            or "require_personal_turn" in vars(personal)
            or not getattr(personal.require_personal_turn, "__module__", "").startswith(
                "branespace.data_layer." + adapter.dialect + "."
            )
        ):
            return self.advance(record, state="running", turn_id=accepted.turn_id)
        self._require_writer()
        # The record itself conveys no authority. The selected reader validates
        # its history, principal, complete ownership graph and current revision.
        current = personal.require_personal_turn(accepted.turn_id, **self._turn_args())
        if current != accepted:
            raise PendingInputConflict("Accepted turn changed before the input handoff.")
        self._operation_admission[1].add(current.conversation_id)
        return self.advance(record, state="running", turn_id=current.turn_id)

    def _append_input_graph(self, record, previous, *, grouped, content=None):
        from branespace.data_layer.common.agent_custody.graph_sets.command import (
            GraphBody,
            write_graph,
        )
        from branespace.data_layer.common.agent_custody.graph_sets.write import (
            RelationProjectionWriter,
        )
        from branespace.kernel.domain.agents.sessions.pending_inputs import (
            PERSONAL_INPUT_CONTENT_SCHEMA_ID,
        )
        from branespace.kernel.domain.substrate.branes import RelationDraft

        fields = dict(
            event_type=INPUT_EVENT,
            source=INPUT_SOURCE,
            actor_id="local.node.operator",
            payload=record.payload(),
        )
        if grouped:
            session = self._transactions._storage_phase.session
            if (
                session.branes is self._branes
                and session.events is self._events
                and session.brane_commands.supports_linked_brane_creation(self._scope)
            ):
                # All three projections cite the same canonical input event.
                # The fixed content writer reads the brane and content tables only.
                targets = [
                    ("conversation", record.session_id),
                    (f"content:{record.revision}", record.command_object_id),
                ]
                if record.turn_id is not None:
                    targets.append(("turn", record.turn_id))
                links = []
                for role, target in targets:
                    edge = self._relation_fields(record.input_id, role, target, None)
                    links.append(
                        (
                            edge["relation_id"],
                            RelationDraft(edge["relation_type"], edge["participants"]),
                            0,
                        )
                    )
                writer = RelationProjectionWriter(
                    self._connection, self._transactions, self._input_reads.dialect
                )
                body = None
                if (
                    record.mode == "queue"
                    and type(content) is bytes
                    and len(content) <= 65536
                    and self._commands._content is self._content
                    and session.brane_commands.supports_linked_content(self._scope, self._content)
                ):
                    body = GraphBody.prepare(
                        record.input_id, PERSONAL_INPUT_CONTENT_SCHEMA_ID, content
                    )
                    if body.stored.object_id.value != record.command_object_id:
                        raise PendingInputConflict(
                            "Pending input content differs from its canonical intent."
                        )
                publication = (
                    record
                    if previous is None
                    and body is not None
                    and record.mode == "queue"
                    and record.revision == 1
                    and record.state == "pending"
                    else None
                )
                capture = None
                if publication is not None:
                    from branespace.data_layer.common.transactions.observations import (
                        fixed_writer_reads_excluded,
                    )

                    if fixed_writer_reads_excluded(session):
                        from branespace.data_layer.common.agent_custody.inputs.intake_candidates import (
                            IntakeCommand,
                        )

                        capture = IntakeCommand(record.input_id, record.command_object_id)
                result = write_graph(
                    writer,
                    self._events,
                    (fields,),
                    allowed={(INPUT_EVENT, INPUT_SOURCE)},
                    nodes=((record.input_id, INPUT_BRANE, 0),),
                    links=tuple(links),
                    body=body,
                    pending_input=publication,
                    command_capture=capture,
                )
                if result is not NotImplemented:
                    stored = body.stored if body is not None else None
                    return result[0][0], True, stored, publication is not None, capture
        event = self._events.append(**fields)
        if previous is None:
            self._branes.create_brane(
                brane_id=record.input_id, brane_type=INPUT_BRANE, source_event_id=event.id
            )
            if not grouped:
                self._create_relation(record.input_id, "conversation", record.session_id, event.id)
        return event, False, None, False, None

    def _write_input_links(self, record, previous, event_id, *, grouped):
        from branespace.kernel.domain.substrate.branes import RelationDraft
        from branespace.kernel.ports.substrate.relations import RelationProjection

        links = [("conversation", record.session_id)] if grouped else []
        if previous is None or record.command_object_id != previous.command_object_id:
            links.append(("content:" + str(record.revision), record.command_object_id))
        if record.turn_id is not None and (previous is None or record.turn_id != previous.turn_id):
            links.append(("turn", record.turn_id))
        projections = []
        for role, target in links:
            if not grouped:
                self._create_relation(record.input_id, role, target, event_id)
                continue
            fields = self._relation_fields(record.input_id, role, target, event_id)
            projections.append(
                RelationProjection(
                    fields["relation_id"],
                    event_id,
                    RelationDraft(fields["relation_type"], fields["participants"]),
                )
            )
        if grouped:
            self._relations.create_relations(tuple(projections))

    @native_operation
    def checked_command(self, record):
        if not self._input_reads.eligible(self) and self.get(record.input_id) != record:
            raise PendingInputConflict("Pending input changed before content access.")
        return (
            self.steering_command(record).payload()
            if record.mode == "steer"
            else self.command(record)
        )

    @native_operation
    def claim_command(self, record):
        from branespace.data_layer.common.agent_custody.inputs.intake_candidates import (
            IntakeCommand,
        )
        from branespace.kernel.domain.substrate.objects import ObjectId

        adapter = self._input_reads
        if not adapter.eligible(self):
            current = self.require_claim(record)
            return current, self.command(current)
        objects = self._commands
        if type(record) is PendingInput and adapter.original_claim_readers(self):
            # The claim needs the private session and its latest turn after the
            # reservation write. Let that same read supply the first ownership check.
            if not self._readonly:
                from branespace.data_layer.common.agent_custody.inputs.snapshot import (
                    read_submission_session,
                )

                read_submission_session(self, record.session_id)
            capture = IntakeCommand(record.input_id, record.command_object_id)
            current = self.require_claim(record, _command=capture)
            if capture.rows is not None:
                selected = objects._read_command_batch(
                    ((current.input_id, ObjectId(current.command_object_id)),),
                    intake_command=capture,
                )
                if selected is not NotImplemented:
                    return current, selected[0]
        else:
            current = self.require_claim(record)
        return current, objects.read(
            brane_id=current.input_id, object_id=ObjectId(current.command_object_id)
        )

    @native_operation
    def checked_commands(self, records):
        from branespace.data_layer.common.agent_custody.inputs.ordinary_command import (
            read_steering_set,
        )
        from branespace.kernel.domain.substrate.objects import ObjectId

        if not records:
            return ()
        reader = self._input_reads
        if not (reader.eligible(self) and self._capture_domains(self)):
            return tuple(self.checked_command(record) for record in records)
        ids = tuple(record.input_id for record in records)
        values = reader.read(self, ids)
        if values is NotImplemented or len(ids) != len(set(ids)):
            return tuple(self.checked_command(record) for record in records)
        if tuple(value[0] for value in values) != tuple(records):
            raise PendingInputConflict("Pending input changed before content access.")
        groups = {
            mode: tuple(
                (record.input_id, ObjectId(record.command_object_id))
                for record in records
                if record.mode == mode
            )
            for mode in ("queue", "steer")
        }
        commands = self._commands._read_command_batch(groups["queue"]) if groups["queue"] else ()
        if commands is NotImplemented:
            return tuple(self.checked_command(record) for record in records)
        steering = (
            read_steering_set(self, groups["steer"], dialect=reader.dialect)
            if groups["steer"]
            else ()
        )
        found = {
            brane: value
            for group, batch in ((groups["queue"], commands), (groups["steer"], steering))
            for (brane, _), value in zip(group, batch, strict=True)
        }
        return tuple(found[identity] for identity in ids)

    @native_operation
    def turns_for_receipts(self, session_id, identities):
        if not self._input_reads.eligible(self):
            return tuple(self.get_turn(identity) for identity in identities)
        return self._personal_turns.get_many(
            identities, conversation_id=session_id, **self._turn_args()
        )

    @native_operation
    def routes_by_requests(self, digests):
        if not self._input_reads.eligible(self):
            return tuple(self.route_by_request(digest) for digest in digests)
        try:
            return self._input_reads.routing.by_requests(self, digests, queue=True)
        except RoutingAttemptConflict as error:
            raise PendingInputConflict("Personal route receipt differs.") from error

    def _turn_args(self):
        return dict(
            principal_scope=self._principal_scope, allowed_profiles=_PROFILES, scope=self._scope
        )

    @native_operation
    def get_turn(self, turn_id):
        self._require()
        return self._personal_turns.get(turn_id, **self._turn_args())

    @native_operation
    def latest_turn(self, session_id):
        return self._latest_turn_facts(session_id)[0]

    @native_operation
    def active_route(self, session_id):
        values = self._route_candidates(session_id, active=True)
        if len(values) > 1 or any(
            (
                record.state not in {"reserved", "classifying", "selected", "dispatching"}
                for record, _ in values
            )
        ):
            raise PendingInputConflict("Personal conversation has conflicting routes.")
        return values[0][0] if values else None

    @native_operation
    def routing_since_control(self, session_id):
        _, reviewed = self._control(session_id)
        newest = max(
            self._route_candidates(session_id, active=False),
            key=lambda value: value[1],
            default=None,
        )
        return None if newest is None or newest[1] <= reviewed else newest[0]

    @native_operation
    def advance(self, record, *, content=None, **changes):
        return self.put(record.advance(**changes), previous=record, content=content)


def require_participants(store):
    for participant in (
        store._personal_turns,
        store._conversations,
        store._identities,
        store._ownership,
        store._history,
        store._events,
        store._branes,
        store._relations,
        store._intake,
        store._deletions,
        store._managed,
        store._content,
        store._steering,
        store._commands,
    ):
        if (
            participant._connection is not store._connection
            or getattr(participant, "_transactions", store._transactions) is not store._transactions
        ):
            raise TransactionScopeError("Personal queue participant belongs to another session.")


def _require_writer(self):
    if self._readonly:
        raise TransactionScopeError("Personal queue reader grants no write authority.")
    self._transactions.require_active_for_connection(self._scope, connection=self._connection)


def _owner(self, session_id):
    self._require()
    validate_uuid("session_id", session_id)
    if self._operation_admission is not None and session_id in self._operation_admission[1]:
        return
    self._ownership.require_private_scope(self._principal_scope)
    if self._ownership.get_owned(session_id, self._principal_scope) is None:
        raise PendingInputConflict("Personal conversation is unavailable.")
    if self._operation_admission is not None:
        self._operation_admission[1].add(session_id)


def recovery_input(store, session_id, input_id):
    owner = store._recovery_owner(session_id)
    if store._deleted(session_id, owner):
        return None
    store._ownership.require_private_scope(owner)
    if store._ownership.get_owned(session_id, owner) is None:
        raise PendingInputConflict("Recovery ownership projection is unavailable.")
    if owner != store._principal_scope:
        return None
    if store._readonly:
        store._no_capture(input_id)
    elif store._managed.get_capture(session_id, input_id, scope=store._scope) is not None:
        return None
    record = store.get(input_id)
    if record is None or record.state not in ACTIVE_INPUT_STATES:
        raise PendingInputConflict("Personal recovery inventory is incomplete.")
    return record


def _require_relation(self, *args, **kwargs):
    expected = self._relation_fields(*args, **kwargs)
    relation = self._relations.get_relation(expected.pop("relation_id"))
    if relation is None or any(
        (getattr(relation, key) != value for key, value in expected.items())
    ):
        raise PendingInputConflict("Personal input relation is unavailable.")


def _create_relation(self, *args, **kwargs):
    self._relations.create_relation(**self._relation_fields(*args, **kwargs))


@native_operation
def rebuild_commands(self, input_id):
    record = self.get(input_id)
    if record is None or record.mode != "queue":
        raise PendingInputConflict("Captured execution input is unavailable.")
    with self._atomic():
        self._commands.rebuild(brane_id=input_id, scope=self._scope)


@native_operation
def command(self, record):
    from branespace.kernel.domain.substrate.objects import ObjectId

    if record.mode != "queue" or self.get(record.input_id) != record:
        raise PendingInputConflict("Captured execution input is unavailable.")
    return self._commands.read(
        brane_id=record.input_id, object_id=ObjectId(record.command_object_id)
    )


@native_operation
def steering_command(self, record):
    from branespace.kernel.domain.substrate.objects import ObjectId

    if record.mode != "steer" or self.get(record.input_id) != record:
        raise PendingInputConflict("Captured steering input is unavailable.")
    return self._steering.read(
        brane_id=record.input_id, object_id=ObjectId(record.command_object_id)
    )


@native_operation
def steering_count(self, turn_id):
    turn = self.get_turn(turn_id)
    if turn is None:
        raise PendingInputConflict("Steering turn is unavailable.")
    return sum(
        record.mode == "steer" and record.target_turn_id == turn_id
        for record in self.list(turn.conversation_id, active=False)
    )


@native_operation
def require_claim(self, record, *, _command=None):
    self._owner(record.session_id)
    current = self.get(record.input_id)
    if current != record or record.state != "dispatching" or record.mode != "queue":
        raise PendingInputConflict("Personal queue claim changed.")
    if self.latest_turn(record.session_id).active_turn_id is not None:
        raise PendingInputConflict("Personal conversation has an active turn.")
    events, rows = self._intake._facts(
        record.session_id,
        claims={"pending": record.input_id},
        **({} if _command is None else {"command": _command}),
    )
    require_personal_pending_intake_available(
        record=record,
        events=events,
        routing_rows=rows[0],
        pending_rows=rows[1],
        occurrence_rows=rows[2],
    )
    return current


@native_operation
def record_model_context(self, *, turn_id, run_id, invocation_id, input_ids):
    self._require_writer()
    self._require()
    turn = self.get_turn(turn_id)
    validate_uuid("invocation_id", invocation_id)
    self._require_context_turn(turn, run_id, input_ids)
    for input_id in input_ids:
        record = self.get(input_id)
        self._require_context_input(record, turn_id)
    self._events.append_in_current_transaction(
        scope=self._scope,
        event_type="kernel.conversation_inputs.model_context.selected",
        source=INPUT_SOURCE,
        actor_id="local.node.operator",
        payload=dict(
            turn_id=turn_id,
            run_id=run_id,
            invocation_id=invocation_id,
            input_ids=list(input_ids),
        ),
    )


def require_current(store):
    store._transactions.require_readable(store._connection)
    if store._readonly:
        if not store._reader_active or store._reader_thread != get_ident():
            raise TransactionScopeError("Personal queue reader requires its active snapshot.")
    else:
        store._transactions.require_active_for_connection(
            store._scope, connection=store._connection
        )
        store._transactions.require_writable(store._connection)
    require_participants(store)
    if store._operation_admission is not None:
        return store._operation_admission[0]
    require_local_scope(store._identities.read(), store._principal_scope)
    current = store._history.require_current(store._expected_history, scope=store._scope)
    if current.history_id != current.identity.history_id:
        raise PendingInputConflict("Personal queue requires initial Core history.")
    return current


def deleted(store, session_id, principal_scope, pending_input):
    store._require()
    principal_scope = store._principal_scope if principal_scope is None else principal_scope
    key = (session_id, principal_scope)
    cache = {} if store._operation_admission is None else store._operation_admission[2]
    if key in cache:
        return cache[key]
    deletion = store._deletions.get_owned(session_id, principal_scope)
    if deletion is None:
        cache[key] = False
        return False
    event = store._events.get_event(deletion.deletion_event_id)
    _, latest = store._history_pair(INPUT_EVENT, "session_id", session_id)
    row = pending_input()
    if (
        row is not None
        or store._branes.get_brane(session_id) is not None
        or (latest is not None and latest.sequence >= event.sequence)
    ):
        raise PendingInputConflict("Deleted personal queue graph cannot reappear.")
    cache[key] = True
    return True


def scalar_input(store, input_id, checked, relation_source):
    if checked is None:
        return None
    record, first, latest = checked
    store._history.require_fact_history(
        store._require().history_id,
        first.sequence,
        last_sequence=latest.sequence,
        scope=store._scope,
    )
    store._require_relation(input_id, "conversation", record.session_id, first.id)
    for key, value, role in (
        ("command_object_id", record.command_object_id, "content"),
        ("turn_id", record.turn_id, "turn"),
    ):
        if value is None:
            continue
        source = relation_source(key, value)
        relation_role = store._input_relation_role(source, latest, record, role)
        store._require_relation(input_id, relation_role, value, source.id)
        if role == "turn":
            turn = store.get_turn(value)
            if turn is None or turn.conversation_id != record.session_id:
                raise PendingInputConflict("Personal input turn belongs to another conversation.")
    return record


def has_work(candidates):
    with closing(candidates):
        for _ in candidates:
            return True
    return False


def recovery_sessions(store, candidates, adapter):
    selected_set = adapter.recovery_sessions(store, candidates)
    if selected_set is not NotImplemented:
        return selected_set
    selected = set()
    for input_id in candidates:
        validate_uuid("input_id", input_id)
        first, _ = store._history_pair(INPUT_EVENT, "input_id", input_id)
        if first is None:
            raise PendingInputConflict("Personal recovery input provenance is unavailable.")
        session_id = first.payload.get("session_id")
        record = recovery_input(store, session_id, input_id)
        if record is not None:
            selected.add(session_id)
    return tuple(sorted(selected))


def run_turn(store, run_id, rows):
    if len(rows) > 1:
        raise PendingInputConflict("Run has conflicting personal turns.")
    turn = None if not rows else store.get_turn(rows[0]["turn_id"])
    if rows and (turn is None or turn.run_id != run_id):
        raise PendingInputConflict("Run turn projection is unavailable.")
    return turn

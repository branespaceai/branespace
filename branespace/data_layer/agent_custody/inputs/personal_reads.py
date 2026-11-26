"""Set acquisition of personal input projections, lifecycle and graph facts.

Canonical edits remain streamed without a revision limit. Each operation retains
only its endpoints and the earliest provenance for its current content/turn.
"""

from contextlib import closing, contextmanager, nullcontext
from functools import wraps
from importlib import import_module
from itertools import chain, groupby
from types import FunctionType, MethodType

from branespace.data_layer.agent_custody.graph_sets.rowsets import event_decoder, selector_table
from branespace.data_layer.agent_custody.inputs.personal_facts import decode_input, input_relations
from branespace.data_layer.agent_custody.inputs.routing_reads import RoutingReadAdapter
from branespace.data_layer.agent_custody.turns.graph import _Native
from branespace.data_layer.transactions.observations import fixed_writer_reads_excluded
from branespace.data_layer.transactions.phase import StorageObservationPhase, read_observed_record
from branespace.kernel.domain.agents.routing.attempts import RoutingAttemptConflict
from branespace.kernel.domain.agents.sessions.managed_pending_inputs import CAPTURE_EVENT
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    ACTIVE_INPUT_STATES,
    INPUT_BRANE,
    INPUT_EVENT,
    INPUT_SOURCE,
    MAX_PENDING_INPUTS,
    PendingInput,
    PendingInputConflict,
)
from branespace.kernel.domain.agents.sessions.session_turns import validate_uuid
from branespace.kernel.domain.substrate.branes import Brane

_FIELDS = tuple(PendingInput.__dataclass_fields__)
_EVENT = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")
_BRANE = ("id", "brane_type", "source_event_id", "created_at")


def input_link_rows(native, *, active_only):
    from branespace.data_layer.agent_custody.graph_sets.rowsets import packed_rows
    from branespace.data_layer.agent_custody.inputs.personal_facts import _HEADER, _MEMBER

    columns = (*_HEADER, *_MEMBER)
    members = native.table("relation_participants")
    # An input has two or three current links. Reused content after edits or
    # additional graph edges can produce more candidates; the seventh row
    # selects the ordinary exact-ID lookup instead of trusting a truncated set.
    active = (
        f" JOIN {native.table('conversation_pending_inputs')} ip ON ip.input_id=s.input_id "
        "AND ip.state NOT IN ('completed','removed') "
        if active_only
        else " "
    )
    cte = (
        "input_links AS (SELECT s.selector_index,"
        + ",".join("r." + k for k in _HEADER)
        + ","
        + ",".join("m." + k for k in _MEMBER)
        + ",ROW_NUMBER() OVER (PARTITION BY s.selector_index ORDER BY r.id,m.position) AS link_rank "
        + f"FROM rel_set_inputs s{active}JOIN {members} a ON a.target_type='brane' AND a.target_id=s.input_id "
        + f"AND a.role='input' JOIN {native.table('relations')} r ON r.id=a.relation_id "
        + "AND r.relation_type IN ('core.conversation.pending_input.conversation',"
        "'core.conversation.pending_input.content','core.conversation.pending_input.turn') "
        + f"JOIN {members} m ON m.relation_id=r.id)"
    )
    packed = packed_rows(
        tuple((k, "l." + k) for k in columns),
        "input_links l",
        "l.selector_index=s.selector_index AND l.link_rank<=7",
        dialect=native.dialect,
    )
    return cte, "CASE WHEN e.id=b.source_event_id THEN " + packed + " END AS graph_rows"


def deletion_presence(native, session, principal, *, namespace):
    principal_key = f"{namespace}_deletion_principal"
    space_key = f"{namespace}_deletion_space"
    sql = (
        f"CASE WHEN EXISTS (SELECT 1 FROM {native.table('private_conversation_deletions')} d "
        f"WHERE d.conversation_id={session} AND d.principal_id={native.bind(principal_key)} "
        f"AND d.private_space_id={native.bind(space_key)}) THEN 1 ELSE 0 END"
    )
    return sql, {principal_key: principal.principal_id, space_key: principal.private_space_id}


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


@contextmanager
def _rows(connection, query, parameters, dialect, *, inventory=False):
    if dialect == "postgresql" and inventory:
        from uuid import uuid4

        with connection.cursor(name="personal_input_facts_" + uuid4().hex) as cursor:
            cursor.execute(query, parameters)
            yield iter(cursor)
    elif dialect in ("sqlite", "postgresql"):
        with closing(connection.execute(query, parameters)) as cursor:
            yield iter(cursor)
    else:
        native = import_module(f"branespace.data_layer.{dialect}.database.statements")
        options = (
            {}
            if dialect != "oracle"
            else {
                "clob_parameters": tuple(
                    key
                    for key, value in parameters.items()
                    if type(value) is str and len(value.encode("utf-8")) > 4000
                )
            }
        )
        with closing(native.iter_rows(connection, query, parameters, **options)) as rows:
            yield iter(rows)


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
        from branespace.data_layer.agent_custody.inputs.snapshot import read_submission_session

        return read_submission_session(self, session_id)

    @native_operation
    def snapshot_for_enqueue(self, session_id, input_id):
        from branespace.data_layer.agent_custody.inputs.snapshot import read_snapshot_facts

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
        from branespace.data_layer.agent_custody.inputs.snapshot import read_snapshot_facts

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
        from branespace.data_layer.agent_custody.inputs.snapshot import read_latest_turn_facts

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
        from branespace.data_layer.agent_custody.turns.personal_reads import PersonalTurnReadAdapter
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
        from branespace.data_layer.agent_custody.graph_sets.command import GraphBody, write_graph
        from branespace.data_layer.agent_custody.graph_sets.write import RelationProjectionWriter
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
                    from branespace.data_layer.transactions.observations import (
                        fixed_writer_reads_excluded,
                    )

                    if fixed_writer_reads_excluded(session):
                        from .intake_candidates import IntakeCommand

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
        from branespace.data_layer.agent_custody.inputs.intake_candidates import IntakeCommand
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
                from branespace.data_layer.agent_custody.inputs.snapshot import (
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
        from branespace.data_layer.agent_custody.inputs.ordinary_command import read_steering_set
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


def input_query(
    native,
    principal,
    identities,
    inventory,
    *,
    joined_links,
    owner_plan=None,
    include_claim_command=False,
):
    """Complete selector, canonical revisions and graph for streaming and admission readers."""
    dialect = native.dialect
    if inventory is None:
        cte, parameters = selector_table(
            "inputs",
            [(i, value) for i, value in enumerate(identities)],
            ("selector_index", "input_id"),
            dialect=dialect,
        )
    else:
        session_key = native.bind("queue_session")
        # Canonical and projected memberships both participate. Reacquire
        # the complete lifecycle by identity even if a later event moved it.
        cte = (
            f"input_members AS (SELECT {native.identity('input_id')} AS input_id "
            f"FROM {native.table('events')} e WHERE e.event_type={native.bind('input_kind')} AND ("
            + native.match("session_id", value=session_key)
            + ") UNION SELECT input_id FROM "
            + native.table("conversation_pending_inputs")
            + " WHERE session_id="
            + session_key
            + "), rel_set_inputs AS (SELECT ROW_NUMBER() OVER (ORDER BY CASE WHEN input_id IS NULL "
            "THEN 0 ELSE 1 END,input_id)-1 AS selector_index,input_id FROM input_members)"
        )
        parameters = {"queue_session": inventory}
    parameters.update(input_kind=INPUT_EVENT, capture_kind=CAPTURE_EVENT)
    match = native.match("input_id", value="+s.input_id" if dialect == "sqlite" else "s.input_id")

    def projection(field):
        return 'p."' + field.upper() + '"' if dialect == "oracle" else "p." + field

    deletion, scope = deletion_presence(
        native, projection("session_id"), principal, namespace="input"
    )
    parameters.update(scope)
    fields = (
        [
            "s.selector_index",
            "s.input_id AS selector_identity",
            *(projection(field) + " AS input_" + field for field in _FIELDS),
            "p.latest_event_id AS input_latest_event_id",
            deletion + " AS has_deletion",
        ]
        + ["b." + field + " AS brane_" + field for field in _BRANE]
        + ["e." + field + " AS fact_" + field for field in _EVENT]
    )
    if joined_links:
        link_cte, link_column = input_link_rows(native, active_only=inventory is not None)
        cte += "," + link_cte
        fields.append(link_column)
    if owner_plan is not None:
        definitions, column, owner_values = owner_plan
        cte += definitions
        fields.append(column)
        parameters.update(owner_values)
    command_join = ""
    command_names = ()
    if include_claim_command:
        from .command_rowsets import (
            claim_command_parts,
            command_parameters,
        )

        definitions, command_names = claim_command_parts(dialect)
        cte += "," + ",".join(definitions)
        fields.extend(("cc.claim_id", *("cc." + name for name in command_names)))
        parameters.update(
            {
                key: value
                for key, value in command_parameters(None, None).items()
                if key not in ("command_identity", "command_brane")
            }
        )
        command_join = (
            " LEFT JOIN claim_command cc ON cc.claim_id=s.input_id AND e.id=b.source_event_id"
        )
    captured = (
        f"EXISTS (SELECT 1 FROM {native.table('managed_pending_input_origins')} m "
        "WHERE m.input_id=s.input_id) OR EXISTS (SELECT 1 FROM "
        + native.table("events")
        + " e WHERE e.event_type="
        + native.bind("capture_kind")
        + " AND ("
        + match
        + "))"
    )
    # Keep SQLite's bounded selectors outermost; an event-first plan scans
    # unrelated conversations before evaluating the ambiguity-preserving match.
    query = (
        cte
        + ", matched_input_events AS (SELECT s.selector_index,e.* FROM rel_set_inputs s "
        + ("CROSS JOIN " if dialect == "sqlite" else "JOIN ")
        + native.table("events")
        + " e ON e.event_type="
        + native.bind("input_kind")
        + " AND ("
        + match
        + "))"
    )
    selection = (
        "SELECT "
        + ",".join(fields)
        + ",CASE WHEN "
        + captured
        + " THEN 1 ELSE 0 END AS captured FROM rel_set_inputs s LEFT JOIN "
        + native.table("conversation_pending_inputs")
        + " p ON p.input_id=s.input_id LEFT JOIN "
        + native.table("branes")
        + " b ON b.id=s.input_id LEFT JOIN "
        + "matched_input_events e ON e.selector_index=s.selector_index"
        + command_join
    )
    aliases = (
        "selector_index",
        "selector_identity",
        *("input_" + f for f in _FIELDS),
        "input_latest_event_id",
        "has_deletion",
        *("brane_" + f for f in _BRANE),
        *("fact_" + f for f in _EVENT),
        *(("graph_rows",) if joined_links else ()),
        *(("input_owner_graph",) if owner_plan is not None else ()),
        *(("claim_id", *command_names) if include_claim_command else ()),
        "captured",
    )
    return query, selection, tuple(aliases), parameters, command_names


class PersonalInputReadAdapter:
    def __init__(self, cls, dialect, *, event_type, metadata_type, relations):
        self.cls, self.dialect, self.decode = cls, dialect, event_decoder(dialect)
        self.snapshot_reader = cls.snapshot_facts
        self.routing = RoutingReadAdapter(cls, dialect)
        self.relations = relations
        self.relation_reader = relations.get_relations
        self.relation_writers = tuple(
            (name, getattr(self.relations, name))
            for name in ("create_relation", "create_relations")
        )
        self.session_readers = (
            ("_events", event_type, (("get_event", event_type.get_event),)),
            (
                "_conversations",
                metadata_type,
                tuple(
                    (name, getattr(metadata_type, name))
                    for name in ("get_private_session", "latest_metadata_events")
                ),
            ),
        )
        self.methods = tuple(
            (name, value)
            for name, value in vars(cls).items()
            if type(value) in (FunctionType, staticmethod, classmethod)
        )

    def session_reads_current(self, store):
        return self.eligible(store) and all(
            type(participant := getattr(store, field)) is cls
            and participant._connection is store._connection
            and all(
                getattr(getattr(participant, name), "__func__", None) is original
                for name, original in methods
            )
            for field, cls, methods in self.session_readers
        )

    def original_claim_readers(self, store):
        """Only the adjacent native intake and exact command decoder share a result."""
        base = "branespace.data_layer." + self.dialect + ".agents."
        package = "pending_inputs" if self.dialect == "sqlite" else "inputs"
        intake = "conversation_turns" if self.dialect == "sqlite" else "conversations"
        expected, read, batch = import_module(base + package + ".commands")._CLAIM_COMMAND
        guard, facts = import_module(base + intake + ".intake")._CLAIM_INTAKE
        commands, intake = store._commands, store._intake
        return (
            type(commands) is expected
            and type(intake) is guard
            and getattr(commands.read, "__func__", None) is read
            and getattr(commands._read_command_batch, "__func__", None) is batch
            and getattr(intake._facts, "__func__", None) is facts
            and commands._connection is store._connection is intake._connection
            and commands._transactions is store._transactions is intake._transactions
        )

    def group_creation_links(self, store):
        """Defer the conversation edge only across the selected owner's fixed content publication."""
        from branespace.data_layer.transactions.canonical_commands import current_message_content

        phase = getattr(store._transactions, "_storage_phase", None)
        if type(phase) is not StorageObservationPhase or not self.eligible(store):
            return False
        session = phase.session
        if (
            session.relations is not store._relations
            or type(store._relations) is not self.relations
            or not current_message_content(session, store._content, dialect=self.dialect)
        ):
            return False
        for participant in (store._commands, store._commands._models, store._steering):
            callback = getattr(participant, "_require_readable", None)
            if callback is not None and (
                type(callback) is not MethodType
                or callback.__self__ is not session
                or callback.__func__ is not store._content._require_readable.__func__
            ):
                return False
        return all(
            getattr(getattr(store._relations, name), "__func__", None) is original
            for name, original in self.relation_writers
        )

    def eligible(self, store):
        if type(store) is not self.cls or any(
            name in vars(store) or vars(self.cls).get(name) is not value
            for name, value in self.methods
        ):
            return False
        # A supplied graph/history participant keeps the ordinary callback path.
        for name, methods in (
            ("_branes", ("get_brane",)),
            ("_relations", ("get_relation", "get_relations")),
            ("_ownership", ("get_owned", "get_owned_many", "require_private_scope")),
            ("_deletions", ("get_owned",)),
            ("_identities", ("read",)),
            (
                "_personal_turns",
                ("get", "get_many", "active_for_conversation", "_require_selected"),
            ),
            (
                "_history",
                ("require_current", "fact_history")
                if self.dialect == "sqlite"
                else ("require_current", "require_fact_history"),
            ),
        ):
            participant = getattr(store, name)
            if any(
                method in getattr(participant, "__dict__", {})
                or not getattr(getattr(participant, method), "__module__", "").startswith(
                    "branespace.data_layer." + self.dialect + "."
                )
                for method in methods
            ):
                return False
        return True

    def read(self, store, identities, *, recovery=False, known_turns=None):
        store._require()
        identities = tuple(dict.fromkeys(validate_uuid("input_id", value) for value in identities))
        if not identities:
            return ()
        key = ("canonical_input_set", identities)

        def individual(values):
            if values is NotImplemented:
                return {}
            # A recovery-only negative may mean another principal or deleted
            # owner. Publish only fully checked local records to ordinary reads.
            result = {
                ("canonical_input_set", (identity,), False): (value,)
                for identity, value in zip(identities, values, strict=True)
                if not recovery or value[0] is not None
            }
            if recovery and all(value[0] is not None for value in values):
                result[(*key, False)] = values
            if recovery:
                sessions = {}
                for record, current in values:
                    if record is not None and current:
                        sessions.setdefault(record.session_id, []).append((record, current))
                for items in sessions.values():
                    items.sort(key=lambda item: item[0].input_id)
                    result[
                        ("canonical_input_set", tuple(item[0].input_id for item in items), False)
                    ] = tuple(items)
            result.pop((*key, recovery), None)
            return result

        return self.observe(
            store,
            (*key, recovery),
            lambda: self._read(store, identities, recovery=recovery, known_turns=known_turns),
            related=individual,
        )

    def observe(self, store, key, read, *, related=None):
        phase = getattr(store._transactions, "_storage_phase", None)
        if (
            type(phase) is not StorageObservationPhase
            or not self.eligible(store)
            or phase.scope is not None
            and not fixed_writer_reads_excluded(phase.session)
        ):
            return read()
        return read_observed_record(
            store,
            participant="personal_inputs",
            key=(store._principal_scope, key),
            read=read,
            related=None
            if related is None
            else lambda value: {
                (store._principal_scope, child): fact for child, fact in related(value).items()
            },
        )

    def route(self, store, attempt_id):
        try:
            return self.observe(
                store,
                ("canonical_route", attempt_id),
                lambda: self.routing.get(store, attempt_id, queue=True),
            )
        except RoutingAttemptConflict as error:
            raise PendingInputConflict("Personal route contradicts canonical facts.") from error

    def _read(
        self,
        store,
        identities,
        *,
        recovery,
        known_turns=None,
        inventory=None,
        include_claim_command=False,
    ):
        from branespace.data_layer.agent_custody.turns.private_owner import (
            decode_input_owner,
            input_owner_columns,
            owned_resource_key,
        )

        native, dialect = _Native(self.dialect), self.dialect
        from .input_visit import admitted_input_rows

        current = store._require()
        principal = store._principal_scope
        phase = getattr(store._transactions, "_storage_phase", None)
        admission = store._operation_admission
        joined_links = (
            type(store._relations) is self.relations
            and getattr(store._relations.get_relations, "__func__", None) is self.relation_reader
        )
        borrowed = (
            None
            if recovery or not joined_links
            else admitted_input_rows(
                self,
                store,
                principal,
                identities,
                inventory,
                include_claim_command,
            )
        )
        owner_plan = None
        if (
            borrowed is None
            and not recovery
            and inventory is None
            and len(identities) == 1
            and (admission is None or not admission[1])
            and type(phase) is StorageObservationPhase
            and phase.session.ownership is store._ownership
            and phase.scope is store._scope
        ):
            owner_plan = input_owner_columns(store, native, current, identities[0])
        share_owner = owner_plan is not None and (
            phase.scope is None or fixed_writer_reads_excluded(phase.session)
        )
        owner_cut = phase.read_checkpoint(phase.scope) if share_owner else None
        if include_claim_command:
            from .command_rowsets import observed_command_rows

            command_cut = phase.read_checkpoint(phase.scope)
        if borrowed is None:
            ctes, selection, _, parameters, command_names = input_query(
                native,
                principal,
                identities,
                inventory,
                joined_links=joined_links,
                owner_plan=owner_plan,
                include_claim_command=include_claim_command,
            )
            query = "WITH " + ctes + " " + selection + " ORDER BY s.selector_index,e.sequence"
            stream = _rows(
                store._connection, query, parameters, dialect, inventory=inventory is not None
            )
        else:
            rows, command_names = borrowed
            stream = nullcontext(iter(rows))
        found, expected_relations, expected_turns = [], [], []
        claim_rows = None
        recovery_owners, acquired_owners = {}, {}
        relations, separate_links = {}, []
        checked_foreign = set()
        required_owners = set()
        with stream as rows:
            for ordinal, (index, group) in enumerate(
                groupby(rows, key=lambda row: row["selector_index"])
            ):
                if type(index) is not int or index != ordinal:
                    raise PendingInputConflict("Personal input set differs from its selectors.")
                first = next(group)
                if command_names and first["claim_id"] is not None:
                    claim_rows = first["claim_id"], {name: first[name] for name in command_names}
                if (
                    inventory is not None
                    and first["input_state"] in {"completed", "removed"}
                    and first["fact_source"] == INPUT_SOURCE
                    and first["fact_actor_id"] == "local.node.operator"
                ):
                    from branespace.data_layer.agent_custody.inputs.personal_facts import (
                        require_omitted_input,
                    )

                    start, end = require_omitted_input(
                        first, chain((first,), group), self.decode, inventory
                    )  # noqa: B031
                    if dialect == "sqlite" and start < (current.transition_sequence or 0):
                        store._history.fact_history(start, last_sequence=end, scope=store._scope)
                    continue
                captured = first["captured"] != 0
                if captured and recovery:
                    return NotImplemented
                if captured:
                    raise PendingInputConflict(
                        "Managed intent is outside personal queue authority."
                    )
                event = (
                    None
                    if first["fact_id"] is None
                    else self.decode({field: first["fact_" + field] for field in _EVENT})
                )
                if first["brane_id"] is not None:
                    Brane(**{field: first["brane_" + field] for field in _BRANE})
                if event is None:
                    if (
                        inventory is None
                        and not recovery
                        and first["input_input_id"] is None
                        and first["brane_id"] is None
                    ):
                        found.append((None, False))
                        continue
                    raise PendingInputConflict(
                        "Personal input projection or provenance is unavailable."
                    )
                session_id = event.payload.get("session_id")
                if recovery and session_id not in recovery_owners:
                    recovery_owners[session_id] = store._recovery_owner(session_id)
                owner = recovery_owners[session_id] if recovery else principal
                check_deletion = (
                    first["has_deletion"] != 0
                    or first["input_session_id"] != session_id
                    or owner != principal
                )
                if check_deletion and store._deleted(session_id, owner):
                    found.append((None, False))
                    continue
                if recovery and owner != principal:
                    # Even a foreign candidate must have a valid ownership graph.
                    if (session_id, owner) not in checked_foreign:
                        store._ownership.require_private_scope(owner)
                        if store._ownership.get_owned(session_id, owner) is None:
                            raise PendingInputConflict(
                                "Recovery ownership projection is unavailable."
                            )
                        checked_foreign.add((session_id, owner))
                    found.append((None, False))
                    continue
                if first["input_input_id"] is None:
                    raise PendingInputConflict("Personal input projection is unavailable.")
                session_id = validate_uuid("session_id", session_id)
                required_owners.add(session_id)
                if (
                    owner_plan is not None
                    and first["input_session_id"] == session_id
                    and first["input_owner_graph"] is not None
                ):
                    # The ordered input's creation and its projected conversation
                    # must agree before lending its canonical private graph.
                    actual_owner = decode_input_owner(store, session_id, first["input_owner_graph"])
                    if actual_owner is not None:
                        acquired_owners[session_id] = actual_owner
                record, start, end, links, turn_sequence = decode_input(
                    first, event, group, self.decode
                )  # noqa: B031
                if inventory is not None and (
                    record.input_id != first["selector_identity"]
                    or record.session_id != inventory
                    or record.state not in ACTIVE_INPUT_STATES
                ):
                    raise PendingInputConflict(
                        "Personal input inventory contradicts canonical facts."
                    )
                historical = current if dialect == "sqlite" else None
                if current.transition_sequence is not None and start < current.transition_sequence:
                    if dialect == "sqlite":
                        historical = store._history.fact_history(
                            start, last_sequence=end, scope=store._scope
                        )
                    else:
                        store._history.require_fact_history(
                            current.history_id, start, last_sequence=end, scope=store._scope
                        )
                expected_relations.extend(links)
                selected = input_relations(first["graph_rows"], links) if joined_links else None
                if selected is None:
                    separate_links.extend(item["relation_id"] for item in links)
                else:
                    relations.update(selected)
                if turn_sequence is not None:
                    expected_turns.append(
                        (record.turn_id, record.session_id, historical, turn_sequence)
                    )
                found.append(
                    (record, historical is None or historical.history_id == current.history_id)
                )
        admitted = store._operation_admission
        missing = tuple(
            sorted(required_owners.difference(admitted[1] if admitted is not None else ()))
        )
        if owner_plan is not None and len(missing) == 1 and missing[0] in acquired_owners:
            (session_id,) = missing
            store._ownership.require_private_scope(principal)
            if share_owner:
                phase.require_read_unchanged(phase.scope, owner_cut)
                read_observed_record(
                    store._ownership,
                    participant="ownership",
                    key=owned_resource_key(store._ownership, session_id, principal),
                    read=lambda: acquired_owners[session_id],
                )
            if admitted is not None:
                admitted[1].add(session_id)
            missing = ()
        if len(missing) == 1:
            store._owner(missing[0])
        elif missing:
            store._ownership.require_private_scope(principal)
            for offset in range(0, len(missing), 100):
                batch = missing[offset : offset + 100]
                if any(
                    owned is None for owned in store._ownership.get_owned_many(batch, principal)
                ):
                    raise PendingInputConflict("Personal conversation is unavailable.")
            if admitted is not None:
                admitted[1].update(missing)
        if inventory is None and len(found) != len(identities):
            raise PendingInputConflict("Personal input set is incomplete.")
        if separate_links:
            relations.update(store._relations.get_relations(tuple(separate_links)))
        for fields in expected_relations:
            relation = relations.get(fields["relation_id"])
            if relation is None or any(
                getattr(relation, "id" if key == "relation_id" else key) != value
                for key, value in fields.items()
            ):
                raise PendingInputConflict("Personal input relation is unavailable.")
        by_conversation = {}
        for value in expected_turns:
            by_conversation.setdefault(value[1], []).append(value)
        for conversation, checks in by_conversation.items():
            for offset in range(0, len(checks), 101):
                selected = checks[offset : offset + 101]
                acquired = {} if known_turns is None else dict(known_turns)
                missing = tuple(
                    dict.fromkeys(item[0] for item in selected if item[0] not in acquired)
                )
                if missing:
                    acquired.update(
                        zip(
                            missing,
                            store._personal_turns.get_many(
                                missing,
                                conversation_id=conversation,
                                **store._turn_args(),
                            ),
                            strict=True,
                        )
                    )
                for identity, _conversation, historical, sequence in selected:
                    turn = acquired[identity]
                    if (
                        turn is None
                        or turn.turn_id != identity
                        or turn.conversation_id != conversation
                        or historical is not None
                        and not (historical.transition_sequence or 0)
                        < turn.accepted_event_sequence
                        < sequence
                    ):
                        raise PendingInputConflict(
                            "Personal input turn belongs to another conversation."
                        )
        if claim_rows is not None:
            from branespace.kernel.domain.substrate.objects import ObjectId

            phase.require_read_unchanged(phase.scope, command_cut)
            identity, source = claim_rows
            for record, current in found:
                if (
                    current
                    and record is not None
                    and record.input_id == identity
                    and record.state == "pending"
                ):
                    selector = (identity, ObjectId(record.command_object_id))
                    observed_command_rows(
                        store._commands, dialect, (selector,), lambda _keys: (source,)
                    )
                    break
        return tuple(found)

    def recovery_sessions(self, store, candidates):
        """Acquire the personal recovery set once, under its existing owner.

        Capture-bearing and substituted participants keep their ordinary path.
        The personal path proves the same complete input, graph and turn facts;
        its current-history result also replaces a second endpoint lookup.
        """
        if not self.eligible(store):
            return NotImplemented
        values = self.read(store, tuple(candidates), recovery=True)
        if values is NotImplemented:
            return NotImplemented
        sessions = set()
        for record, current in values:
            if record is None:
                continue
            if record.state not in ACTIVE_INPUT_STATES:
                raise PendingInputConflict("Personal recovery inventory is incomplete.")
            if current:
                sessions.add(record.session_id)
        phase = getattr(store._transactions, "_storage_phase", None)
        if type(phase) is StorageObservationPhase and len(sessions) <= 128:
            # A choice of read plan only. The ordinary session membership
            # selector still checks held inputs and canonical-only members.
            store._recovery_list_cut = phase.read_checkpoint(phase.scope), frozenset(sessions)
        return tuple(sorted(sessions))


def read_personal_list(
    store, session_id, *, active, adapter, known_turns=None, include_claim_command=False
):
    if type(session_id) is not str or type(active) is not bool:
        return _read_personal_list(store, session_id, active=active, adapter=adapter)
    return adapter.observe(
        store,
        ("input_inventory", session_id, active),
        lambda: _read_personal_list(
            store,
            session_id,
            active=active,
            adapter=adapter,
            known_turns=known_turns,
            include_claim_command=include_claim_command,
        ),
        related=(
            lambda values: {
                ("canonical_input_set", (row.input_id,), False): ((row, True),) for row in values
            }
        )
        if active
        else None,
    )


def _read_personal_list(
    store, session_id, *, active, adapter, known_turns=None, include_claim_command=False
):
    if store._deleted(session_id):
        return ()
    store._owner(session_id)
    if type(active) is not bool:
        raise PendingInputConflict("Invalid personal input inventory.")
    native = adapter.eligible(store)
    cut = getattr(store, "_recovery_list_cut", None)
    phase = getattr(store._transactions, "_storage_phase", None)
    checked = (
        cut is not None
        and type(phase) is StorageObservationPhase
        and session_id in cut[1]
        and phase.read_checkpoint(phase.scope) == cut[0]
    )
    if active and native and not checked:
        values = adapter._read(
            store,
            (),
            recovery=False,
            known_turns=known_turns,
            inventory=session_id,
            include_claim_command=include_claim_command,
        )
    else:
        with closing(store._input_ids(session_id, active)) as candidates:
            identities = tuple(candidates)
        if native:
            values = adapter.read(store, identities, known_turns=known_turns)
        else:
            values = []
            for identity in identities:
                record = store.get(identity)
                current = record is not None and (
                    not active or adapter.dialect != "sqlite" or store._current_input(record)
                )
                values.append((record, current))
    records = []
    for record, current in values:
        if (
            record is None
            or record.session_id != session_id
            or active
            and record.state not in ACTIVE_INPUT_STATES
        ):
            raise PendingInputConflict("Personal input inventory contradicts canonical facts.")
        if active and not current:
            continue
        records.append(record)
        if active and len(records) > MAX_PENDING_INPUTS:
            raise PendingInputConflict("Personal queue exceeds its active input bound.")
    return tuple(sorted(records, key=lambda record: (record.position, record.input_id)))

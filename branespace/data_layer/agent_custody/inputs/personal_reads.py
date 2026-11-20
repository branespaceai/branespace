"""Set acquisition of personal input projections, lifecycle and graph facts.

Canonical edits remain streamed without a revision limit. Each operation retains
only its endpoints and the earliest provenance for its current content/turn.
"""

from contextlib import closing, contextmanager
from functools import wraps
from importlib import import_module
from itertools import groupby
from types import FunctionType, MethodType

from branespace.data_layer.agent_custody.graph_sets.rowsets import event_decoder, selector_table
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
    require_personal_input_facts,
)
from branespace.kernel.domain.agents.sessions.session_turns import validate_uuid
from branespace.kernel.domain.substrate.branes import Brane

_FIELDS = tuple(PendingInput.__dataclass_fields__)
_EVENT = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")
_BRANE = ("id", "brane_type", "source_event_id", "created_at")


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
def _rows(connection, query, parameters, dialect):
    if dialect in ("sqlite", "postgresql"):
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
            projections.append(RelationProjection(fields["relation_id"], event_id,
                RelationDraft(fields["relation_type"], fields["participants"])))
        if grouped:
            self._relations.create_relations(tuple(projections))

    @native_operation
    def checked_command(self, record):
        if not self._input_reads.eligible(self) and self.get(record.input_id) != record:
            raise PendingInputConflict("Pending input changed before content access.")
        return self.steering_command(record).payload() if record.mode == "steer" else self.command(record)

    @native_operation
    def claim_command(self, record):
        from branespace.kernel.domain.substrate.objects import ObjectId

        current = self.require_claim(record)
        if not self._input_reads.eligible(self):
            return current, self.command(current)
        return current, self._commands.read(brane_id=current.input_id, object_id=ObjectId(current.command_object_id))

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
        groups = {mode: tuple((record.input_id, ObjectId(record.command_object_id)) for record in records
                              if record.mode == mode) for mode in ("queue", "steer")}
        commands = self._commands._read_command_batch(groups["queue"]) if groups["queue"] else ()
        if commands is NotImplemented:
            return tuple(self.checked_command(record) for record in records)
        steering = read_steering_set(self, groups["steer"], dialect=reader.dialect) if groups["steer"] else ()
        found = {brane: value for group, batch in ((groups["queue"], commands), (groups["steer"], steering))
                 for (brane, _), value in zip(group, batch, strict=True)}
        return tuple(found[identity] for identity in ids)

    @native_operation
    def turns_for_receipts(self, session_id, identities):
        if not self._input_reads.eligible(self):
            return tuple(self.get_turn(identity) for identity in identities)
        return self._personal_turns.get_many(identities, conversation_id=session_id, **self._turn_args())

    @native_operation
    def routes_by_requests(self, digests):
        if not self._input_reads.eligible(self):
            return tuple(self.route_by_request(digest) for digest in digests)
        try:
            return self._input_reads.routing.by_requests(self, digests, queue=True)
        except RoutingAttemptConflict as error:
            raise PendingInputConflict("Personal route receipt differs.") from error


class PersonalInputReadAdapter:
    def __init__(self, cls, dialect, *, event_type, metadata_type, relations):
        self.cls, self.dialect, self.decode = cls, dialect, event_decoder(dialect)
        self.routing = RoutingReadAdapter(cls, dialect)
        self.relations = relations
        self.relation_writers = tuple((name, getattr(self.relations, name))
                                      for name in ("create_relation", "create_relations"))
        self.session_readers = (
            ("_events", event_type, (("get_event", event_type.get_event),)),
            ("_conversations", metadata_type, tuple((name, getattr(metadata_type, name))
                         for name in ("get_private_session", "latest_metadata_events"))),
        )
        self.methods = tuple(
            (name, value)
            for name, value in vars(cls).items()
            if type(value) in (FunctionType, staticmethod, classmethod)
        )

    def session_reads_current(self, store):
        return self.eligible(store) and all(
            type(participant := getattr(store, field)) is cls and participant._connection is store._connection
            and all(getattr(getattr(participant, name), "__func__", None) is original for name, original in methods)
            for field, cls, methods in self.session_readers
        )

    def group_creation_links(self, store):
        """Defer the conversation edge only across the selected owner's fixed content publication."""
        from branespace.data_layer.transactions.canonical_commands import current_message_content

        phase = getattr(store._transactions, "_storage_phase", None)
        if type(phase) is not StorageObservationPhase or not self.eligible(store):
            return False
        session = phase.session
        if (session.relations is not store._relations or type(store._relations) is not self.relations
                or not current_message_content(session, store._content, dialect=self.dialect)):
            return False
        for participant in (store._commands, store._commands._models, store._steering):
            callback = getattr(participant, "_require_readable", None)
            if callback is not None and (type(callback) is not MethodType or callback.__self__ is not session
                    or callback.__func__ is not store._content._require_readable.__func__):
                return False
        return all(getattr(getattr(store._relations, name), "__func__", None) is original
                   for name, original in self.relation_writers)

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
            ("_ownership", ("get_owned", "require_private_scope")),
            ("_deletions", ("get_owned",)),
            ("_identities", ("read",)),
            ("_personal_turns", ("get", "get_many")),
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

    def read(self, store, identities, *, recovery=False):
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
            result = {("canonical_input_set", (identity,), False): (value,)
                      for identity, value in zip(identities, values, strict=True)
                      if not recovery or value[0] is not None}
            if recovery and all(value[0] is not None for value in values):
                result[(*key, False)] = values
            result.pop((*key, recovery), None)
            return result

        return self.observe(store, (*key, recovery),
                            lambda: self._read(store, identities, recovery=recovery), related=individual)

    def observe(self, store, key, read, *, related=None):
        phase = getattr(store._transactions, "_storage_phase", None)
        if (type(phase) is not StorageObservationPhase or not self.eligible(store)
                or phase.scope is not None and not fixed_writer_reads_excluded(phase.session)):
            return read()
        return read_observed_record(store, participant="personal_inputs",
            key=(store._principal_scope, key), read=read, related=None if related is None else
            lambda value: {(store._principal_scope, child): fact for child, fact in related(value).items()})

    def route(self, store, attempt_id):
        try:
            return self.observe(store, ("canonical_route", attempt_id),
                                lambda: self.routing.get(store, attempt_id, queue=True))
        except RoutingAttemptConflict as error:
            raise PendingInputConflict("Personal route contradicts canonical facts.") from error

    def _read(self, store, identities, *, recovery):
        native, dialect = _Native(self.dialect), self.dialect
        cte, parameters = selector_table(
            "inputs",
            [(i, value) for i, value in enumerate(identities)],
            ("selector_index", "input_id"),
            dialect=dialect,
        )
        parameters.update(input_kind=INPUT_EVENT, capture_kind=CAPTURE_EVENT)
        match = native.match(
            "input_id", value="+s.input_id" if dialect == "sqlite" else "s.input_id"
        )

        def projection(field):
            return 'p."' + field.upper() + '"' if dialect == "oracle" else "p." + field

        fields = (
            [
                "s.selector_index",
                *(projection(field) + " AS input_" + field for field in _FIELDS),
                "p.latest_event_id AS input_latest_event_id",
            ]
            + ["b." + field + " AS brane_" + field for field in _BRANE]
            + ["e." + field + " AS fact_" + field for field in _EVENT]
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
            "WITH "
            + cte
            + ", matched_input_events AS (SELECT s.selector_index,e.* FROM rel_set_inputs s "
            + ("CROSS JOIN " if dialect == "sqlite" else "JOIN ")
            + native.table("events")
            + " e ON e.event_type="
            + native.bind("input_kind")
            + " AND ("
            + match
            + "))"
            + " SELECT "
            + ",".join(fields)
            + ",CASE WHEN "
            + captured
            + " THEN 1 ELSE 0 END AS captured FROM rel_set_inputs s LEFT JOIN "
            + native.table("conversation_pending_inputs")
            + " p ON p.input_id=s.input_id LEFT JOIN "
            + native.table("branes")
            + " b ON b.id=s.input_id LEFT JOIN "
            + "matched_input_events e ON e.selector_index=s.selector_index"
            + " ORDER BY s.selector_index,e.sequence"
        )
        found, expected_relations, expected_turns, owners = [], [], [], {}
        with _rows(store._connection, query, parameters, dialect) as rows:
            for index, group in groupby(rows, key=lambda row: row["selector_index"]):
                if type(index) is not int or index != len(found):
                    raise PendingInputConflict("Personal input set differs from its selectors.")
                first = next(group)
                if recovery:
                    # Managed custody has its own canonical capture validator.
                    # Keep that original path for a mixed recovery inventory.
                    if first["captured"] != 0:
                        return NotImplemented
                    if first["fact_id"] is None:
                        raise PendingInputConflict(
                            "Personal recovery input provenance is unavailable."
                        )
                    event = self.decode({field: first["fact_" + field] for field in _EVENT})
                    session_id = event.payload.get("session_id")
                    if session_id not in owners:
                        owner = store._recovery_owner(session_id)
                        if store._deleted(session_id, owner):
                            owners[session_id] = None
                        else:
                            store._ownership.require_private_scope(owner)
                            if store._ownership.get_owned(session_id, owner) is None:
                                raise PendingInputConflict(
                                    "Recovery ownership projection is unavailable."
                                )
                            owners[session_id] = owner
                    if owners[session_id] != store._principal_scope:
                        found.append((None, False))
                        continue
                # next(group) consumed only the first row. The validator streams
                # the remaining rows once; it does not iterate the group twice.
                found.append(self._decode(store, first, group, expected_relations, expected_turns))  # noqa: B031
        if len(found) != len(identities):
            raise PendingInputConflict("Personal input set is incomplete.")
        relations = store._relations.get_relations(
            tuple(item["relation_id"] for item in expected_relations)
        )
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
                turns = store._personal_turns.get_many(
                    tuple(item[0] for item in selected),
                    conversation_id=conversation,
                    **store._turn_args(),
                )
                for turn, (identity, _conversation, historical, sequence) in zip(
                    turns, selected, strict=True
                ):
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
        return tuple(sorted(sessions))

    def _decode(self, store, row, rest, expected_relations, expected_turns):
        if row["captured"] != 0:
            raise PendingInputConflict("Managed intent is outside personal queue authority.")
        first = (
            None
            if row["fact_id"] is None
            else self.decode({field: row["fact_" + field] for field in _EVENT})
        )
        brane = (
            None
            if row["brane_id"] is None
            else Brane(**{field: row["brane_" + field] for field in _BRANE})
        )
        if row["input_input_id"] is None and first is None and brane is None:
            return None, False
        if first is not None and store._deleted(first.payload.get("session_id")):
            return None, False
        if row["input_input_id"] is None or first is None:
            raise PendingInputConflict("Personal input projection is unavailable.")
        store._owner(first.payload.get("session_id"))
        record = PendingInput(**{field: row["input_" + field] for field in _FIELDS})
        provenance = {}

        def events():
            event = first
            while True:
                for key in ("command_object_id", "turn_id"):
                    if (
                        key not in provenance
                        and getattr(record, key) is not None
                        and event.payload.get(key) == getattr(record, key)
                    ):
                        provenance[key] = event
                yield event
                value = next(rest, None)
                if value is None:
                    break
                event = self.decode({field: value["fact_" + field] for field in _EVENT})

        first, latest = require_personal_input_facts(record, events())
        if (
            row["input_latest_event_id"] != latest.id
            or row["brane_id"] != record.input_id
            or row["brane_brane_type"] != INPUT_BRANE
            or row["brane_source_event_id"] != first.id
        ):
            raise PendingInputConflict("Personal input graph differs from canonical facts.")
        current = store._require()
        # Both endpoints came from this very native stream. The stage's admitted
        # history already proves there is no later transition; no second pair
        # of existence/transition queries is needed for its current interval.
        historical = current if self.dialect == "sqlite" else None
        current_interval = (
            current.transition_sequence is None or first.sequence >= current.transition_sequence
        )
        if not current_interval and self.dialect == "sqlite":
            historical = store._history.fact_history(
                first.sequence, last_sequence=latest.sequence, scope=store._scope
            )
        elif not current_interval:
            store._history.require_fact_history(
                store._require().history_id,
                first.sequence,
                last_sequence=latest.sequence,
                scope=store._scope,
            )
        expected = [
            store._relation_fields(record.input_id, "conversation", record.session_id, first.id)
        ]
        for key, role in (("command_object_id", "content"), ("turn_id", "turn")):
            value = getattr(record, key)
            if value is None:
                continue
            source = provenance.get(key)
            if (
                source is None
                or source.source != INPUT_SOURCE
                or source.actor_id != "local.node.operator"
                or source.sequence > latest.sequence
                or source.payload.get("session_id") != record.session_id
            ):
                raise PendingInputConflict("Personal input content provenance is unavailable.")
            source_record = PendingInput(**dict(source.payload))
            if role == "turn" and source_record.state not in {"running", "applied"}:
                raise PendingInputConflict("Personal input turn provenance is unavailable.")
            relation_role = "content:" + str(source_record.revision) if role == "content" else role
            expected.append(
                store._relation_fields(record.input_id, relation_role, value, source.id)
            )
            if role == "turn":
                expected_turns.append((value, record.session_id, historical, source.sequence))
        expected_relations.extend(expected)
        return record, historical is None or historical.history_id == store._require().history_id


def read_personal_list(store, session_id, *, active, adapter):
    if type(session_id) is not str or type(active) is not bool:
        return _read_personal_list(store, session_id, active=active, adapter=adapter)
    return adapter.observe(store, ("input_inventory", session_id, active),
        lambda: _read_personal_list(store, session_id, active=active, adapter=adapter))


def _read_personal_list(store, session_id, *, active, adapter):
    if store._deleted(session_id):
        return ()
    store._owner(session_id)
    if type(active) is not bool:
        raise PendingInputConflict("Invalid personal input inventory.")
    with closing(store._input_ids(session_id, active)) as candidates:
        identities = tuple(candidates)
    if adapter.eligible(store):
        values = adapter.read(store, identities)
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

"""One canonical routing-attempt acquisition, shared by the native adapters."""

import json
from types import FunctionType
from uuid import UUID, uuid5

from branespace.data_layer.common.agent_custody.currentness.parents import _read
from branespace.data_layer.common.agent_custody.graph_sets.rowsets import (
    event_decoder,
    packed_rows,
    selector_table,
    unpack,
)
from branespace.data_layer.common.agent_custody.turns.graph import _Native
from branespace.kernel.domain.agents.routing.attempts import (
    ROUTING_ACTIVE_STATES,
    ROUTING_ATTEMPT_BRANE,
    ROUTING_ATTEMPT_EVENT,
    RoutingAttemptConflict,
    require_routing_attempt_facts,
)
from branespace.kernel.domain.substrate.branes import (
    Relation,
    RelationParticipant,
    RelationTargetType,
)

_EVENT = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")
_RELATION = ("id", "relation_type", "source_event_id", "created_at", "weight", "schema_version")
_PARTICIPANT = ("role", "target_type", "target_id", "position")


def one_attempt(records):
    if len(records) > 1:
        raise RoutingAttemptConflict("routing_attempt_inventory_invalid")
    return records[0] if records else None


def scalar_attempt(store, attempt_id, row, events, brane, *, decode):
    """Check a server's scalar facts and links inside its original read snapshot."""
    if row is None and not events and brane is None:
        return None
    if row is None or not events or brane is None:
        raise RoutingAttemptConflict("routing_attempt_lineage_invalid")
    try:
        current = require_routing_attempt_facts(events)
        projected = decode(row["payload_json"])
    except (TypeError, ValueError) as error:
        raise RoutingAttemptConflict("routing_attempt_lineage_invalid") from error
    if (
        current.attempt_id != attempt_id
        or brane.brane_type != ROUTING_ATTEMPT_BRANE
        or brane.source_event_id != events[0].id
        or not RoutingReadAdapter.projection_matches(row, current, events, projected)
    ):
        raise RoutingAttemptConflict("routing_attempt_projection_invalid")
    store._require_relation(current, "conversation", current.session_id, events[0].id)
    if current.turn_id is not None:
        store._require_relation(current, "turn", current.turn_id, events[-1].id)
    return current


def relation_fields(self, record, role, target_id, event_id):
    return dict(
        relation_id=str(uuid5(UUID(record.attempt_id), role)),
        relation_type="core.conversation.routing_attempt." + role,
        source_event_id=event_id,
        participants=(
            RelationParticipant("routing_attempt", RelationTargetType.BRANE, record.attempt_id, 1),
            RelationParticipant(role, RelationTargetType.BRANE, target_id, 2),
        ),
    )


def require_routing_target(
    self,
    *,
    attempt_id,
    session_id,
    family,
    preset_id,
    preset_revision,
    submitted_content_object_id,
    idempotency_key,
    scope=None,
):
    self._writer(scope)
    active = self.active_for_conversation(session_id)
    if attempt_id is None:
        if active is not None:
            raise RoutingAttemptConflict("routing_conversation_busy")
        return None
    record = self.get(attempt_id)
    if (
        record is None
        or record != active
        or record.state != "dispatching"
        or record.cancellation_requested
        or record.session_id != session_id
        or record.selected_target.family != family
        or record.selected_target.preset_id != preset_id
        or record.selected_target.preset_revision != preset_revision
        or record.submitted_content_object_id != submitted_content_object_id
        or record.target_idempotency_key != idempotency_key
    ):
        raise RoutingAttemptConflict("routing_target_admission_invalid")
    return record


def observed_active_route(store, session_id, read):
    """Share the activity selected by the original route reader in this read segment."""
    from branespace.data_layer.common.transactions.admission_rows import read_observed_record

    return read_observed_record(
        store,
        participant="routing_attempts",
        key=("active_for_conversation", session_id),
        read=read,
    )


class RoutingReadAdapter:
    def __init__(self, cls, dialect, *, write_stores=()):
        from branespace.data_layer.common.transactions.observations import (
            graph_reader_implementations,
        )

        self.cls, self.dialect = cls, dialect
        self.write_participants = graph_reader_implementations(*write_stores)
        self.methods = tuple(
            (name, value)
            for name, value in vars(cls).items()
            if type(value) in (FunctionType, staticmethod, classmethod)
        )
        self.decode = event_decoder(dialect)

    @staticmethod
    def projection_matches(row, current, events, projected):
        return not (
            row["latest_event_id"] != events[-1].id
            or row["conversation_id"] != current.session_id
            or row["request_key_digest"] != current.request_key_digest
            or row["state"] != current.state
            or row["revision"] != current.revision
            or row["turn_id"] != current.turn_id
            or projected != current.payload()
        )

    @staticmethod
    def relation_matches(relation, fields):
        return relation is not None and not any(
            getattr(relation, key) != value for key, value in fields.items()
        )

    def eligible(self, store):
        if type(store) is not self.cls or any(
            name in vars(store) or vars(self.cls).get(name) is not value
            for name, value in self.methods
        ):
            return False
        return all(
            method not in getattr(getattr(store, name), "__dict__", {})
            and getattr(getattr(getattr(store, name), method), "__module__", "").startswith(
                "branespace.data_layer." + self.dialect + "."
            )
            for name, method in (("_branes", "get_brane"), ("_relations", "get_relation"))
        )

    def active_for_conversation(self, store, session_id):
        if self.eligible(store):
            record = observed_active_route(
                store, session_id, lambda: store._active_for_conversation(session_id)
            )
        else:
            record = store._active_for_conversation(session_id)
        if record is not None and (
            record.session_id != session_id or record.state not in ROUTING_ACTIVE_STATES
        ):
            raise RoutingAttemptConflict("routing_attempt_inventory_invalid")
        return record

    def by_requests(self, store, digests, *, queue=False):
        """Seek both projection and canonical request keys, then replay the selected attempts."""
        from branespace.kernel.domain.tools.agent.values.primitives import require_digest

        if type(digests) is not tuple or len(digests) > 64:
            raise RoutingAttemptConflict("routing_attempt_inventory_invalid")
        if not digests:
            return ()
        for digest in digests:
            require_digest(digest)
        if queue:
            return self._by_requests(store, digests, queue=True)
        from branespace.data_layer.common.transactions.admission_rows import read_observed_set

        return read_observed_set(
            store,
            participant="routing_attempts",
            keys=tuple(("request", digest) for digest in digests),
            read=lambda missing: self._by_requests(
                store, tuple(key[1] for key in missing), queue=False
            ),
        )

    def _by_requests(self, store, digests, *, queue):
        native = _Native(self.dialect)
        unique = tuple(dict.fromkeys(digests))
        cte, params = selector_table(
            "requests", tuple(enumerate(unique)), ("selector_index", "digest"), dialect=self.dialect
        )
        params["kind"] = ROUTING_ATTEMPT_EVENT
        # Drive the canonical branch from the bounded request list. SQLite
        # otherwise walks every routing event before checking that list.
        event_join = "CROSS JOIN" if self.dialect == "sqlite" else "JOIN"
        digest = "+q.digest" if self.dialect == "sqlite" else "q.digest"
        candidates = (
            f"candidates AS (SELECT q.selector_index, p.attempt_id "
            f"FROM rel_set_requests q JOIN {native.table('conversation_routing_attempts')} p "
            f"ON p.request_key_digest=q.digest UNION SELECT q.selector_index, {native.identity('attempt_id')} "
            f"AS attempt_id FROM rel_set_requests q {event_join} {native.table('events')} e "
            f"ON e.event_type={native.bind('kind')} AND ({native.match('request_key_digest', value=digest)}))"
        )
        routes = (
            "rel_set_routes AS (SELECT selector_index,attempt_id AS selected_id,"
            "COUNT(*) OVER (PARTITION BY selector_index) AS candidate_count FROM candidates)"
        )
        # The digest resolves the UUID inside this statement. Seek by the
        # indexed attempt participant, then verify the deterministic relation
        # identities in Python exactly as the by-ID reader does.
        edges = (
            f"request_edges AS (SELECT q.selector_index,r.id,ROW_NUMBER() OVER "
            f"(PARTITION BY q.selector_index ORDER BY r.id) AS edge_position FROM rel_set_routes q "
            f"JOIN {native.table('relation_participants')} rp ON rp.target_id=q.selected_id "
            f"AND rp.target_type='brane' AND rp.role='routing_attempt' AND rp.position=1 "
            f"JOIN {native.table('relations')} r ON r.id=rp.relation_id "
            "WHERE r.relation_type IN ('core.conversation.routing_attempt.conversation',"
            "'core.conversation.routing_attempt.turn'))"
        )
        ranked, select, _ = self._attempt_parts(
            "r.id IN (SELECT x.id FROM request_edges x WHERE x.selector_index=q.selector_index "
            "AND x.edge_position<=3)",
            coordinates="q.selected_id,q.candidate_count,",
        )
        query = "WITH " + ",".join((cte, candidates, routes, edges, ranked)) + " " + select
        rows = _read(store._connection, query, params, dialect=self.dialect, bound=2 * len(unique))
        result = {}
        for row in rows:
            index = int(row["selector_index"])
            if (
                not 0 <= index < len(unique)
                or row["candidate_count"] != 1
                or unique[index] in result
            ):
                raise RoutingAttemptConflict("routing_attempt_inventory_invalid")
            identity = row["selected_id"]
            if identity is None:
                raise RoutingAttemptConflict("routing_attempt_inventory_invalid")
            expected = {str(uuid5(UUID(identity), role)) for role in ("conversation", "turn")}
            if any(graph["id"] not in expected for graph in unpack(row["graph_rows"])):
                # A foreign graph may reference this brane as well. Resolve
                # the two exact UUIDs without materializing arbitrary fanout.
                value = self.get_many(store, (identity,), queue=queue)[0]
            else:
                value = self._decode(
                    store, row, identity, str(uuid5(UUID(identity), "turn")), queue=queue
                )
            record = value[0] if queue and value is not None else value
            if record is None or record.request_key_digest != unique[index]:
                raise RoutingAttemptConflict("routing_attempt_inventory_invalid")
            result[unique[index]] = record
        return tuple(result.get(digest) for digest in digests)

    def get(self, store, attempt_id, *, queue=False):
        return self.get_many(store, (attempt_id,), queue=queue)[0]

    def published(self, store, writer, attempt_id):
        """Read the stored route, its complete graph and the writer's exit evidence together."""
        from branespace.data_layer.common.transactions.admission import final_command_rows
        from branespace.data_layer.common.transactions.admission_rows import read_observed_record

        def read():
            ctes, select, names, params, selectors = self._attempt_query((attempt_id,))
            rows = final_command_rows(
                writer,
                ctes=ctes,
                query=select,
                names=("selector_index", *names),
                key="attempt_id",
                position="selector_index",
                parameters=params,
                bound=1,
            )
            if rows is NotImplemented:
                return self._get_many(store, (attempt_id,), queue=False)[0]
            if (
                len(rows) != 1
                or rows[0]["attempt_id"] != attempt_id
                or rows[0]["selector_index"] != 0
            ):
                raise RoutingAttemptConflict("routing_attempt_projection_invalid")
            return self._decode(store, rows[0], attempt_id, selectors[0][3], queue=False)

        return read_observed_record(
            store, participant="routing_attempts", key=("attempt", attempt_id), read=read
        )

    def get_many(self, store, identities, *, queue):
        if not identities:
            return ()
        if queue:
            return self._get_many(store, identities, queue=True)
        from branespace.data_layer.common.transactions.admission_rows import read_observed_set

        return read_observed_set(
            store,
            participant="routing_attempts",
            keys=tuple(("attempt", identity) for identity in identities),
            read=lambda missing: self._get_many(
                store, tuple(key[1] for key in missing), queue=False
            ),
        )

    def _get_many(self, store, identities, *, queue):
        from branespace.data_layer.common.transactions.admission_rows import (
            initial_writer_admission,
        )
        from branespace.data_layer.common.transactions.phase import StorageObservationPhase

        phase = getattr(store._transactions, "_storage_phase", None)
        if (
            not queue
            and len(identities) == 1
            and type(phase) is StorageObservationPhase
            and phase.session.routing_attempts is store
            and phase._entry_visit is phase.observation
            and phase.observation.route_rows is not None
            and phase.observation.route_rows[0] == identities[0]
            and (phase.scope is None or initial_writer_admission(phase) is phase.observation)
        ):
            phase.require_scope(phase.scope)
            identity, row = phase.observation.route_rows
            turn_relation = str(uuid5(UUID(identity), "turn"))
            return (
                self._decode(
                    store,
                    row,
                    identity,
                    turn_relation,
                    queue=False,
                    admitted_history=phase.observation.history,
                ),
            )
        ctes, select, _, params, selectors = self._attempt_query(identities)
        query = "WITH " + ",".join(ctes) + " " + select + " ORDER BY q.selector_index"
        rows = _read(store._connection, query, params, dialect=self.dialect, bound=len(identities))
        if tuple(int(row["selector_index"]) for row in rows) != tuple(range(len(identities))):
            raise RoutingAttemptConflict("routing_attempt_lineage_invalid")
        return tuple(
            self._decode(store, row, identity, turn_relation, queue=queue)
            for row, (_, identity, _, turn_relation) in zip(rows, selectors, strict=True)
        )

    def _attempt_query(self, identities):
        selectors = tuple(
            (
                i,
                identity,
                str(uuid5(UUID(identity), "conversation")),
                str(uuid5(UUID(identity), "turn")),
            )
            for i, identity in enumerate(identities)
        )
        cte, params = selector_table(
            "routes",
            selectors,
            ("selector_index", "selected_id", "conversation_relation", "turn_relation"),
            dialect=self.dialect,
        )
        params["kind"] = ROUTING_ATTEMPT_EVENT
        ranked, select, names = self._attempt_parts(
            "r.id IN (q.conversation_relation,q.turn_relation)"
        )
        return (cte, ranked), select, names, params, selectors

    def _attempt_parts(self, relation_predicate, *, coordinates=""):
        native, dialect = _Native(self.dialect), self.dialect
        table = native.table
        fields = (
            "attempt_id",
            "conversation_id",
            "request_key_digest",
            "state",
            "revision",
            "turn_id",
            "latest_event_id",
            "payload_json",
        )
        if dialect == "sqlite":
            fields += ("history_transition_id",)
        packed = packed_rows(
            tuple((field, "f." + field) for field in _EVENT),
            "ranked_facts f",
            "f.selector_index=q.selector_index AND f.route_pos<=13",
            dialect=dialect,
        )
        members = packed_rows(
            tuple((field, "m." + field) for field in _PARTICIPANT),
            table("relation_participants") + " m",
            "m.relation_id=r.id",
            dialect=dialect,
        )
        relations = packed_rows(
            tuple((field, "r." + field) for field in _RELATION) + (("participant_rows", members),),
            table("relations") + " r",
            relation_predicate,
            dialect=dialect,
        )
        ranked = (
            f"ranked_facts AS (SELECT q.selector_index, e.*, ROW_NUMBER() OVER "
            f"(PARTITION BY q.selector_index ORDER BY e.sequence) AS route_pos FROM rel_set_routes q "
            f"JOIN {table('events')} e ON e.event_type={native.bind('kind')} "
            f"AND ({native.match('attempt_id', value='q.selected_id')}))"
        )
        select = (
            "SELECT q.selector_index,"
            + coordinates
            + ",".join("p." + field for field in fields)
            + f",b.id AS brane_id,b.brane_type,b.source_event_id,{packed} AS facts,{relations} AS graph_rows "
            f"FROM rel_set_routes q LEFT JOIN {table('conversation_routing_attempts')} p ON p.attempt_id=q.selected_id "
            f"LEFT JOIN {table('branes')} b ON b.id=q.selected_id"
        )
        names = (*fields, "brane_id", "brane_type", "source_event_id", "facts", "graph_rows")
        return ranked, select, names

    def context_part(self, attempt_id):
        ctes, select, names, params, selectors = self._attempt_query((attempt_id,))
        params["ctx_route_id"] = attempt_id
        part = (
            (*ctes, "ctx_route_rows AS (" + select + ")"),
            [
                "SELECT 'ctx_route_attempt' AS record_role,"
                + _Native(self.dialect).bind("ctx_route_id")
                + " AS record_key,0 AS record_position FROM ctx_route_rows"
            ],
            ["cr." + name + " AS ra_" + name for name in names],
            [
                "LEFT JOIN ctx_route_rows cr ON k.record_role='ctx_route_attempt' AND cr.selector_index=0"
            ],
            params,
        )
        return part, names, selectors[0][3]

    def _decode(self, store, row, attempt_id, turn_relation, *, queue, admitted_history=None):
        events = tuple(
            self.decode(value)
            for value in sorted(unpack(row["facts"]), key=lambda value: value["sequence"])
        )
        if row["attempt_id"] is None and not events and row["brane_id"] is None:
            return None
        if row["attempt_id"] is None or not events or row["brane_id"] is None:
            raise RoutingAttemptConflict("routing_attempt_lineage_invalid")
        current = require_routing_attempt_facts(events)
        if queue:
            store._owner(current.session_id)
        projected = row["payload_json"]
        projected = json.loads(projected) if isinstance(projected, str | bytes) else projected
        if (
            current.attempt_id != attempt_id
            or row["brane_type"] != ROUTING_ATTEMPT_BRANE
            or row["source_event_id"] != events[0].id
            or not RoutingReadAdapter.projection_matches(row, current, events, projected)
        ):
            raise RoutingAttemptConflict("routing_attempt_projection_invalid")
        if self.dialect == "sqlite":
            from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryReader

            reader = SQLiteHistoryReader(store._connection, store._transactions)
            history = reader.current() if admitted_history is None else admitted_history
            current_transition = history.transition_event_id
            if (
                history.transition_sequence is not None
                and events[0].sequence < history.transition_sequence
            ):
                history = reader.fact_history(events[0].sequence, last_sequence=events[-1].sequence)
            if row["history_transition_id"] != history.transition_event_id:
                raise RoutingAttemptConflict("routing_attempt_history_invalid")
        graphs = {}
        for graph in unpack(row["graph_rows"]):
            if current.turn_id is None and graph["id"] == turn_relation:
                continue
            relation = Relation(
                **{key: graph[key] for key in _RELATION},
                participants=tuple(
                    RelationParticipant(**item)
                    for item in sorted(
                        unpack(graph["participant_rows"]), key=lambda item: item["position"]
                    )
                ),
            )
            if relation.id in graphs:
                raise RoutingAttemptConflict("routing_attempt_relation_invalid")
            graphs[relation.id] = relation
        expected = [("conversation", current.session_id, events[0].id)]
        if current.turn_id is not None:
            expected.append(("turn", current.turn_id, events[-1].id))
        for role, target, event in expected:
            fields = (
                store._relation_fields(attempt_id, role, target, event, routing=True)
                if queue
                else store._relation_fields(current, role, target, event)
            )
            relation = graphs.get(fields.pop("relation_id"))
            if not RoutingReadAdapter.relation_matches(relation, fields):
                raise RoutingAttemptConflict("routing_attempt_relation_invalid")
        if self.dialect == "sqlite" and not queue and admitted_history is None:
            from branespace.data_layer.common.transactions.admission_rows import (
                read_observed_record,
            )

            read_observed_record(
                store,
                participant="routing_attempts",
                key=("current_history", current.attempt_id),
                read=lambda: row["history_transition_id"] == current_transition,
            )
        return (current, events[-1].sequence) if queue else current


_ACTIVE = "state IN ('reserved', 'classifying', 'selected', 'dispatching')"


def inventory(store, rows):
    records = tuple(store.get(row["attempt_id"]) for row in rows)
    if any(record is None for record in records):
        raise RoutingAttemptConflict("routing_attempt_inventory_invalid")
    return records


def request_record(store, digest, bind):
    predicate = f"request_key_digest = {bind}"
    record = store._one(store._records(predicate, predicate, (digest,)))
    if record is not None and record.request_key_digest != digest:
        raise RoutingAttemptConflict("routing_attempt_inventory_invalid")
    return record


def turn_record(store, turn_id, bind):
    predicate = f"turn_id = {bind}"
    record = store._one(store._records(predicate, predicate, (turn_id,)))
    if record is not None and record.turn_id != turn_id:
        raise RoutingAttemptConflict("routing_attempt_inventory_invalid")
    return record


def active_record(store, session_id, bind):
    return store._one(
        store._records(
            f"conversation_id = {bind} AND {_ACTIVE}",
            f"session_id = {bind} AND {_ACTIVE}",
            (session_id,),
        )
    )


def pending(self):
    records = self._records(_ACTIVE, _ACTIVE, limit=64)
    if any(record.state not in ROUTING_ACTIVE_STATES for record in records):
        raise RoutingAttemptConflict("routing_attempt_inventory_invalid")
    return records


def submitted_record(store, session_id, bind):
    record = store._one(
        store._records(
            f"conversation_id = {bind} AND state = 'submitted'",
            f"session_id = {bind} AND state = 'submitted'",
            (session_id,),
            limit=1,
            descending=True,
        )
    )
    if record is not None and (record.session_id != session_id or record.state != "submitted"):
        raise RoutingAttemptConflict("routing_attempt_inventory_invalid")
    return record


def _require_relation(self, record, role, target_id, event_id):
    fields = self._relation_fields(record, role, target_id, event_id)
    relation = self._relations.get_relation(fields.pop("relation_id"))
    if not RoutingReadAdapter.relation_matches(relation, fields):
        raise RoutingAttemptConflict("routing_attempt_relation_invalid")

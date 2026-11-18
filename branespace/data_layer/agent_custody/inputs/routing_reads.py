"""One canonical routing-attempt acquisition, shared by the native adapters."""

import json
from types import FunctionType
from uuid import UUID, uuid5

from branespace.data_layer.agent_custody.currentness.parents import _read
from branespace.data_layer.agent_custody.graph_sets.rowsets import (
    event_decoder,
    packed_rows,
    unpack,
)
from branespace.data_layer.agent_custody.turns.graph import _Native
from branespace.kernel.domain.agents.routing.attempts import (
    ROUTING_ATTEMPT_BRANE,
    ROUTING_ATTEMPT_EVENT,
    RoutingAttemptConflict,
    require_routing_attempt_facts,
)
from branespace.kernel.domain.substrate.branes import Relation, RelationParticipant

_EVENT = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")
_RELATION = ("id", "relation_type", "source_event_id", "created_at", "weight", "schema_version")
_PARTICIPANT = ("role", "target_type", "target_id", "position")


class RoutingReadAdapter:
    def __init__(self, cls, dialect):
        self.cls, self.dialect = cls, dialect
        self.methods = tuple(
            (name, value)
            for name, value in vars(cls).items()
            if type(value) in (FunctionType, staticmethod, classmethod)
        )
        self.decode = event_decoder(dialect)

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

    def get(self, store, attempt_id, *, queue=False):
        native, dialect = _Native(self.dialect), self.dialect
        bind, table = native.bind, native.table
        params = dict(
            identity=attempt_id,
            kind=ROUTING_ATTEMPT_EVENT,
            conversation_relation=str(uuid5(UUID(attempt_id), "conversation")),
            turn_relation=str(uuid5(UUID(attempt_id), "turn")),
        )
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
        limit = (
            " OFFSET 0 ROWS FETCH NEXT 13 ROWS ONLY"
            if dialect == "sqlserver"
            else " FETCH FIRST 13 ROWS ONLY"
            if dialect == "oracle"
            else " LIMIT 13"
        )
        facts = (
            f"attempt_facts AS (SELECT e.* FROM {table('events')} e "
            f"WHERE e.event_type={bind('kind')} AND ({native.match('attempt_id', value=bind('identity'))}) "
            "ORDER BY e.sequence" + limit + ")"
        )
        packed = packed_rows(
            tuple((field, "f." + field) for field in _EVENT),
            "attempt_facts f",
            "1=1",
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
            "r.id IN (" + bind("conversation_relation") + "," + bind("turn_relation") + ")",
            dialect=dialect,
        )
        dual = " FROM dual" if dialect == "oracle" else ""
        query = (
            "WITH "
            + facts
            + " SELECT "
            + ",".join("p." + field for field in fields)
            + ",b.id AS brane_id,b.brane_type,b.source_event_id,"
            + packed
            + " AS facts,"
            + relations
            + " AS graph_rows FROM (SELECT "
            + bind("identity")
            + " AS selected_id"
            + dual
            + ") q LEFT JOIN "
            + table("conversation_routing_attempts")
            + " p ON p.attempt_id=q.selected_id "
            "LEFT JOIN " + table("branes") + " b ON b.id=q.selected_id"
        )
        rows = _read(store._connection, query, params, dialect=dialect, bound=1)
        if len(rows) != 1:
            raise RoutingAttemptConflict("routing_attempt_lineage_invalid")
        row = rows[0]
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
            or row["latest_event_id"] != events[-1].id
            or row["conversation_id"] != current.session_id
            or row["request_key_digest"] != current.request_key_digest
            or row["state"] != current.state
            or row["revision"] != current.revision
            or row["turn_id"] != current.turn_id
            or projected != current.payload()
        ):
            raise RoutingAttemptConflict("routing_attempt_projection_invalid")
        if dialect == "sqlite":
            from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryReader

            reader = SQLiteHistoryReader(store._connection, store._transactions)
            history = reader.current()
            if (
                history.transition_sequence is not None
                and events[0].sequence < history.transition_sequence
            ):
                history = reader.fact_history(events[0].sequence, last_sequence=events[-1].sequence)
            if row["history_transition_id"] != history.transition_event_id:
                raise RoutingAttemptConflict("routing_attempt_history_invalid")
        graphs = {}
        for graph in unpack(row["graph_rows"]):
            if current.turn_id is None and graph["id"] == params["turn_relation"]:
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
            fields = (store._relation_fields(attempt_id, role, target, event, routing=True) if queue
                      else store._relation_fields(current, role, target, event))
            relation = graphs.get(fields.pop("relation_id"))
            if relation is None or any(
                getattr(relation, key) != value for key, value in fields.items()
            ):
                raise RoutingAttemptConflict("routing_attempt_relation_invalid")
        return (current, events[-1].sequence) if queue else current

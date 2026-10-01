"""Event-backed presentation results; no private plugin table or business writes."""

from uuid import UUID, uuid5

from branespace.data_layer.sqlite.agents.delegations.function_tool_turns import (
    function_tool_turn_for_run,
)
from branespace.data_layer.sqlite.agents.delegations.tool_invocations import (
    SQLiteToolInvocationStore,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType

EVENT = "plugin.view_result.captured.v1"
SOURCE = "kernel.plugin_view_results"
BRANE_TYPE = "core.plugin_view_result.v1"
RELATION_TYPE = "core.plugin_view_result.provenance.v1"


class SQLitePluginViewResultStore:
    def __init__(self, connection, transactions):
        self.connection, self.transactions = connection, transactions

    def capture(self, *, scope, expected, view, binding, stored):
        self.transactions.require_active(scope)
        invocations = SQLiteToolInvocationStore(self.connection, transactions=self.transactions)
        invocation_id = expected.reservation.payload["invocation_id"]
        if (
            invocations.get(invocation_id) != expected
            or expected.settlement is None
            or expected.settlement["settlement"] != "succeeded"
        ):
            raise ValueError("presentation_result_settlement_unavailable")
        approval = expected.reservation.approval
        value = approval.payload
        if binding.digest != value["saved_profile_tool_binding_digest"]:
            raise ValueError("presentation_result_binding_changed")
        turn = function_tool_turn_for_run(
            self.connection, job_id=value["job_id"], run_id=value["run_id"]
        )
        if turn is None:
            return None  # Standalone runs have no conversation disclosure surface.
        identity = str(uuid5(UUID(invocation_id), view["view_type_id"]))
        branes, events = SQLiteBraneStore(self.connection), SQLiteEventStore(self.connection)
        existing = branes.get_brane(identity)
        if existing is not None:
            event = events.get_event(existing.source_event_id)
            if (
                existing.brane_type != BRANE_TYPE
                or event is None
                or event.event_type != EVENT
                or event.source != SOURCE
                or event.payload["content_object_id"] != stored.object_id.value
                or event.payload["view"] != view
                or event.payload["binding"] != binding.payload
            ):
                raise ValueError("presentation_result_identity_conflict")
            return event
        payload = {
            "schema_version": 1,
            "result_id": identity,
            "conversation_id": turn.turn.conversation_id,
            "turn_id": turn.turn.turn_id,
            "job_id": value["job_id"],
            "run_id": value["run_id"],
            "invocation_id": invocation_id,
            "settlement_event_id": expected.settlement_event_id,
            "view": view,
            "binding": binding.payload,
            "content_object_id": stored.object_id.value,
            "content_size_bytes": stored.size_bytes,
        }
        event = events.append(
            event_type=EVENT, source=SOURCE, actor_id=approval.actor_id, payload=payload
        )
        branes.create_brane(brane_id=identity, brane_type=BRANE_TYPE, source_event_id=event.id)
        SQLiteRelationStore(self.connection).create_relation(
            relation_id=identity,
            relation_type=RELATION_TYPE,
            source_event_id=event.id,
            participants=(
                RelationParticipant("result", RelationTargetType.BRANE, identity, 1),
                RelationParticipant("invocation", RelationTargetType.BRANE, invocation_id, 2),
                RelationParticipant(
                    "conversation", RelationTargetType.BRANE, turn.turn.conversation_id, 3
                ),
                RelationParticipant(
                    "content", RelationTargetType.OBJECT, stored.object_id.value, 4
                ),
            ),
        )
        return event

    def read(self, *, conversation_id, result_id=None):
        rows = self.connection.execute(
            """SELECT e.id FROM events AS e JOIN branes AS b ON b.source_event_id = e.id
               WHERE e.event_type = ? AND e.source = ? AND b.brane_type = ?
                 AND json_extract(e.payload_json, '$.conversation_id') = ?
                 AND (? IS NULL OR b.id = ?) ORDER BY e.sequence DESC LIMIT 32""",
            (EVENT, SOURCE, BRANE_TYPE, conversation_id, result_id, result_id),
        ).fetchall()
        events = SQLiteEventStore(self.connection)
        result = []
        for row in rows:
            event = events.get_event(row["id"])
            value = event.payload
            brane = SQLiteBraneStore(self.connection).get_brane(value["result_id"])
            relation = SQLiteRelationStore(self.connection).get_relation(value["result_id"])
            participants = (
                RelationParticipant("result", RelationTargetType.BRANE, value["result_id"], 1),
                RelationParticipant(
                    "invocation", RelationTargetType.BRANE, value["invocation_id"], 2
                ),
                RelationParticipant(
                    "conversation", RelationTargetType.BRANE, value["conversation_id"], 3
                ),
                RelationParticipant(
                    "content", RelationTargetType.OBJECT, value["content_object_id"], 4
                ),
            )
            if (
                brane is None
                or brane.brane_type != BRANE_TYPE
                or brane.source_event_id != event.id
                or relation is None
                or relation.relation_type != RELATION_TYPE
                or relation.source_event_id != event.id
                or relation.participants != participants
            ):
                raise ValueError("presentation_result_provenance_unavailable")
            result.append(event)
        return tuple(result)

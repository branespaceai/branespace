"""Event-backed presentation results; no private plugin table or business writes."""

from uuid import UUID, uuid5

from branespace.data_layer.mysql.database.statements import rows as native_rows
from branespace.kernel.domain.extensions.plugin_views import (
    PLUGIN_VIEW_RESULT_BRANE_TYPE as BRANE_TYPE,
)
from branespace.kernel.domain.extensions.plugin_views import PLUGIN_VIEW_RESULT_EVENT as EVENT
from branespace.kernel.domain.extensions.plugin_views import (
    PLUGIN_VIEW_RESULT_RELATION_TYPE as RELATION_TYPE,
)
from branespace.kernel.domain.extensions.plugin_views import PLUGIN_VIEW_RESULT_SOURCE as SOURCE
from branespace.kernel.domain.governance.identity import ResourceAuthorityError
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class MySQLPluginViewResultStore:
    def __init__(
        self,
        connection,
        transactions,
        *,
        turns,
        invocations,
        conversations,
        events,
        branes,
        relations,
    ):
        self._connection, self._transactions = (connection, transactions)
        self._turns, self._invocations, self._conversations = (turns, invocations, conversations)
        self._events, self._branes, self._relations = (events, branes, relations)

    def _require_participants(self):
        for participant in (
            self._turns,
            self._invocations,
            self._conversations,
            self._events,
            self._branes,
            self._relations,
        ):
            if participant._connection is not self._connection:
                raise TransactionScopeError("Tool-result participant belongs to another session.")

    def _require_conversation(self, conversation_id, principal_scope):
        self._require_participants()
        if self._conversations.get_private_session(conversation_id, principal_scope) is None:
            raise ResourceAuthorityError("Tool-result conversation is unavailable.")

    def capture(self, *, scope, principal_scope, expected, view, binding, stored):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        self._require_participants()
        invocations = self._invocations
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
        turn = self._turns.for_run(job_id=value["job_id"], run_id=value["run_id"])
        if turn is None:
            return None
        self._require_conversation(turn.turn.conversation_id, principal_scope)
        identity = str(uuid5(UUID(invocation_id), view["view_type_id"]))
        branes, events = (self._branes, self._events)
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
        existing = branes.get_brane(identity)
        if existing is not None:
            rows = self.read(
                principal_scope=principal_scope,
                conversation_id=turn.turn.conversation_id,
                result_id=identity,
            )
            if (
                len(rows) != 1
                or rows[0].payload != payload
                or rows[0].actor_id != approval.actor_id
            ):
                raise ValueError("presentation_result_identity_conflict")
            return rows[0]
        event = events.append(
            event_type=EVENT, source=SOURCE, actor_id=approval.actor_id, payload=payload
        )
        branes.create_brane(brane_id=identity, brane_type=BRANE_TYPE, source_event_id=event.id)
        self._relations.create_relation(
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

    def read(self, *, principal_scope, conversation_id, result_id=None):
        self._require_participants()
        if self._conversations.get_private_session(conversation_id, principal_scope) is None:
            return ()
        rows = native_rows(
            self._connection,
            (
                "SELECT e.id,b.id AS result_id FROM events e JOIN branes b ON "
                "b.source_event_id=e.id WHERE e.event_type=%(event_type)s AND "
                "e.source=%(source)s AND b.brane_type=%(brane_type)s AND ((CASE "
                "(JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.conversation_id')) COLLATE "
                "utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN "
                "'number' WHEN 'DECIMAL' THEN 'number' ELSE "
                "LOWER((JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.conversation_id')) "
                "COLLATE utf8mb4_0900_bin)) END)='string' AND "
                "(JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.conversation_id')) COLLATE "
                "utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = %(conversation)s) AND "
                "(%(result_id)s IS NULL OR b.id=%(result_id)s) ORDER BY e.sequence DESC "
                "LIMIT 32"
            ),
            {
                "event_type": EVENT,
                "source": SOURCE,
                "brane_type": BRANE_TYPE,
                "conversation": conversation_id,
                "result_id": result_id,
            },
        )
        events = self._events
        result = []
        for row in rows:
            event = events.get_event(row["id"])
            value = event.payload
            brane = self._branes.get_brane(value["result_id"])
            relation = self._relations.get_relation(value["result_id"])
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
                value["result_id"] != row["result_id"]
                or brane is None
                or brane.brane_type != BRANE_TYPE
                or (brane.source_event_id != event.id)
                or (relation is None)
                or (relation.relation_type != RELATION_TYPE)
                or (relation.source_event_id != event.id)
                or (relation.participants != participants)
            ):
                raise ValueError("presentation_result_provenance_unavailable")
            result.append(event)
        return tuple(result)

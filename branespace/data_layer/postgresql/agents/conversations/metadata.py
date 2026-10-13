"""Conversation metadata and direct-turn activity projections."""

from __future__ import annotations

from psycopg import Connection

from branespace.data_layer.postgresql.governance.identity.resource_ownership import (
    PostgreSQLResourceOwnershipStore,
)
from branespace.data_layer.postgresql.runtime.exclusions import excluded_conversation_ids
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore
from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionRecord,
    AgentSessionTurnValidationError,
    validate_session_title,
    validate_timestamp,
    validate_uuid,
)
from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceAuthorityError
from branespace.kernel.domain.substrate.events import require_non_empty

_SELECT = """
SELECT
    b.id AS conversation_id,
    b.source_event_id AS source_event_id,
    b.created_at AS created_at,
    GREATEST(s.updated_at, COALESCE(
        (SELECT t.updated_at
         FROM conversation_agent_turns AS t
         WHERE t.conversation_id = b.id
         ORDER BY t.accepted_event_sequence DESC
         LIMIT 1),
        b.created_at
    )) AS updated_at,
    (SELECT COUNT(*)
     FROM conversation_agent_turns AS t
     WHERE t.conversation_id = b.id) AS turn_count,
    (SELECT t.submitted_content_object_id
     FROM conversation_agent_turns AS t
     WHERE t.conversation_id = b.id
     ORDER BY t.accepted_event_sequence
     LIMIT 1) AS first_submitted_content_object_id,
    (SELECT t.turn_id
     FROM conversation_agent_turns AS t
     WHERE t.conversation_id = b.id
     ORDER BY t.accepted_event_sequence DESC
     LIMIT 1) AS latest_turn_id,
    (SELECT t.state
     FROM conversation_agent_turns AS t
     WHERE t.conversation_id = b.id
     ORDER BY t.accepted_event_sequence DESC
     LIMIT 1) AS latest_turn_state,
    (SELECT t.turn_id
     FROM conversation_agent_turns AS t
     WHERE t.conversation_id = b.id
       AND t.state IN ('queued', 'running', 'cancellation_requested')
     ORDER BY t.accepted_event_sequence
     LIMIT 1) AS active_turn_id,
    (SELECT t.state
     FROM conversation_agent_turns AS t
     WHERE t.conversation_id = b.id
       AND t.state IN ('queued', 'running', 'cancellation_requested')
     ORDER BY t.accepted_event_sequence
     LIMIT 1) AS active_turn_state,
    s.title_override AS title_override,
    s.archived AS archived,
    s.revision AS session_revision,
    s.latest_event_id AS metadata_event_id,
    s.latest_event_sequence AS metadata_event_sequence
FROM branes AS b
JOIN conversation_agent_sessions AS s ON s.conversation_id = b.id
WHERE b.brane_type = 'core.conversation'
"""


class PostgreSQLConversationMetadataStore:
    def __init__(
        self,
        connection: Connection,
        transactions: PostgreSQLUnitOfWork,
        ownership: PostgreSQLResourceOwnershipStore,
    ) -> None:
        self._connection = connection
        self._transactions = transactions
        self._ownership = ownership

    def corpus_revision_watermarks(
        self, *, event_types, feedback_event_type, projection_job_type
    ) -> tuple[int, int]:
        normalized = [require_non_empty("event_type", value) for value in event_types]
        feedback_event_type = require_non_empty("feedback_event_type", feedback_event_type)
        projection_job_type = require_non_empty("projection_job_type", projection_job_type)
        row = self._connection.execute(
            """
            SELECT
                (SELECT COALESCE(MAX(sequence), 0) FROM events
                 WHERE event_type = ANY(%s)) AS corpus_revision,
                (SELECT COALESCE(MAX(sequence), 0) FROM events
                 WHERE event_type = %s) AS feedback_revision,
                (SELECT COALESCE(MAX(e.sequence), 0) FROM events e
                 JOIN jobs j ON j.id = e.payload_json::json->>'job_id'
                 WHERE e.source = 'kernel.runtime'
                   AND e.event_type IN ('kernel.job.created', 'kernel.job.state_changed')
                   AND j.job_type = %s) AS projection_revision
            """,
            (normalized, feedback_event_type, projection_job_type),
        ).fetchone()
        non_feedback = max(int(row["corpus_revision"]), int(row["projection_revision"]))
        return max(non_feedback, int(row["feedback_revision"])), non_feedback

    def latest_metadata_events(self, conversation_id: str):
        rows = self._connection.execute(
            "SELECT DISTINCT ON (CASE WHEN event_type = 'kernel.conversation.session.renamed' "
            "THEN 'title' ELSE 'archive' END) id FROM events WHERE "
            "event_type IN ('kernel.conversation.session.renamed', "
            "'kernel.conversation.session.archived', 'kernel.conversation.session.restored') "
            "AND payload_json::jsonb->>'session_id' COLLATE \"C\" = %s "
            "ORDER BY CASE WHEN event_type = 'kernel.conversation.session.renamed' "
            "THEN 'title' ELSE 'archive' END, sequence DESC",
            (validate_uuid("conversation_id", conversation_id),),
        ).fetchall()
        events = PostgreSQLEventStore(self._connection, self._transactions)
        return tuple(events.get_event(row["id"]) for row in rows)

    def private_message_relation_ids(
        self, principal_scope: PrincipalScope, *, event_id: str, relation_type: str, limit: int
    ) -> tuple[str, ...]:
        self._ownership.require_private_scope(principal_scope)
        if type(limit) is not int or not 1 <= limit <= 101:
            raise AgentSessionTurnValidationError("session limit is invalid.")
        excluded = excluded_conversation_ids(self._connection, self._transactions)
        rows = self._connection.execute(
            """
            SELECT r.id FROM relations r
            WHERE r.relation_type = %s
              AND EXISTS (SELECT 1 FROM relation_participants e
                  WHERE e.relation_id = r.id AND e.target_type = 'event' AND e.target_id = %s)
              AND EXISTS (
                  SELECT 1 FROM relation_participants m
                  JOIN relation_participants member ON member.target_id = m.target_id
                      AND member.target_type = 'brane' AND member.role = 'message'
                  JOIN relations membership ON membership.id = member.relation_id
                      AND membership.relation_type = 'core.conversation.has_message'
                  JOIN relation_participants parent ON parent.relation_id = membership.id
                      AND parent.target_type = 'brane' AND parent.role = 'conversation'
                  JOIN resource_ownerships own ON own.resource_id = parent.target_id
                  WHERE m.relation_id = r.id AND m.role = 'message' AND m.target_type = 'brane'
                      AND own.principal_id = %s AND own.private_space_id = %s
                      AND parent.target_id <> ALL(%s))
            ORDER BY r.created_at COLLATE "C", r.id COLLATE "C" LIMIT %s
            """,
            (
                require_non_empty("relation_type", relation_type),
                require_non_empty("event_id", event_id),
                principal_scope.principal_id,
                principal_scope.private_space_id,
                list(excluded),
                limit,
            ),
        ).fetchall()
        return tuple(row["id"] for row in rows)

    def update_session_metadata(
        self,
        *,
        conversation_id: str,
        expected_revision: int,
        title_override: str | None,
        archived: bool,
        event_id: str,
        event_sequence: int,
        timestamp: str,
    ) -> AgentSessionRecord:
        self._transactions.require_writable(self._connection)
        conversation_id = validate_uuid("conversation_id", conversation_id)
        event_id = validate_uuid("event_id", event_id)
        timestamp = validate_timestamp(timestamp)
        if type(expected_revision) is not int or expected_revision < 1:
            raise AgentSessionTurnValidationError("session revision is invalid.")
        if title_override is not None:
            title_override = validate_session_title(title_override)
        if type(archived) is not bool:
            raise AgentSessionTurnValidationError("session archived flag is invalid.")
        if type(event_sequence) is not int or event_sequence < 1:
            raise AgentSessionTurnValidationError("session event sequence is invalid.")
        cursor = self._connection.execute(
            "UPDATE conversation_agent_sessions SET title_override = %s, archived = %s, "
            "revision = revision + 1, latest_event_id = %s, latest_event_sequence = %s, "
            "updated_at = %s WHERE conversation_id = %s AND revision = %s",
            (
                title_override,
                archived,
                event_id,
                event_sequence,
                timestamp,
                conversation_id,
                expected_revision,
            ),
        )
        if cursor.rowcount != 1:
            raise AgentSessionTurnValidationError("session metadata revision is no longer current.")
        record = self.get_session(conversation_id)
        if record is None:
            raise AgentSessionTurnValidationError("conversation metadata was not persisted.")
        return record

    def insert_session_metadata(
        self,
        *,
        conversation_id: str,
        source_event_id: str,
        source_event_sequence: int,
        timestamp: str,
    ) -> AgentSessionRecord:
        self._transactions.require_writable(self._connection)
        conversation_id = validate_uuid("conversation_id", conversation_id)
        source_event_id = validate_uuid("source_event_id", source_event_id)
        timestamp = validate_timestamp(timestamp)
        if type(source_event_sequence) is not int or source_event_sequence < 1:
            raise AgentSessionTurnValidationError("source event sequence is invalid.")
        self._connection.execute(
            "INSERT INTO conversation_agent_sessions "
            "(conversation_id, revision, latest_event_id, latest_event_sequence, created_at, updated_at) "
            "VALUES (%s, 1, %s, %s, %s, %s)",
            (conversation_id, source_event_id, source_event_sequence, timestamp, timestamp),
        )
        record = self.get_session(conversation_id)
        if record is None:
            raise AgentSessionTurnValidationError("conversation metadata was not persisted.")
        return record

    def get_session(self, conversation_id: str) -> AgentSessionRecord | None:
        row = self._connection.execute(
            _SELECT + " AND b.id = %s", (validate_uuid("conversation_id", conversation_id),)
        ).fetchone()
        return None if row is None else _record(row)

    def list_sessions(
        self, *, limit: int, include_archived: bool = False
    ) -> tuple[AgentSessionRecord, ...]:
        if type(limit) is not int or not 1 <= limit <= 101:
            raise AgentSessionTurnValidationError("session limit is invalid.")
        if type(include_archived) is not bool:
            raise AgentSessionTurnValidationError("include_archived is invalid.")
        rows = self._connection.execute(
            _SELECT
            + ("" if include_archived else " AND NOT s.archived")
            + " ORDER BY updated_at DESC, conversation_id DESC LIMIT %s",
            (limit,),
        ).fetchall()
        return tuple(_record(row) for row in rows)

    def get_private_session(
        self, conversation_id: str, principal_scope: PrincipalScope
    ) -> AgentSessionRecord | None:
        self._ownership.require_private_scope(principal_scope)
        if conversation_id in excluded_conversation_ids(self._connection, self._transactions):
            return None
        row = self._connection.execute(
            _SELECT + _OWNERSHIP_PREDICATE + " AND b.id = %s",
            (
                principal_scope.principal_id,
                principal_scope.private_space_id,
                validate_uuid("conversation_id", conversation_id),
            ),
        ).fetchone()
        return None if row is None else self._private_record(row, principal_scope)

    def list_private_sessions(
        self,
        principal_scope: PrincipalScope,
        *,
        limit: int,
        include_archived: bool = False,
        order_by: str = "updated_desc",
    ) -> tuple[AgentSessionRecord, ...]:
        self._ownership.require_private_scope(principal_scope)
        if type(limit) is not int or not 1 <= limit <= 101:
            raise AgentSessionTurnValidationError("session limit is invalid.")
        if type(include_archived) is not bool:
            raise AgentSessionTurnValidationError("include_archived is invalid.")
        excluded = excluded_conversation_ids(self._connection, self._transactions)
        orders = {
            "updated_desc": 'updated_at COLLATE "C" DESC, conversation_id COLLATE "C" DESC',
            "created_asc": 'b.created_at COLLATE "C" ASC, b.id COLLATE "C" ASC',
        }
        if not isinstance(order_by, str) or order_by not in orders:
            raise AgentSessionTurnValidationError("session order is invalid.")
        rows = self._connection.execute(
            _SELECT
            + _OWNERSHIP_PREDICATE
            + " AND b.id <> ALL(%s)"
            + ("" if include_archived else _CANONICAL_UNARCHIVED)
            + f" ORDER BY {orders[order_by]} LIMIT %s",
            (principal_scope.principal_id, principal_scope.private_space_id, list(excluded), limit),
        ).fetchall()
        return tuple(self._private_record(row, principal_scope) for row in rows)

    def _private_record(self, row, principal_scope: PrincipalScope) -> AgentSessionRecord:
        if self._ownership.get_owned(row["conversation_id"], principal_scope) is None:
            raise ResourceAuthorityError("Conversation ownership is unavailable.")
        return _record(row)


_OWNERSHIP_PREDICATE = """
 AND EXISTS (SELECT 1 FROM resource_ownerships own
    WHERE own.resource_id = b.id AND own.principal_id = %s AND own.private_space_id = %s)
"""


def _record(row) -> AgentSessionRecord:
    return AgentSessionRecord(**row)


_CANONICAL_UNARCHIVED = """
 AND COALESCE((SELECT e.event_type = 'kernel.conversation.session.archived'
     AND e.source = 'kernel.conversation.runtime'
     AND e.payload_json::jsonb->'archived' = 'true'::jsonb
     AND e.payload_json::jsonb->'schema_version' = '1'::jsonb
   FROM events e WHERE e.event_type IN (
     'kernel.conversation.session.archived', 'kernel.conversation.session.restored')
   AND e.payload_json::jsonb->>'session_id' COLLATE "C" = b.id
   ORDER BY e.sequence DESC LIMIT 1), FALSE) = FALSE
"""

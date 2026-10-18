"""Scoped metadata projection; ownership predicates precede row materialization."""

from __future__ import annotations

import json
import sqlite3

from branespace.data_layer.sqlite.agents.conversation_turns.corpus_revision import (
    corpus_revision_watermarks,
)
from branespace.data_layer.sqlite.agents.conversation_turns.store import (
    _SESSION_SELECT,
    SQLiteAgentSessionTurnStore,
    _session_from_row,
    _validate_limit,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.identity.ownership import SQLiteResourceOwnershipStore
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionRecord,
    AgentSessionTurnValidationError,
    validate_uuid,
)
from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceAuthorityError
from branespace.kernel.domain.substrate.events import require_non_empty

_OWNERSHIP_PREDICATE = """
 AND EXISTS (SELECT 1 FROM resource_ownerships own
    WHERE own.resource_id = b.id AND own.principal_id = ? AND own.private_space_id = ?)
"""


class SQLitePrivateConversationMetadataStore(SQLiteAgentSessionTurnStore):
    def __init__(
        self, connection: sqlite3.Connection, ownership: SQLiteResourceOwnershipStore
    ) -> None:
        super().__init__(connection)
        self._ownership = ownership

    def corpus_revision_watermarks(self, **values) -> tuple[int, int]:
        return corpus_revision_watermarks(self._connection, **values)

    def latest_metadata_events(self, conversation_id: str):
        rows = self._connection.execute(
            "WITH ranked AS (SELECT id, ROW_NUMBER() OVER (PARTITION BY "
            "CASE WHEN event_type = 'kernel.conversation.session.renamed' THEN 'title' ELSE 'archive' END "
            "ORDER BY sequence DESC) AS rank FROM events WHERE "
            "event_type IN ('kernel.conversation.session.renamed', "
            "'kernel.conversation.session.archived', 'kernel.conversation.session.restored') "
            "AND json_extract(payload_json, '$.session_id') = ?) SELECT id FROM ranked WHERE rank = 1",
            (validate_uuid("conversation_id", conversation_id),),
        ).fetchall()
        events = SQLiteEventStore(self._connection)
        return tuple(events.get_event(row["id"]) for row in rows)

    def private_message_relation_ids(
        self, principal_scope: PrincipalScope, *, event_id: str, relation_type: str, limit: int
    ) -> tuple[str, ...]:
        self._ownership.require_private_scope(principal_scope)
        _validate_limit(limit)
        exclusions = json.dumps(tuple(sorted(self._ownership.restored_exclusions())))
        rows = self._connection.execute(
            """
            SELECT r.id FROM relations r
            WHERE r.relation_type = ?
              AND EXISTS (SELECT 1 FROM relation_participants e
                  WHERE e.relation_id = r.id AND e.target_type = 'event' AND e.target_id = ?)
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
                      AND own.principal_id = ? AND own.private_space_id = ?
                      AND parent.target_id NOT IN (SELECT value FROM json_each(?)))
            ORDER BY r.created_at COLLATE BINARY, r.id COLLATE BINARY LIMIT ?
            """,
            (
                require_non_empty("relation_type", relation_type),
                require_non_empty("event_id", event_id),
                principal_scope.principal_id,
                principal_scope.private_space_id,
                exclusions,
                limit,
            ),
        ).fetchall()
        return tuple(row["id"] for row in rows)

    def get_private_session(
        self, conversation_id: str, principal_scope: PrincipalScope
    ) -> AgentSessionRecord | None:
        self._ownership.require_private_scope(principal_scope)
        if conversation_id in self._ownership.restored_exclusions():
            return None
        row = self._connection.execute(
            _SESSION_SELECT + _OWNERSHIP_PREDICATE + " AND b.id = ?",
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
        _validate_limit(limit)
        if type(include_archived) is not bool:
            raise AgentSessionTurnValidationError("include_archived is invalid.")
        orders = {
            "updated_desc": "updated_at COLLATE BINARY DESC, conversation_id COLLATE BINARY DESC",
            "created_asc": "b.created_at COLLATE BINARY ASC, b.id COLLATE BINARY ASC",
        }
        if not isinstance(order_by, str) or order_by not in orders:
            raise AgentSessionTurnValidationError("session order is invalid.")
        exclusions = json.dumps(tuple(sorted(self._ownership.restored_exclusions())))
        rows = self._connection.execute(
            _SESSION_SELECT
            + _OWNERSHIP_PREDICATE
            + " AND b.id NOT IN (SELECT value FROM json_each(?))"
            + ("" if include_archived else _CANONICAL_UNARCHIVED)
            + f" ORDER BY {orders[order_by]} LIMIT ?",
            (principal_scope.principal_id, principal_scope.private_space_id, exclusions, limit),
        ).fetchall()
        return tuple(self._private_record(row, principal_scope) for row in rows)

    def _private_record(self, row, principal_scope: PrincipalScope) -> AgentSessionRecord:
        if self._ownership.get_owned(row["conversation_id"], principal_scope) is None:
            raise ResourceAuthorityError("Conversation ownership is unavailable.")
        return _session_from_row(row)


_CANONICAL_UNARCHIVED = """
 AND COALESCE((SELECT e.event_type = 'kernel.conversation.session.archived'
     AND e.source = 'kernel.conversation.runtime'
     AND json_type(e.payload_json, '$.archived') = 'true'
     AND json_type(e.payload_json, '$.schema_version') = 'integer'
     AND json_extract(e.payload_json, '$.schema_version') = 1
   FROM events e WHERE e.event_type IN (
     'kernel.conversation.session.archived', 'kernel.conversation.session.restored')
   AND json_extract(e.payload_json, '$.session_id') = b.id
   ORDER BY e.sequence DESC LIMIT 1), 0) = 0
"""

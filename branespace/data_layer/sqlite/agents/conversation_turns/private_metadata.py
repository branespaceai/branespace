"""Scoped metadata projection; ownership predicates precede row materialization."""

from __future__ import annotations

import json
import sqlite3

from branespace.data_layer.common.agent_custody.inputs.context_operations import (
    context_operation_parameters,
    summary_candidate_predicate,
)
from branespace.data_layer.common.agent_custody.turns.private_owner import (
    private_session_reader_implementations,
    private_session_readers_current,
    private_session_with_turn,
    private_terminal_notice,
    read_private_session,
)
from branespace.data_layer.common.agent_custody.turns.submission_sources import (
    read_first_submission_content,
)
from branespace.data_layer.common.transactions.phase import read_observed_record
from branespace.data_layer.sqlite.agents.conversation_turns.corpus_revision import (
    corpus_revision_watermarks,
)
from branespace.data_layer.sqlite.agents.conversation_turns.store import (
    _PRIVATE_SESSION_SELECT,
    SQLiteAgentSessionTurnStore,
    _session_from_row,
    _validate_limit,
)
from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryReader, history_snapshot
from branespace.data_layer.sqlite.substrate.events.store import event_from_row
from branespace.data_layer.sqlite.substrate.identity.ownership import SQLiteResourceOwnershipStore
from branespace.data_layer.sqlite.substrate.identity.store import SQLiteLocalIdentityStore
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionRecord,
    AgentSessionTurnValidationError,
    validate_uuid,
)
from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceOwnership
from branespace.kernel.domain.substrate.events import require_non_empty

_OWNERSHIP_PREDICATE = """
 AND own.principal_id = ? AND own.private_space_id = ?
"""


class SQLitePrivateConversationMetadataStore(SQLiteAgentSessionTurnStore):
    def __init__(
        self, connection: sqlite3.Connection, ownership: SQLiteResourceOwnershipStore
    ) -> None:
        super().__init__(connection, transactions=ownership._transactions)
        self._ownership = ownership

    def read_first_submission_content(self, principal_scope, *, conversation_ids, max_bytes):
        with history_snapshot(self._connection, transactions=self._ownership._transactions):
            return read_first_submission_content(
                dialect="sqlite",
                read=lambda statement, values: self._connection.execute(
                    statement, values
                ).fetchall(),
                event=event_from_row,
                history=SQLiteHistoryReader(self._connection, self._ownership._transactions),
                ownership=self._ownership,
                principal_scope=principal_scope,
                conversation_ids=conversation_ids,
                excluded=self._ownership.restored_exclusions(),
                max_bytes=max_bytes,
            )

    def read_context_operation_candidates(self, **values):
        parameters = context_operation_parameters(**values)
        summaries = parameters.pop("context_summaries")
        cursor = " AND sequence < :context_before" if parameters["context_before"] else ""
        rows = self._connection.execute(
            "SELECT sequence,id,event_type,actor_id,source,payload_json,created_at FROM events context_operation "
            "WHERE event_type='kernel.context.operation.started' "
            "AND json_extract(payload_json,'$.conversation_id')=:context_conversation "
            "AND json_extract(payload_json,'$.model_target.provider_id')=:context_provider "
            "AND json_extract(payload_json,'$.model_target.connection_id') IS :context_connection "
            "AND json_extract(payload_json,'$.model_target.model_id')=:context_model "
            "AND json_extract(payload_json,'$.model_target.revision')=:context_revision "
            "AND json_extract(payload_json,'$.compaction_provider_id')=:context_compactor "
            "AND json_extract(payload_json,'$.compaction_revision') IS :context_compaction_revision "
            "AND json_extract(payload_json,'$.profile_revision')=:selected_profile_revision"
            + (" AND " + summary_candidate_predicate("sqlite") if summaries else "")
            + cursor
            + " ORDER BY sequence DESC LIMIT :context_limit",
            parameters,
        ).fetchall()
        return tuple(event_from_row(row) for row in rows)

    def corpus_revision_watermarks(self, **values) -> tuple[int, int]:
        return corpus_revision_watermarks(self._connection, **values)

    def latest_metadata_events(self, conversation_id: str):
        rows = self._connection.execute(
            "WITH ranked AS (SELECT events.*, ROW_NUMBER() OVER (PARTITION BY "
            "CASE WHEN event_type = 'kernel.conversation.session.renamed' THEN 'title' ELSE 'archive' END "
            "ORDER BY sequence DESC) AS rank FROM events WHERE "
            "event_type IN ('kernel.conversation.session.renamed', "
            "'kernel.conversation.session.archived', 'kernel.conversation.session.restored') "
            "AND json_extract(payload_json, '$.session_id') = ?) SELECT * FROM ranked WHERE rank = 1",
            (validate_uuid("conversation_id", conversation_id),),
        ).fetchall()
        return tuple(event_from_row(row) for row in rows)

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

    get_private_session_for_turn = private_session_with_turn
    get_private_terminal_notice = private_terminal_notice

    def get_private_session(
        self,
        conversation_id: str,
        principal_scope: PrincipalScope,
        *,
        _queue_heads=None,
        _turn_id=None,
        _notice=None,
    ) -> AgentSessionRecord | None:
        if not private_session_readers_current(self, _PRIVATE_SESSION_READERS):
            return self._get_private_session(conversation_id, principal_scope)
        return read_observed_record(
            self,
            participant="conversations",
            key=("private_session", conversation_id, principal_scope),
            read=lambda: read_private_session(
                self,
                conversation_id,
                principal_scope,
                dialect="sqlite",
                selector=_PRIVATE_SESSION_SELECT,
                queue_heads=_queue_heads,
                turn_id=_turn_id,
                notice=_notice,
            ),
        )

    def _get_private_session(self, conversation_id, principal_scope):
        with history_snapshot(self._connection, transactions=self._ownership._transactions):
            self._ownership.require_private_scope(principal_scope)
            if conversation_id in self._ownership.restored_exclusions():
                return None
            row = self._connection.execute(
                _PRIVATE_SESSION_SELECT + _OWNERSHIP_PREDICATE + " AND b.id = ?",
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
        with history_snapshot(self._connection, transactions=self._ownership._transactions):
            self._ownership.require_private_scope(principal_scope)
            _validate_limit(limit)
            if type(include_archived) is not bool:
                raise AgentSessionTurnValidationError("include_archived is invalid.")
            orders = {
                "updated_desc": "visible.updated_at COLLATE BINARY DESC, visible.conversation_id COLLATE BINARY DESC",
                "created_asc": "visible.created_at COLLATE BINARY ASC, visible.conversation_id COLLATE BINARY ASC",
            }
            if not isinstance(order_by, str) or order_by not in orders:
                raise AgentSessionTurnValidationError("session order is invalid.")
            exclusions = json.dumps(tuple(sorted(self._ownership.restored_exclusions())))
            rows = self._connection.execute(
                "SELECT visible.* FROM ("
                + _PRIVATE_SESSION_SELECT
                + _OWNERSHIP_PREDICATE
                + " AND b.id NOT IN (SELECT value FROM json_each(?))"
                + ("" if include_archived else _CANONICAL_UNARCHIVED)
                + f") visible ORDER BY {orders[order_by]} LIMIT ?",
                (principal_scope.principal_id, principal_scope.private_space_id, exclusions, limit),
            ).fetchall()
            self._ownership._require_ownership_facts(
                tuple(self._ownership_record(row, principal_scope) for row in rows)
            )
            return tuple(self._session_record(row) for row in rows)

    def _private_record(self, row, principal_scope):
        self._ownership._require_ownership_fact(self._ownership_record(row, principal_scope))
        return self._session_record(row)

    @staticmethod
    def _ownership_record(row, principal_scope):
        return ResourceOwnership(
            resource_id=row["conversation_id"],
            principal_id=principal_scope.principal_id,
            private_space_id=principal_scope.private_space_id,
            ownership_relation_id=row["owner_relation_id"],
            source_event_id=row["owner_event_id"],
        )

    @staticmethod
    def _session_record(row):
        return _session_from_row(
            {
                key: row[key]
                for key in dict(row)
                if key not in {"owner_relation_id", "owner_event_id"}
            }
        )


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


_PRIVATE_SESSION_READERS = private_session_reader_implementations(
    SQLitePrivateConversationMetadataStore,
    SQLiteResourceOwnershipStore,
    SQLiteLocalIdentityStore,
)

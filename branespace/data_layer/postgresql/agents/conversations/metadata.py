"""Conversation metadata and direct-turn activity projections."""

from __future__ import annotations

from psycopg import Connection

from branespace.data_layer.common.agent_custody.inputs.context_operations import (
    context_operation_parameters,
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
from branespace.data_layer.postgresql.governance.identity.local_identity import (
    PostgreSQLLocalIdentityStore,
)
from branespace.data_layer.postgresql.governance.identity.resource_ownership import (
    PostgreSQLResourceOwnershipStore,
)
from branespace.data_layer.postgresql.runtime.exclusions import excluded_conversation_ids
from branespace.data_layer.postgresql.runtime.history import (
    PostgreSQLHistoryReader,
    history_snapshot,
)
from branespace.data_layer.postgresql.substrate.events import _event
from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionRecord,
    AgentSessionTurnValidationError,
    validate_session_title,
    validate_timestamp,
    validate_uuid,
)
from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceOwnership
from branespace.kernel.domain.substrate.events import require_non_empty

_SESSION_COLUMNS = """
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
    s.latest_event_sequence AS metadata_event_sequence"""
_SESSION_FROM = """
FROM branes AS b
JOIN conversation_agent_sessions AS s ON s.conversation_id = b.id"""
_SESSION_WHERE = """
WHERE b.brane_type = 'core.conversation'
"""

_SELECT = _SESSION_COLUMNS + _SESSION_FROM + _SESSION_WHERE
_PRIVATE_SELECT = (
    _SESSION_COLUMNS
    + ", own.ownership_relation_id AS owner_relation_id, own.source_event_id AS owner_event_id"
    + _SESSION_FROM
    + "\nJOIN resource_ownerships own ON own.resource_id = b.id"
    + _SESSION_WHERE
)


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

    def read_first_submission_content(self, principal_scope, *, conversation_ids, max_bytes):
        with history_snapshot(self._connection):
            return read_first_submission_content(
                dialect="postgresql",
                read=lambda statement, values: self._connection.execute(
                    statement, values
                ).fetchall(),
                event=_event,
                history=PostgreSQLHistoryReader(self._connection, self._transactions),
                ownership=self._ownership,
                principal_scope=principal_scope,
                conversation_ids=conversation_ids,
                excluded=excluded_conversation_ids(self._connection, self._transactions),
                max_bytes=max_bytes,
            )

    def read_context_operation_candidates(self, **values):
        parameters = context_operation_parameters(**values)
        summaries = parameters.pop("context_summaries")
        fields = (
            ("conversation_id", "context_conversation"),
            ("model_target.provider_id", "context_provider"),
            ("model_target.connection_id", "context_connection"),
            ("model_target.model_id", "context_model"),
            ("model_target.revision", "context_revision"),
            ("compaction_provider_id", "context_compactor"),
            ("compaction_revision", "context_compaction_revision"),
            ("profile_revision", "selected_profile_revision"),
        )
        predicates = ["event_type='kernel.context.operation.started'"]
        for path, name in fields:
            selector = "payload_json::jsonb #> '{" + path.replace(".", ",") + "}'"
            predicates.append(
                f"md5(COALESCE(({selector})::text,'null'))="
                f"md5(COALESCE(to_jsonb(%({name})s::text)::text,'null'))"
            )
            if parameters[name] is None:
                predicates.append(f"({selector} IS NULL OR jsonb_typeof({selector})='null')")
            else:
                scalar = "payload_json::jsonb #>> '{" + path.replace(".", ",") + "}'"
                predicates.append(
                    f"jsonb_typeof({selector})='string' AND ({scalar}) COLLATE \"C\"=%({name})s"
                )
        if parameters["context_before"] is not None:
            predicates.append("sequence < %(context_before)s")
        if summaries:
            from branespace.data_layer.common.agent_custody.inputs.context_operations import (
                summary_candidate_predicate,
            )

            predicates.append(summary_candidate_predicate("postgresql"))
        records = self._connection.execute(
            "SELECT sequence,id,event_type,actor_id,source,payload_json,created_at FROM events context_operation WHERE "
            + " AND ".join(predicates)
            + " ORDER BY sequence DESC LIMIT %(context_limit)s",
            parameters,
        ).fetchall()
        return tuple(_event(record) for record in records)

    def corpus_revision_watermarks(
        self, *, event_types, feedback_event_type, projection_job_type
    ) -> tuple[int, int]:
        from branespace.data_layer.common.agent_custody.context_currentness.corpus_revision import (
            read_watermarks,
        )

        return read_watermarks(
            self._connection,
            dialect="postgresql",
            event_types=event_types,
            feedback_event_type=feedback_event_type,
            projection_job_type=projection_job_type,
        )

    def latest_metadata_events(self, conversation_id: str):
        rows = self._connection.execute(
            "SELECT DISTINCT ON (CASE WHEN event_type = 'kernel.conversation.session.renamed' "
            "THEN 'title' ELSE 'archive' END) * FROM events WHERE "
            "event_type IN ('kernel.conversation.session.renamed', "
            "'kernel.conversation.session.archived', 'kernel.conversation.session.restored') "
            "AND payload_json::jsonb->>'session_id' COLLATE \"C\" = %s "
            "ORDER BY CASE WHEN event_type = 'kernel.conversation.session.renamed' "
            "THEN 'title' ELSE 'archive' END, sequence DESC",
            (validate_uuid("conversation_id", conversation_id),),
        ).fetchall()
        return tuple(_event(row) for row in rows)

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
                dialect="postgresql",
                selector=_PRIVATE_SELECT,
                queue_heads=_queue_heads,
                turn_id=_turn_id,
                notice=_notice,
            ),
        )

    def _get_private_session(self, conversation_id, principal_scope):
        with history_snapshot(self._connection):
            self._ownership.require_private_scope(principal_scope)
            if conversation_id in excluded_conversation_ids(self._connection, self._transactions):
                return None
            row = self._connection.execute(
                _PRIVATE_SELECT + _OWNERSHIP_PREDICATE + " AND b.id = %s",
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
        with history_snapshot(self._connection):
            self._ownership.require_private_scope(principal_scope)
            if type(limit) is not int or not 1 <= limit <= 101:
                raise AgentSessionTurnValidationError("session limit is invalid.")
            if type(include_archived) is not bool:
                raise AgentSessionTurnValidationError("include_archived is invalid.")
            excluded = excluded_conversation_ids(self._connection, self._transactions)
            orders = {
                "updated_desc": 'visible.updated_at COLLATE "C" DESC, visible.conversation_id COLLATE "C" DESC',
                "created_asc": 'visible.created_at COLLATE "C" ASC, visible.conversation_id COLLATE "C" ASC',
            }
            if not isinstance(order_by, str) or order_by not in orders:
                raise AgentSessionTurnValidationError("session order is invalid.")
            rows = self._connection.execute(
                "SELECT visible.* FROM ("
                + _PRIVATE_SELECT
                + _OWNERSHIP_PREDICATE
                + " AND b.id <> ALL(%s)"
                + ("" if include_archived else _CANONICAL_UNARCHIVED)
                + f") visible ORDER BY {orders[order_by]} LIMIT %s",
                (
                    principal_scope.principal_id,
                    principal_scope.private_space_id,
                    list(excluded),
                    limit,
                ),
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
        return _record(
            {
                key: row[key]
                for key in dict(row)
                if key not in {"owner_relation_id", "owner_event_id"}
            }
        )


_OWNERSHIP_PREDICATE = """
 AND own.principal_id = %s AND own.private_space_id = %s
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


_PRIVATE_SESSION_READERS = private_session_reader_implementations(
    PostgreSQLConversationMetadataStore,
    PostgreSQLResourceOwnershipStore,
    PostgreSQLLocalIdentityStore,
)

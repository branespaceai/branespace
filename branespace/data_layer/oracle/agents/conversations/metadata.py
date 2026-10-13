"""Oracle conversation metadata with canonical private ownership and history."""

import json

from branespace.data_layer.oracle.agents.conversations.queries import (
    CANONICAL_UNARCHIVED,
    MESSAGE_RELATIONS,
    OWNERSHIP,
    SELECT_SESSION,
)
from branespace.data_layer.oracle.database.statements import execute, row, rows
from branespace.data_layer.oracle.extensions.runtime import _type_key
from branespace.data_layer.oracle.runtime.exclusions import excluded_conversation_ids
from branespace.data_layer.oracle.substrate.events import _event
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionRecord,
    AgentSessionTurnValidationError,
    validate_session_title,
    validate_timestamp,
    validate_uuid,
)
from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceAuthorityError
from branespace.kernel.domain.substrate.events import require_non_empty


class OracleConversationMetadataStore:
    def __init__(self, connection, transactions, ownership):
        self._connection, self._transactions, self._ownership = connection, transactions, ownership

    def corpus_revision_watermarks(
        self, *, event_types, feedback_event_type, projection_job_type
    ) -> tuple[int, int]:
        values = {
            f"kind_{index}": require_non_empty("event_type", value)
            for index, value in enumerate(event_types)
        }
        predicate = (
            "event_type IN (" + ",".join(":" + name for name in values) + ")" if values else "1=0"
        )
        values |= {
            "feedback": require_non_empty("feedback_event_type", feedback_event_type),
            "job_type": require_non_empty("projection_job_type", projection_job_type),
        }
        values["job_type_key"] = _type_key(values["job_type"])
        result = row(
            self._connection,
            "SELECT (SELECT COALESCE(MAX(sequence),0) FROM events WHERE "
            + predicate
            + ") AS corpus_revision, "
            "(SELECT COALESCE(MAX(sequence),0) FROM events WHERE event_type=:feedback) "
            "AS feedback_revision, (SELECT COALESCE(MAX(e.sequence),0) FROM events e "
            "JOIN jobs j ON j.id=JSON_VALUE(e.payload_json, '$.job_id' "
            "RETURNING VARCHAR2(36) NULL ON ERROR) WHERE e.source='kernel.runtime' "
            "AND JSON_EXISTS(e.payload_json, '$?(@.job_id.type() == \"string\")') "
            "AND e.event_type IN ('kernel.job.created','kernel.job.state_changed') "
            "AND j.job_type_key=:job_type_key AND DBMS_LOB.COMPARE(j.job_type,:job_type)=0) "
            "AS projection_revision FROM dual",
            values,
            clob_parameters=("job_type",),
        )
        non_feedback = max(result["corpus_revision"], result["projection_revision"])
        return max(non_feedback, result["feedback_revision"]), non_feedback

    def latest_metadata_events(self, conversation_id: str):
        return tuple(
            _event(record)
            for record in rows(
                self._connection,
                "SELECT * FROM (SELECT e.*, ROW_NUMBER() OVER (PARTITION BY CASE "
                "WHEN event_type='kernel.conversation.session.renamed' THEN 'title' ELSE 'archive' "
                "END ORDER BY sequence DESC) AS field_position FROM events e "
                "WHERE event_type IN ('kernel.conversation.session.renamed', "
                "'kernel.conversation.session.archived','kernel.conversation.session.restored') "
                "AND JSON_EXISTS(payload_json, "
                "'$?(@.session_id.type() == \"string\" && @.session_id == $identity)' "
                'PASSING :conversation_id AS "identity")) WHERE field_position=1 ORDER BY sequence',
                {"conversation_id": validate_uuid("conversation_id", conversation_id)},
            )
        )

    def private_message_relation_ids(
        self, principal_scope: PrincipalScope, *, event_id: str, relation_type: str, limit: int
    ) -> tuple[str, ...]:
        _limit(limit)
        with self._transactions.coherent_read():
            values = self._private_values(principal_scope) | {
                "event_id": require_non_empty("event_id", event_id),
                "relation_type": require_non_empty("relation_type", relation_type),
                "limit": limit,
            }
            return tuple(
                record["id"]
                for record in rows(
                    self._connection,
                    MESSAGE_RELATIONS,
                    values,
                    clob_parameters=("excluded",),
                )
            )

    def insert_session_metadata(
        self, *, conversation_id, source_event_id, source_event_sequence, timestamp
    ) -> AgentSessionRecord:
        self._transactions.require_writable(self._connection)
        conversation_id = validate_uuid("conversation_id", conversation_id)
        values = {
            "conversation_id": conversation_id,
            "event_id": validate_uuid("source_event_id", source_event_id),
            "timestamp": validate_timestamp(timestamp),
            "sequence": _positive("source event sequence", source_event_sequence),
        }
        execute(
            self._connection,
            "INSERT INTO conversation_agent_sessions "
            "(conversation_id,revision,latest_event_id,latest_event_sequence,created_at,updated_at) "
            "VALUES (:conversation_id,1,:event_id,:sequence,:timestamp,:timestamp)",
            values,
        )
        return self._required(conversation_id)

    def update_session_metadata(
        self,
        *,
        conversation_id,
        expected_revision,
        title_override,
        archived,
        event_id,
        event_sequence,
        timestamp,
    ) -> AgentSessionRecord:
        self._transactions.require_writable(self._connection)
        conversation_id = validate_uuid("conversation_id", conversation_id)
        if type(archived) is not bool:
            raise AgentSessionTurnValidationError("session archived flag is invalid.")
        values = {
            "conversation_id": conversation_id,
            "expected_revision": _positive("session revision", expected_revision),
            "title": None if title_override is None else validate_session_title(title_override),
            "archived": int(archived),
            "event_id": validate_uuid("event_id", event_id),
            "sequence": _positive("event sequence", event_sequence),
            "timestamp": validate_timestamp(timestamp),
        }
        changed = execute(
            self._connection,
            "UPDATE conversation_agent_sessions SET title_override=:title,archived=:archived, "
            "revision=revision+1,latest_event_id=:event_id,latest_event_sequence=:sequence, "
            "updated_at=:timestamp WHERE conversation_id=:conversation_id AND revision=:expected_revision",
            values,
        )
        if changed != 1:
            raise AgentSessionTurnValidationError("session metadata revision is no longer current.")
        return self._required(conversation_id)

    def get_session(self, conversation_id: str) -> AgentSessionRecord | None:
        result = row(
            self._connection,
            SELECT_SESSION + " AND b.id=:conversation_id",
            {"conversation_id": validate_uuid("conversation_id", conversation_id)},
        )
        return None if result is None else _record(result)

    def list_sessions(self, *, limit: int, include_archived: bool = False):
        _list_arguments(limit, include_archived)
        return tuple(
            _record(record)
            for record in rows(
                self._connection,
                SELECT_SESSION
                + ("" if include_archived else " AND s.archived=0")
                + " ORDER BY updated_at COLLATE BINARY DESC, conversation_id COLLATE BINARY DESC "
                "FETCH FIRST :limit ROWS ONLY",
                {"limit": limit},
            )
        )

    def get_private_session(self, conversation_id: str, principal_scope: PrincipalScope):
        conversation_id = validate_uuid("conversation_id", conversation_id)
        with self._transactions.coherent_read():
            values = self._private_values(principal_scope) | {"conversation_id": conversation_id}
            result = row(
                self._connection,
                SELECT_SESSION + OWNERSHIP + " AND b.id=:conversation_id",
                values,
                clob_parameters=("excluded",),
            )
            return None if result is None else self._private_record(result, principal_scope)

    def list_private_sessions(
        self,
        principal_scope: PrincipalScope,
        *,
        limit,
        include_archived=False,
        order_by="updated_desc",
    ):
        _list_arguments(limit, include_archived)
        orders = {
            "updated_desc": "updated_at COLLATE BINARY DESC, conversation_id COLLATE BINARY DESC",
            "created_asc": "b.created_at COLLATE BINARY, b.id COLLATE BINARY",
        }
        if type(order_by) is not str or order_by not in orders:
            raise AgentSessionTurnValidationError("session order is invalid.")
        with self._transactions.coherent_read():
            values = self._private_values(principal_scope) | {"limit": limit}
            records = rows(
                self._connection,
                SELECT_SESSION
                + OWNERSHIP
                + ("" if include_archived else CANONICAL_UNARCHIVED)
                + f" ORDER BY {orders[order_by]} FETCH FIRST :limit ROWS ONLY",
                values,
                clob_parameters=("excluded",),
            )
            return tuple(self._private_record(record, principal_scope) for record in records)

    def _private_values(self, principal_scope):
        self._ownership.require_private_scope(principal_scope)
        return {
            "principal_id": principal_scope.principal_id,
            "space_id": principal_scope.private_space_id,
            "excluded": json.dumps(excluded_conversation_ids(self._connection, self._transactions)),
        }

    def _private_record(self, record, principal_scope):
        if self._ownership.get_owned(record["conversation_id"], principal_scope) is None:
            raise ResourceAuthorityError("Conversation ownership is unavailable.")
        return _record(record)

    def _required(self, conversation_id):
        result = self.get_session(conversation_id)
        if result is None:
            raise AgentSessionTurnValidationError("conversation metadata was not persisted.")
        return result


def _record(record):
    # Oracle's NUMBER projection must retain the closed boolean domain.
    if type(record["archived"]) is not int or record["archived"] not in (0, 1):
        raise AgentSessionTurnValidationError("session archived flag is invalid.")
    return AgentSessionRecord(**(record | {"archived": bool(record["archived"])}))


def _positive(name, value):
    if type(value) is not int or value < 1:
        raise AgentSessionTurnValidationError(f"{name} is invalid.")
    return value


def _limit(value):
    if type(value) is not int or not 1 <= value <= 101:
        raise AgentSessionTurnValidationError("session limit is invalid.")


def _list_arguments(limit, include_archived):
    _limit(limit)
    if type(include_archived) is not bool:
        raise AgentSessionTurnValidationError("include_archived is invalid.")

"""MySQL conversation metadata with canonical private ownership and history."""

import json

from branespace.data_layer.agent_custody.inputs.context_operations import (
    context_operation_parameters,
)
from branespace.data_layer.agent_custody.turns.submission_sources import (
    read_first_submission_content,
)
from branespace.data_layer.mysql.agents.conversations.queries import (
    CANONICAL_UNARCHIVED,
    MESSAGE_RELATIONS,
    OWNERSHIP,
    SELECT_PRIVATE_SESSION,
    SELECT_SESSION,
)
from branespace.data_layer.mysql.database.statements import execute, row, rows
from branespace.data_layer.mysql.extensions.runtime import _type_key
from branespace.data_layer.mysql.runtime.exclusions import excluded_conversation_ids
from branespace.data_layer.mysql.runtime.history import MySQLHistoryReader
from branespace.data_layer.mysql.substrate.events import _event
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionRecord,
    AgentSessionTurnValidationError,
    validate_session_title,
    validate_timestamp,
    validate_uuid,
)
from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceOwnership
from branespace.kernel.domain.substrate.events import require_non_empty


class MySQLConversationMetadataStore:
    def __init__(self, connection, transactions, ownership):
        self._connection, self._transactions, self._ownership = connection, transactions, ownership

    def read_first_submission_content(self, principal_scope, *, conversation_ids, max_bytes):
        with self._transactions.coherent_read():
            return read_first_submission_content(
                dialect="mysql",
                read=lambda statement, values: rows(self._connection, statement, values),
                event=_event,
                history=MySQLHistoryReader(self._connection, self._transactions),
                ownership=self._ownership,
                principal_scope=principal_scope,
                conversation_ids=conversation_ids,
                excluded=excluded_conversation_ids(self._connection, self._transactions),
                max_bytes=max_bytes,
            )

    def read_context_operation_candidates(self, **values):
        parameters = context_operation_parameters(**values)
        fields = (
            ("conversation_id", "context_conversation"),
            ("model_target.provider_id", "context_provider"),
            ("model_target.connection_id", "context_connection"),
            ("model_target.model_id", "context_model"),
            ("model_target.revision", "context_revision"),
            ("compaction_provider_id", "context_compactor"),
            ("compaction_revision", "context_compaction_revision"),
            ("profile_revision", "context_profile"),
        )
        framed = [
            f"CASE WHEN %({name})s IS NULL THEN 'N' "
            f"ELSE CONCAT('S',OCTET_LENGTH(%({name})s),':',%({name})s) END"
            for _, name in fields
        ]
        predicates = [
            "event_type='kernel.context.operation.started'",
            "context_operation_key=UNHEX(SHA2(CONCAT(" + ",".join(framed) + "),256))",
        ]
        for path, name in fields:
            value = f"JSON_EXTRACT(payload_json,'$.{path}')"
            kind = f"(JSON_TYPE({value}) COLLATE utf8mb4_0900_bin)"
            if parameters[name] is None:
                predicates.append(f"({value} IS NULL OR {kind}='NULL')")
            else:
                predicates.append(
                    f"{kind}='STRING' AND BINARY JSON_UNQUOTE({value})=BINARY %({name})s"
                )
        if parameters["context_before"] is not None:
            predicates.append("sequence < %(context_before)s")
        records = rows(
            self._connection,
            "SELECT sequence,id,event_type,actor_id,source,payload_json,created_at FROM events WHERE "
            + " AND ".join(predicates)
            + " ORDER BY sequence DESC LIMIT %(context_limit)s",
            parameters,
        )
        return tuple(_event(record) for record in records)

    def corpus_revision_watermarks(
        self, *, event_types, feedback_event_type, projection_job_type
    ) -> tuple[int, int]:
        values = {
            f"kind_{index}": require_non_empty("event_type", value)
            for index, value in enumerate(event_types)
        }
        predicate = (
            "event_type IN (" + ",".join("%(" + name + ")s" for name in values) + ")"
            if values
            else "1=0"
        )
        values |= {
            "feedback": require_non_empty("feedback_event_type", feedback_event_type),
            "job_type": require_non_empty("projection_job_type", projection_job_type),
        }
        values["job_type_key"] = _type_key(values["job_type"])
        result = row(
            self._connection,
            (
                f"SELECT (SELECT COALESCE(MAX(sequence),0) FROM events WHERE "
                f"{predicate}"
                f") AS corpus_revision, (SELECT COALESCE(MAX(sequence),0) FROM events WHERE "
                f"event_type=%(feedback)s) AS feedback_revision, (SELECT "
                f"COALESCE(MAX(e.sequence),0) FROM events e JOIN jobs j ON j.id=(CASE WHEN "
                f"CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, "
                f"'$.job_id')) COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') "
                f"THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.job_id')) COLLATE "
                f"utf8mb4_0900_bin) END)<=36 THEN CASE WHEN "
                f"(JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.job_id')) COLLATE "
                f"utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN "
                f"(JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.job_id')) COLLATE "
                f"utf8mb4_0900_bin) END END) WHERE e.source='kernel.runtime' AND ((CASE "
                f"(JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.job_id')) COLLATE "
                f"utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN "
                f"'number' WHEN 'DECIMAL' THEN 'number' ELSE "
                f"LOWER((JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.job_id')) COLLATE "
                f"utf8mb4_0900_bin)) END)='string') AND e.event_type IN "
                f"('kernel.job.created','kernel.job.state_changed') AND "
                f"j.job_type_key=%(job_type_key)s AND STRCMP(j.job_type,%(job_type)s)=0) AS "
                f"projection_revision FROM dual"
            ),
            values,
        )
        non_feedback = max(result["corpus_revision"], result["projection_revision"])
        return max(non_feedback, result["feedback_revision"]), non_feedback

    def latest_metadata_events(self, conversation_id: str):
        return tuple(
            _event(record)
            for record in rows(
                self._connection,
                (
                    "SELECT * FROM (SELECT e.*, ROW_NUMBER() OVER (PARTITION BY CASE WHEN "
                    "event_type='kernel.conversation.session.renamed' THEN 'title' ELSE "
                    "'archive' END ORDER BY sequence DESC) AS field_position FROM events e "
                    "WHERE event_type IN ('kernel.conversation.session.renamed', "
                    "'kernel.conversation.session.archived','kernel.conversation.session.re"
                    "stored') AND ((CASE (JSON_TYPE(JSON_EXTRACT(payload_json, "
                    "'$.session_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN "
                    "'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' "
                    "ELSE LOWER((JSON_TYPE(JSON_EXTRACT(payload_json, '$.session_id')) "
                    "COLLATE utf8mb4_0900_bin)) END)='string' AND "
                    "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.session_id')) COLLATE "
                    "utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = %(conversation_id)s)) "
                    "AS latest_fields WHERE field_position=1 ORDER BY sequence"
                ),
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
            (
                "INSERT INTO conversation_agent_sessions (conversation_id,revision,latest_event"
                "_id,latest_event_sequence,created_at,updated_at) VALUES "
                "(%(conversation_id)s,1,%(event_id)s,%(sequence)s,%(timestamp)s,%(timestamp)s)"
            ),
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
            (
                "UPDATE conversation_agent_sessions SET title_override=%(title)s,archived=%(arc"
                "hived)s, revision=revision+1,latest_event_id=%(event_id)s,latest_event_sequenc"
                "e=%(sequence)s, updated_at=%(timestamp)s WHERE "
                "conversation_id=%(conversation_id)s AND revision=%(expected_revision)s"
            ),
            values,
        )
        if changed != 1:
            raise AgentSessionTurnValidationError("session metadata revision is no longer current.")
        return self._required(conversation_id)

    def get_session(self, conversation_id: str) -> AgentSessionRecord | None:
        result = row(
            self._connection,
            f"{SELECT_SESSION} AND b.id=%(conversation_id)s",
            {"conversation_id": validate_uuid("conversation_id", conversation_id)},
        )
        return None if result is None else _record(result)

    def list_sessions(self, *, limit: int, include_archived: bool = False):
        _list_arguments(limit, include_archived)
        return tuple(
            _record(record)
            for record in rows(
                self._connection,
                (
                    f"{SELECT_SESSION}"
                    f"{('' if include_archived else ' AND s.archived=0')}"
                    f" ORDER BY updated_at COLLATE utf8mb4_0900_bin DESC, conversation_id "
                    f"COLLATE utf8mb4_0900_bin DESC LIMIT %(limit)s"
                ),
                {"limit": limit},
            )
        )

    def get_private_session(self, conversation_id: str, principal_scope: PrincipalScope):
        conversation_id = validate_uuid("conversation_id", conversation_id)
        with self._transactions.coherent_read():
            values = self._private_values(principal_scope) | {"conversation_id": conversation_id}
            result = row(
                self._connection,
                f"{SELECT_PRIVATE_SESSION}{OWNERSHIP} AND b.id=%(conversation_id)s",
                values,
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
            "updated_desc": (
                "visible.updated_at COLLATE utf8mb4_0900_bin DESC, "
                "visible.conversation_id COLLATE utf8mb4_0900_bin DESC"
            ),
            "created_asc": (
                "visible.created_at COLLATE utf8mb4_0900_bin, "
                "visible.conversation_id COLLATE utf8mb4_0900_bin"
            ),
        }
        if type(order_by) is not str or order_by not in orders:
            raise AgentSessionTurnValidationError("session order is invalid.")
        with self._transactions.coherent_read():
            values = self._private_values(principal_scope) | {"limit": limit}
            records = rows(
                self._connection,
                (
                    f"SELECT visible.* FROM ({SELECT_PRIVATE_SESSION}"
                    f"{OWNERSHIP}"
                    f"{('' if include_archived else CANONICAL_UNARCHIVED)}"
                    f") visible ORDER BY "
                    f"{orders[order_by]}"
                    f" LIMIT %(limit)s"
                ),
                values,
            )
            self._ownership._require_ownership_facts(
                tuple(self._ownership_record(record, principal_scope) for record in records)
            )
            return tuple(self._session_record(record) for record in records)

    def _private_values(self, principal_scope):
        self._ownership.require_private_scope(principal_scope)
        return {
            "principal_id": principal_scope.principal_id,
            "space_id": principal_scope.private_space_id,
            "excluded": json.dumps(excluded_conversation_ids(self._connection, self._transactions)),
        }

    def _private_record(self, record, principal_scope):
        self._ownership._require_ownership_fact(self._ownership_record(record, principal_scope))
        return self._session_record(record)

    @staticmethod
    def _ownership_record(record, principal_scope):
        return ResourceOwnership(
            resource_id=record["conversation_id"],
            principal_id=principal_scope.principal_id,
            private_space_id=principal_scope.private_space_id,
            ownership_relation_id=record["owner_relation_id"],
            source_event_id=record["owner_event_id"],
        )

    @staticmethod
    def _session_record(record):
        return _record(
            {
                key: record[key]
                for key in dict(record)
                if key not in {"owner_relation_id", "owner_event_id"}
            }
        )

    def _required(self, conversation_id):
        result = self.get_session(conversation_id)
        if result is None:
            raise AgentSessionTurnValidationError("conversation metadata was not persisted.")
        return result


def _record(record):
    # MySQL's NUMBER projection must retain the closed boolean domain.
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

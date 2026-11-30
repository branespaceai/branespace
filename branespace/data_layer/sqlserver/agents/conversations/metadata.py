"""SQLServer conversation metadata with canonical private ownership and history."""

import json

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
from branespace.data_layer.sqlserver.agents.conversations.queries import (
    CANONICAL_UNARCHIVED,
    MESSAGE_RELATIONS,
    OWNERSHIP,
    SELECT_PRIVATE_SESSION,
    SELECT_SESSION,
)
from branespace.data_layer.sqlserver.database.statements import execute, row, rows
from branespace.data_layer.sqlserver.governance.identity.local_identity import (
    SQLServerLocalIdentityStore,
)
from branespace.data_layer.sqlserver.governance.identity.ownership import (
    SQLServerResourceOwnershipStore,
)
from branespace.data_layer.sqlserver.runtime.exclusions import excluded_conversation_ids
from branespace.data_layer.sqlserver.runtime.history import SQLServerHistoryReader
from branespace.data_layer.sqlserver.substrate.events import _event
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionRecord,
    AgentSessionTurnValidationError,
    validate_session_title,
    validate_timestamp,
    validate_uuid,
)
from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceOwnership
from branespace.kernel.domain.substrate.events import require_non_empty


class SQLServerConversationMetadataStore:
    def __init__(self, connection, transactions, ownership):
        self._connection, self._transactions, self._ownership = connection, transactions, ownership

    def read_first_submission_content(self, principal_scope, *, conversation_ids, max_bytes):
        with self._transactions.coherent_read():
            return read_first_submission_content(
                dialect="sqlserver",
                read=lambda statement, values: rows(self._connection, statement, values),
                event=_event,
                history=SQLServerHistoryReader(self._connection, self._transactions),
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
        predicates = [
            "event_type='kernel.context.operation.started'",
            "context_operation_key=[__core__].core_context_operation_coordinate("
            + ",".join("%(" + name + ")s" for _, name in fields)
            + ")",
        ]
        for path, name in fields:
            parent, _, field = path.rpartition(".")
            parent = "$." + parent if parent else "$"
            kind = f"[__core__].core_json_type(payload_json,N'{parent}',N'{field}')"
            if parameters[name] is None:
                predicates.append(f"({kind} IS NULL OR {kind}=0)")
            else:
                scalar = f"[__core__].core_json_scalar(payload_json,N'{parent}',N'{field}',N'1')"
                predicates.append(
                    f"{kind}=1 AND CONVERT(varbinary(max),{scalar})=CONVERT(varbinary(max),%({name})s)"
                )
        if parameters["context_before"] is not None:
            predicates.append("sequence < %(context_before)s")
        if summaries:
            from branespace.data_layer.common.agent_custody.inputs.context_operations import (
                summary_candidate_predicate,
            )

            predicates.append(summary_candidate_predicate("sqlserver"))
        records = rows(
            self._connection,
            "SELECT TOP (%(context_limit)s) sequence,id,event_type,actor_id,source,payload_json,created_at "
            "FROM events context_operation WHERE "
            + " AND ".join(predicates)
            + " ORDER BY sequence DESC",
            parameters,
        )
        return tuple(_event(record) for record in records)

    def corpus_revision_watermarks(
        self, *, event_types, feedback_event_type, projection_job_type
    ) -> tuple[int, int]:
        from branespace.data_layer.common.agent_custody.context_currentness.corpus_revision import (
            read_watermarks,
        )

        return read_watermarks(
            self._connection,
            dialect="sqlserver",
            event_types=event_types,
            feedback_event_type=feedback_event_type,
            projection_job_type=projection_job_type,
        )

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
                    "stored') AND ((CASE [__core__].core_json_type(payload_json,N'$',N'sess"
                    "ion_id') WHEN 0 THEN 'null' WHEN 1 THEN 'string' WHEN 2 THEN 'number' "
                    "WHEN 3 THEN 'boolean' WHEN 4 THEN 'array' WHEN 5 THEN 'object' "
                    "END)='string' AND CONVERT(varbinary(max),([__core__].core_json_scalar("
                    "payload_json,N'$',N'session_id',N'1') COLLATE "
                    "Latin1_General_100_BIN2_UTF8))=CONVERT(varbinary(max),%(conversation_i"
                    "d)s))) AS derived_0 WHERE field_position=1 ORDER BY sequence"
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
                    f" ORDER BY updated_at COLLATE Latin1_General_100_BIN2_UTF8 DESC, "
                    f"conversation_id COLLATE Latin1_General_100_BIN2_UTF8 DESC OFFSET 0 ROWS "
                    f"FETCH NEXT %(limit)s ROWS ONLY"
                ),
                {"limit": limit},
            )
        )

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
    ):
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
                dialect="sqlserver",
                selector=SELECT_PRIVATE_SESSION,
                queue_heads=_queue_heads,
                turn_id=_turn_id,
                notice=_notice,
            ),
        )

    def _get_private_session(self, conversation_id, principal_scope):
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
            ("updated_desc"): (
                "visible.updated_at COLLATE Latin1_General_100_BIN2_UTF8 DESC, visible.conversation_id COLLATE "
                "Latin1_General_100_BIN2_UTF8 DESC"
            ),
            ("created_asc"): (
                "visible.created_at COLLATE Latin1_General_100_BIN2_UTF8, visible.conversation_id COLLATE "
                "Latin1_General_100_BIN2_UTF8"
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
                    f" OFFSET 0 ROWS FETCH NEXT %(limit)s ROWS ONLY"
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
    # SQLServer's NUMBER projection must retain the closed boolean domain.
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


_PRIVATE_SESSION_READERS = private_session_reader_implementations(
    SQLServerConversationMetadataStore,
    SQLServerResourceOwnershipStore,
    SQLServerLocalIdentityStore,
)

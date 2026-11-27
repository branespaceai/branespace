from __future__ import annotations

from branespace.data_layer.common.tool_results.content import deletion_result_inventory
from branespace.data_layer.sqlserver.agents.conversations.intake import SQLServerDirectIntakeGuard
from branespace.data_layer.sqlserver.agents.inputs.managed import SQLServerPendingInputStore
from branespace.data_layer.sqlserver.database.event_queries import identity_match
from branespace.data_layer.sqlserver.database.records import insert
from branespace.data_layer.sqlserver.database.snapshots import authority_snapshot
from branespace.data_layer.sqlserver.database.statements import (
    execute as native_execute,
)
from branespace.data_layer.sqlserver.database.statements import execute_many
from branespace.data_layer.sqlserver.database.statements import (
    row as native_row,
)
from branespace.data_layer.sqlserver.database.statements import (
    rows as native_rows,
)
from branespace.data_layer.sqlserver.runtime.exclusions import cleanup_cutoff
from branespace.data_layer.sqlserver.substrate.events import SQLServerEventStore, _event
from branespace.kernel.domain.agents.sessions.deletion import (
    TURN_DELETION_EVENT_TYPES,
    AgentSessionDeletionProjection,
    ConversationDeletion,
    PendingAgentSessionContentDeletion,
    pending_input_content_inventory,
    require_deletion_intake_facts,
    require_deletion_provenance,
    require_terminal_turn_facts,
)
from branespace.kernel.domain.agents.sessions.deletion import (
    ConversationDeletionError as AgentSessionDeletionProjectionError,
)
from branespace.kernel.domain.agents.sessions.deletion import (
    ConversationDeletionNotFound as AgentSessionDeletionProjectionNotFound,
)
from branespace.kernel.domain.agents.sessions.session_turns import validate_uuid
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.substrate.objects import ObjectId


class SQLServerAgentSessionDeletionStore:
    """Owns physical projection removal and resumable local-object cleanup."""

    def __init__(self, connection, transactions) -> None:
        self._connection = connection
        self._transactions = transactions

    def get_owned(self, conversation_id, principal_scope):
        with authority_snapshot(self._connection, self._transactions):
            row = native_row(
                self._connection,
                (
                    "SELECT * FROM private_conversation_deletions WHERE conversation_id = "
                    "%(1)s AND principal_id = %(2)s AND private_space_id = %(3)s"
                ),
                (conversation_id, principal_scope.principal_id, principal_scope.private_space_id),
            )
            if row is None:
                return None
            record = ConversationDeletion(**dict(row))
            events = SQLServerEventStore(self._connection, self._transactions)
            deletion_event = events.get_event(record.deletion_event_id)
            require_deletion_provenance(
                record,
                creation=events.get_event(record.conversation_event_id),
                ownership=events.get_event(record.ownership_event_id),
                deletion=deletion_event,
            )
            if deletion_event.sequence <= cleanup_cutoff(self._connection, self._transactions):
                return None
            return record

    def record(self, deletion, *, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        events = SQLServerEventStore(self._connection, self._transactions)
        require_deletion_provenance(
            deletion,
            creation=events.get_event(deletion.conversation_event_id),
            ownership=events.get_event(deletion.ownership_event_id),
            deletion=events.get_event(deletion.deletion_event_id),
        )
        insert(
            self._connection,
            "private_conversation_deletions",
            {
                field: getattr(deletion, field)
                for field in ConversationDeletion.__dataclass_fields__
            },
        )

    def terminal_turn_facts(self, conversation_id, *, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        self._require_intake_facts(conversation_id, scope=scope)
        rows = native_rows(
            self._connection,
            "SELECT * FROM conversation_agent_turns WHERE conversation_id = %(1)s",
            (conversation_id,),
        )
        events = tuple(
            _event(record)
            for record in native_rows(
                self._connection,
                "SELECT * FROM events WHERE "
                + identity_match("conversation_id")
                + " AND event_type IN ("
                + ",".join(f"%(kind{str(i)})s" for i in range(len(TURN_DELETION_EVENT_TYPES)))
                + ") ORDER BY sequence",
                {"conversation_id": conversation_id}
                | {f"kind{i}": kind for i, kind in enumerate(TURN_DELETION_EVENT_TYPES)},
            )
        )
        return require_terminal_turn_facts(conversation_id, rows, events)

    def delete_archived_session(
        self, *, session_id: str, deletion_event_id: str, timestamp: str, scope
    ) -> AgentSessionDeletionProjection:
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        with self._transactions.savepoint():
            session_id = validate_uuid("session_id", session_id)
            deletion_event_id = validate_uuid("deletion_event_id", deletion_event_id)
            session = native_row(
                self._connection,
                (
                    "             SELECT archived             FROM conversation_agent_sessions "
                    "            WHERE conversation_id = %(1)s             "
                ),
                (session_id,),
            )
            if session is None:
                raise AgentSessionDeletionProjectionNotFound("agent session was not found.")
            archive_row = native_row(
                self._connection,
                (
                    f"SELECT * FROM events WHERE event_type IN "
                    f"('kernel.conversation.session.archived','kernel.conversation.session.resto"
                    f"red') AND "
                    f"{identity_match('session_id')}"
                    f" ORDER BY sequence DESC OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY"
                ),
                {"session_id": session_id},
            )
            archive = None if archive_row is None else _event(archive_row)
            if (
                archive is None
                or archive.source != "kernel.conversation.runtime"
                or archive.event_type != "kernel.conversation.session.archived"
                or (archive.payload.get("archived") is not True)
            ):
                raise AgentSessionDeletionProjectionError(
                    "Canonical archive authority is unavailable."
                )
            if not bool(session["archived"]):
                raise AgentSessionDeletionProjectionError(
                    "agent session must be archived before permanent deletion."
                )
            turns = native_rows(
                self._connection,
                (
                    "             SELECT                 turn_id,                 "
                    "submitted_message_id,                 submitted_content_object_id,        "
                    "         output_message_id,                 output_content_object_id,     "
                    "            state             FROM conversation_agent_turns             "
                    "WHERE conversation_id = %(1)s             ORDER BY "
                    "accepted_event_sequence             "
                ),
                (session_id,),
            )
            if any(
                row["state"] in {"queued", "running", "cancellation_requested"} for row in turns
            ):
                raise AgentSessionDeletionProjectionError(
                    "agent session has an active turn and cannot be permanently deleted."
                )
            turn_ids = tuple(row["turn_id"] for row in turns)
            message_ids = tuple(
                message_id
                for row in turns
                for message_id in (row["submitted_message_id"], row["output_message_id"])
                if message_id is not None
            )
            content_object_ids = tuple(
                dict.fromkeys(
                    object_id
                    for row in turns
                    for object_id in (
                        row["submitted_content_object_id"],
                        row["output_content_object_id"],
                    )
                    if object_id is not None
                )
            )
            input_ids = tuple(
                record["input_id"]
                for record in native_rows(
                    self._connection,
                    "SELECT input_id FROM conversation_pending_inputs WHERE session_id=%(session_id)s",
                    {"session_id": session_id},
                )
            )
            input_objects = self._pending_content_inventory(session_id, scope=scope)
            content_object_ids = tuple(dict.fromkeys((*content_object_ids, *input_objects)))
            result_ids, result_objects = self._tool_result_inventory(session_id)
            owned_brane_ids = (session_id, *turn_ids, *message_ids, *input_ids, *result_ids)
            relation_ids = self._relations_touching_branes(owned_brane_ids)
            self._executemany(
                (
                    "INSERT INTO conversation_agent_session_content_deletions "
                    "(session_id,content_object_id,deletion_event_id,created_at) SELECT "
                    "%(1)s,%(2)s,%(3)s,%(4)s  WHERE NOT EXISTS (SELECT 1 FROM "
                    "conversation_agent_session_content_deletions WHERE session_id=%(5)s AND "
                    "content_object_id=%(6)s)"
                ),
                (
                    (session_id, object_id, deletion_event_id, timestamp, session_id, object_id)
                    for object_id in content_object_ids
                ),
            )
            native_execute(
                self._connection,
                "DELETE FROM conversation_routing_attempts WHERE conversation_id = %(1)s",
                (session_id,),
            )
            native_execute(
                self._connection,
                "DELETE FROM managed_pending_input_origins WHERE session_id = %(1)s",
                (session_id,),
            )
            native_execute(
                self._connection,
                "DELETE FROM conversation_pending_inputs WHERE session_id = %(1)s",
                (session_id,),
            )
            native_execute(
                self._connection,
                "DELETE FROM conversation_input_controls WHERE session_id = %(1)s",
                (session_id,),
            )
            native_execute(
                self._connection,
                "DELETE FROM conversation_agent_turns WHERE conversation_id = %(1)s",
                (session_id,),
            )
            native_execute(
                self._connection,
                "DELETE FROM conversation_agent_sessions WHERE conversation_id = %(1)s",
                (session_id,),
            )
            self._executemany(
                "DELETE FROM resource_ownerships WHERE resource_id = %(1)s",
                ((brane_id,) for brane_id in owned_brane_ids),
            )
            self._executemany(
                "DELETE FROM relations WHERE id = %(1)s",
                ((relation_id,) for relation_id in relation_ids),
            )
            self._executemany(
                "DELETE FROM structured_content_references WHERE brane_id = %(1)s",
                (
                    (brane_id,)
                    for brane_id in (*result_ids, *input_ids, *message_ids, *turn_ids, session_id)
                ),
            )
            self._executemany(
                "DELETE FROM branes WHERE id = %(1)s",
                (
                    (brane_id,)
                    for brane_id in (*result_ids, *input_ids, *message_ids, *turn_ids, session_id)
                ),
            )
            return AgentSessionDeletionProjection(
                session_id=session_id,
                turn_count=len(turn_ids),
                message_count=len(message_ids),
                content_object_count=len(set(content_object_ids) | result_objects),
            )

    def pending_cleanup_authorities(self, *, scope, limit=100):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        if type(limit) is not int or not 1 <= limit <= 100:
            raise AgentSessionDeletionProjectionError("Content cleanup limit is invalid.")
        rows = native_rows(
            self._connection,
            (
                "SELECT d.conversation_id, d.principal_id, d.private_space_id FROM "
                "private_conversation_deletions d JOIN events e ON e.id=d.deletion_event_id "
                "WHERE e.sequence > %(1)s AND EXISTS (SELECT 1 FROM "
                "conversation_agent_session_content_deletions c WHERE c.session_id = "
                "d.conversation_id) ORDER BY d.conversation_id OFFSET 0 ROWS FETCH NEXT %(2)s "
                "ROWS ONLY"
            ),
            (cleanup_cutoff(self._connection, self._transactions), limit),
        )
        return tuple(
            self.get_owned(
                row["conversation_id"],
                PrincipalScope(row["principal_id"], row["private_space_id"]),
            )
            for row in rows
        )

    def pending_cleanup_count(self, *, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        return int(
            native_row(
                self._connection,
                (
                    "SELECT COUNT(*) AS count FROM conversation_agent_session_content_deletions"
                    " c JOIN events e ON e.id=c.deletion_event_id WHERE e.sequence > %(1)s"
                ),
                (cleanup_cutoff(self._connection, self._transactions),),
            )["count"]
        )

    def list_pending_content_deletions(self, *, session_id=None, principal_scope, limit=100):
        if type(limit) is not int or not 1 <= limit <= 100:
            raise AgentSessionDeletionProjectionError("Content cleanup limit is invalid.")
        with authority_snapshot(self._connection, self._transactions):
            records = native_rows(
                self._connection,
                (
                    "SELECT c.session_id,c.content_object_id FROM "
                    "conversation_agent_session_content_deletions c JOIN "
                    "private_conversation_deletions d ON d.conversation_id=c.session_id AND "
                    "d.deletion_event_id=c.deletion_event_id JOIN events e ON "
                    "e.id=d.deletion_event_id WHERE e.sequence>%(cutoff)s AND "
                    "d.principal_id=%(principal_id)s AND d.private_space_id=%(private_space_id)"
                    "s AND (%(session_id)s IS NULL OR c.session_id=%(session_id)s) ORDER BY "
                    "c.created_at,c.session_id,c.content_object_id OFFSET 0 ROWS FETCH NEXT "
                    "%(limit)s ROWS ONLY"
                ),
                {
                    "cutoff": cleanup_cutoff(self._connection, self._transactions),
                    "principal_id": principal_scope.principal_id,
                    "private_space_id": principal_scope.private_space_id,
                    "session_id": session_id,
                    "limit": limit,
                },
            )
            return tuple(PendingAgentSessionContentDeletion(**record) for record in records)

    def pending_content_deletion_count(self, *, session_id=None, principal_scope):
        with authority_snapshot(self._connection, self._transactions):
            record = native_row(
                self._connection,
                (
                    "SELECT COUNT(*) AS count FROM conversation_agent_session_content_deletions"
                    " c JOIN private_conversation_deletions d ON "
                    "d.conversation_id=c.session_id JOIN events e ON e.id=d.deletion_event_id "
                    "WHERE e.sequence>%(cutoff)s AND d.principal_id=%(principal_id)s AND "
                    "d.private_space_id=%(private_space_id)s AND (%(session_id)s IS NULL OR "
                    "c.session_id=%(session_id)s)"
                ),
                {
                    "cutoff": cleanup_cutoff(self._connection, self._transactions),
                    "principal_id": principal_scope.principal_id,
                    "private_space_id": principal_scope.private_space_id,
                    "session_id": session_id,
                },
            )
            return int(record["count"])

    def require_cleanup_candidate(self, session_id, content_object_id, *, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        self._require_current_cleanup(session_id)
        found = native_row(
            self._connection,
            (
                f"SELECT TOP (1) 1 AS found FROM events WHERE sequence<(SELECT e.sequence FROM "
                f"events e JOIN private_conversation_deletions d ON d.deletion_event_id=e.id "
                f"WHERE d.conversation_id=%(session_id)s) AND "
                f"((source='kernel.conversation.runtime' AND "
                f"{identity_match('conversation_id', 'session_id')}"
                f" AND ((event_type='kernel.conversation.turn.accepted' AND "
                f"{identity_match('submitted_content_object_id', 'object_id')}"
                f") OR (event_type='kernel.conversation.turn.completed' AND "
                f"{identity_match('output_content_object_id', 'object_id')}"
                f"))) OR (source='kernel.conversation_inputs' AND "
                f"event_type='kernel.conversation_inputs.updated' AND "
                f"{identity_match('session_id')}"
                f" AND "
                f"{identity_match('command_object_id', 'object_id')}"
                f")) "
            ),
            {"session_id": session_id, "object_id": content_object_id},
        )
        if found is None:
            raise AgentSessionDeletionProjectionError("Content cleanup provenance is unavailable.")

    def content_object_is_referenced(self, content_object_id: str, *, scope) -> bool:
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        object_id = ObjectId(content_object_id).value
        return (
            native_row(
                self._connection,
                (
                    "SELECT 1 AS found  WHERE EXISTS (SELECT 1 FROM relation_participants "
                    "WHERE target_type='object' AND target_id=%(object_id)s) OR EXISTS (SELECT "
                    "1 FROM conversation_agent_turns WHERE submitted_content_object_id=%(object"
                    "_id)s OR output_content_object_id=%(object_id)s)"
                ),
                {"object_id": object_id},
            )
            is not None
        )

    def finish_content_deletion(self, *, session_id: str, content_object_id: str, scope) -> None:
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        self._require_current_cleanup(session_id)
        session_id = validate_uuid("session_id", session_id)
        object_id = ObjectId(content_object_id).value
        native_execute(
            self._connection,
            (
                "             DELETE FROM conversation_agent_session_content_deletions         "
                "    WHERE session_id = %(1)s AND content_object_id = %(2)s             "
            ),
            (session_id, object_id),
        )

    def _require_current_cleanup(self, session_id):
        row = native_row(
            self._connection,
            (
                "SELECT e.sequence FROM events e JOIN private_conversation_deletions d ON "
                "d.deletion_event_id=e.id WHERE d.conversation_id=%(1)s"
            ),
            (session_id,),
        )
        if row is None or row["sequence"] <= cleanup_cutoff(self._connection, self._transactions):
            raise AgentSessionDeletionProjectionError(
                "Old-history cleanup has no current owner authority."
            )

    def _relations_touching_branes(self, brane_ids: tuple[str, ...]) -> tuple[str, ...]:
        relation_ids: list[str] = []
        seen: set[str] = set()
        for brane_id in brane_ids:
            rows = native_rows(
                self._connection,
                (
                    "                 SELECT relation_id                 FROM "
                    "relation_participants                 WHERE target_type = 'brane' AND "
                    "target_id = %(1)s                 ORDER BY relation_id                 "
                ),
                (brane_id,),
            )
            for row in rows:
                relation_id = row["relation_id"]
                if relation_id not in seen:
                    seen.add(relation_id)
                    relation_ids.append(relation_id)
        return tuple(relation_ids)

    def _executemany(self, statement, parameters):
        execute_many(self._connection, statement, parameters)

    def _require_intake_facts(self, conversation_id, *, scope):
        events, rows = SQLServerDirectIntakeGuard(self._connection, self._transactions)._facts(
            conversation_id
        )
        events = [
            event
            for event in events
            if event.event_type
            in {"kernel.conversation_inputs.updated", "kernel.profile_routing.attempt.updated"}
        ]
        inputs = SQLServerPendingInputStore(self._connection, self._transactions)
        actors = {}
        for event in events:
            if event.event_type != "kernel.conversation_inputs.updated":
                continue
            input_id = event.payload.get("input_id")
            capture = inputs.get_capture(conversation_id, input_id, scope=scope)
            if capture is not None:
                fact = inputs.get(conversation_id, input_id, scope=scope)
                if fact is None or fact.event_id != event.id:
                    raise AgentSessionDeletionProjectionError("Queue deletion facts differ.")
                actors[input_id] = capture.authority_scope.principal_scope.principal_id
        require_deletion_intake_facts(
            conversation_id,
            pending_rows=rows[1],
            routing_rows=rows[0],
            events=events,
            pending_actor_ids=actors,
        )

    def _pending_content_inventory(self, conversation_id, *, scope):
        rows = native_rows(
            self._connection,
            "SELECT * FROM conversation_pending_inputs WHERE session_id = %(1)s",
            (conversation_id,),
        )
        inputs = SQLServerPendingInputStore(self._connection, self._transactions)
        actors = {}
        for row in rows:
            capture = inputs.get_capture(conversation_id, row["input_id"], scope=scope)
            if capture is not None:
                actors[row["input_id"]] = capture.authority_scope.principal_scope.principal_id
        events = tuple(
            _event(record)
            for record in native_rows(
                self._connection,
                (
                    "SELECT e.* FROM events e JOIN conversation_pending_inputs p ON ((CASE "
                    "[__core__].core_json_type(e.payload_json,N'$',N'input_id') WHEN 0 THEN "
                    "'null' WHEN 1 THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN 'boolean' "
                    "WHEN 4 THEN 'array' WHEN 5 THEN 'object' END)='string' AND "
                    "CONVERT(varbinary(max),([__core__].core_json_scalar(e.payload_json,N'$',N'"
                    "input_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8))=CONVERT(varbinary(m"
                    "ax),p.input_id)) WHERE e.event_type='kernel.conversation_inputs.updated' "
                    "AND p.session_id=%(session_id)s ORDER BY e.sequence"
                ),
                {"session_id": conversation_id},
            )
        )
        return pending_input_content_inventory(
            conversation_id, rows=rows, events=events, actor_ids=actors
        )

    def _tool_result_inventory(self, conversation_id):
        rows = native_rows(
            self._connection,
            "SELECT e.*, b.id AS live_result_id FROM events e JOIN branes b ON "
            "b.source_event_id=e.id WHERE b.brane_type='core.plugin_view_result.v1' AND "
            "e.event_type='plugin.view_result.captured.v1' AND "
            "e.source='kernel.plugin_view_results' AND "
            + identity_match("conversation_id")
            + " ORDER BY e.sequence",
            {"conversation_id": conversation_id},
        )
        return deletion_result_inventory(rows, decode_event=_event, conversation_id=conversation_id)

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from branespace.kernel.domain.agents.sessions.session_turns import validate_uuid
from branespace.kernel.domain.substrate.objects import ObjectId


class AgentSessionDeletionProjectionError(RuntimeError):
    """Raised when the session-deletion projection cannot be changed safely."""


class AgentSessionDeletionProjectionNotFound(AgentSessionDeletionProjectionError):
    pass


@dataclass(frozen=True, slots=True)
class AgentSessionDeletionProjection:
    session_id: str
    turn_count: int
    message_count: int
    content_object_count: int


@dataclass(frozen=True, slots=True)
class PendingAgentSessionContentDeletion:
    session_id: str
    content_object_id: str


class SQLiteAgentSessionDeletionStore:
    """Owns physical projection removal and resumable local-object cleanup."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def delete_archived_session(
        self,
        *,
        session_id: str,
        deletion_event_id: str,
        timestamp: str,
    ) -> AgentSessionDeletionProjection:
        session_id = validate_uuid("session_id", session_id)
        deletion_event_id = validate_uuid("deletion_event_id", deletion_event_id)
        session = self._connection.execute(
            """
            SELECT archived
            FROM conversation_agent_sessions
            WHERE conversation_id = ?
            """,
            (session_id,),
        ).fetchone()
        if session is None:
            raise AgentSessionDeletionProjectionNotFound("agent session was not found.")
        if not bool(session["archived"]):
            raise AgentSessionDeletionProjectionError(
                "agent session must be archived before permanent deletion."
            )

        turns = self._connection.execute(
            """
            SELECT
                turn_id,
                submitted_message_id,
                submitted_content_object_id,
                output_message_id,
                output_content_object_id,
                state
            FROM conversation_agent_turns
            WHERE conversation_id = ?
            ORDER BY accepted_event_sequence
            """,
            (session_id,),
        ).fetchall()
        if any(row["state"] in {"queued", "running", "cancellation_requested"} for row in turns):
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
            row[0]
            for row in self._connection.execute(
                "SELECT input_id FROM conversation_pending_inputs WHERE session_id = ?",
                (session_id,),
            )
        )
        # Every edit retains its own content relation until conversation deletion.
        input_objects = tuple(
            row[0]
            for row in self._connection.execute(
                "SELECT DISTINCT content.target_id FROM relation_participants content "
                "JOIN relation_participants owner ON owner.relation_id = content.relation_id "
                "JOIN conversation_pending_inputs input ON input.input_id = owner.target_id "
                "WHERE input.session_id = ? AND owner.target_type = 'brane' "
                "AND owner.role = 'input' AND content.target_type = 'object' "
                "AND content.role = 'content'",
                (session_id,),
            )
        )
        content_object_ids = tuple(dict.fromkeys((*content_object_ids, *input_objects)))
        owned_brane_ids = (session_id, *turn_ids, *message_ids, *input_ids)
        relation_ids = self._relations_touching_branes(owned_brane_ids)

        self._connection.executemany(
            """
            INSERT OR IGNORE INTO conversation_agent_session_content_deletions (
                session_id,
                content_object_id,
                deletion_event_id,
                created_at
            ) VALUES (?, ?, ?, ?)
            """,
            (
                (session_id, object_id, deletion_event_id, timestamp)
                for object_id in content_object_ids
            ),
        )
        self._connection.execute(
            """
            DELETE FROM conversation_agent_turn_attachments
            WHERE turn_id IN (
                SELECT turn_id
                FROM conversation_agent_turns
                WHERE conversation_id = ?
            )
            """,
            (session_id,),
        )
        self._connection.execute(
            "DELETE FROM conversation_pending_inputs WHERE session_id = ?", (session_id,)
        )
        self._connection.execute(
            "DELETE FROM conversation_input_controls WHERE session_id = ?", (session_id,)
        )
        self._connection.execute(
            "DELETE FROM conversation_agent_turns WHERE conversation_id = ?",
            (session_id,),
        )
        self._connection.execute(
            "DELETE FROM conversation_agent_sessions WHERE conversation_id = ?",
            (session_id,),
        )
        self._connection.executemany(
            "DELETE FROM relations WHERE id = ?",
            ((relation_id,) for relation_id in relation_ids),
        )
        self._connection.executemany(
            "DELETE FROM branes WHERE id = ?",
            ((brane_id,) for brane_id in (*input_ids, *message_ids, *turn_ids, session_id)),
        )
        return AgentSessionDeletionProjection(
            session_id=session_id,
            turn_count=len(turn_ids),
            message_count=len(message_ids),
            content_object_count=len(content_object_ids),
        )

    def list_pending_content_deletions(
        self,
        *,
        session_id: str | None = None,
        limit: int = 100,
    ) -> tuple[PendingAgentSessionContentDeletion, ...]:
        if type(limit) is not int or not 1 <= limit <= 1_000:
            raise AgentSessionDeletionProjectionError(
                "content deletion limit must be between 1 and 1000."
            )
        if session_id is None:
            rows = self._connection.execute(
                """
                SELECT session_id, content_object_id
                FROM conversation_agent_session_content_deletions
                ORDER BY created_at, session_id, content_object_id
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        else:
            session_id = validate_uuid("session_id", session_id)
            rows = self._connection.execute(
                """
                SELECT session_id, content_object_id
                FROM conversation_agent_session_content_deletions
                WHERE session_id = ?
                ORDER BY created_at, content_object_id
                LIMIT ?
                """,
                (session_id, limit),
            ).fetchall()
        return tuple(
            PendingAgentSessionContentDeletion(
                session_id=row["session_id"],
                content_object_id=row["content_object_id"],
            )
            for row in rows
        )

    def pending_content_deletion_count(self, *, session_id: str | None = None) -> int:
        if session_id is None:
            row = self._connection.execute(
                "SELECT COUNT(*) AS count FROM conversation_agent_session_content_deletions"
            ).fetchone()
        else:
            session_id = validate_uuid("session_id", session_id)
            row = self._connection.execute(
                """
                SELECT COUNT(*) AS count
                FROM conversation_agent_session_content_deletions
                WHERE session_id = ?
                """,
                (session_id,),
            ).fetchone()
        return int(row["count"])

    def content_object_is_referenced(self, content_object_id: str) -> bool:
        object_id = ObjectId(content_object_id).value
        row = self._connection.execute(
            """
            SELECT
                EXISTS (
                    SELECT 1
                    FROM relation_participants
                    WHERE target_type = 'object' AND target_id = ?
                )
                OR EXISTS (
                    SELECT 1
                    FROM conversation_agent_turns
                    WHERE submitted_content_object_id = ?
                       OR output_content_object_id = ?
                )
                OR EXISTS (
                    SELECT 1
                    FROM conversation_agent_turn_attachments
                    WHERE content_object_id = ?
                ) AS referenced
            """,
            (object_id, object_id, object_id, object_id),
        ).fetchone()
        return bool(row["referenced"])

    def finish_content_deletion(self, *, session_id: str, content_object_id: str) -> None:
        session_id = validate_uuid("session_id", session_id)
        object_id = ObjectId(content_object_id).value
        self._connection.execute(
            """
            DELETE FROM conversation_agent_session_content_deletions
            WHERE session_id = ? AND content_object_id = ?
            """,
            (session_id, object_id),
        )

    def _relations_touching_branes(self, brane_ids: tuple[str, ...]) -> tuple[str, ...]:
        relation_ids: list[str] = []
        seen: set[str] = set()
        for brane_id in brane_ids:
            rows = self._connection.execute(
                """
                SELECT relation_id
                FROM relation_participants
                WHERE target_type = 'brane' AND target_id = ?
                ORDER BY relation_id
                """,
                (brane_id,),
            ).fetchall()
            for row in rows:
                relation_id = row["relation_id"]
                if relation_id not in seen:
                    seen.add(relation_id)
                    relation_ids.append(relation_id)
        return tuple(relation_ids)

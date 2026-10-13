from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    connect_readonly_database,
    database_path,
)
from branespace.kernel.domain.agents.sessions.session_turns import validate_uuid
from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceAuthorityError
from branespace.kernel.domain.spatial.semantic_neighborhood_rank import (
    MAX_SPATIAL_CANDIDATE_SESSIONS,
    MAX_SPATIAL_CANDIDATE_TURNS,
    MAX_SPATIAL_CANDIDATE_TURNS_PER_SESSION,
    MAX_SPATIAL_FOCUS_TURNS,
)
from branespace.kernel.ports.relevance.spatial_candidates import (
    SpatialSemanticCandidateRecord,
    SpatialSemanticCandidateSnapshot,
    SpatialSemanticCandidateStoreError,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def read_spatial_semantic_candidate_snapshot(
    *,
    app_home: Path,
    focus_session_id: str,
    focus_turn_id: str | None,
) -> SpatialSemanticCandidateSnapshot | None:
    try:
        with closing(connect_readonly_database(database_path(app_home))) as connection:
            return SpatialSemanticCandidateStore(connection).read_snapshot(
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
            )
    except (OSError, sqlite3.Error, OverflowError) as exc:
        raise SpatialSemanticCandidateStoreError(
            "spatial semantic candidate facts could not be read."
        ) from exc


class SpatialSemanticCandidateStore:
    """Read one bounded snapshot from the rebuildable session-turn projection."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def read_snapshot(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
    ) -> SpatialSemanticCandidateSnapshot | None:
        focus_session_id = validate_uuid("focus_session_id", focus_session_id)
        if focus_turn_id is not None:
            focus_turn_id = validate_uuid("focus_turn_id", focus_turn_id)
        session = self._connection.execute(
            """
            SELECT title_override, archived
            FROM conversation_agent_sessions
            WHERE conversation_id = ?
            """,
            (focus_session_id,),
        ).fetchone()
        if session is None:
            return None

        focus_records = self._focus_records(
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
        )
        candidate_records = self._candidate_records(focus_session_id=focus_session_id)
        return SpatialSemanticCandidateSnapshot(
            focus_archived=bool(session["archived"]),
            focus_title=session["title_override"],
            focus_records=focus_records,
            candidate_records=candidate_records,
        )

    def _focus_records(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
    ) -> tuple[SpatialSemanticCandidateRecord, ...]:
        clause = " AND t.turn_id = ?" if focus_turn_id is not None else ""
        limit = 1 if focus_turn_id is not None else MAX_SPATIAL_FOCUS_TURNS
        parameters: tuple[object, ...] = (
            (focus_session_id, focus_turn_id, limit)
            if focus_turn_id is not None
            else (focus_session_id, limit)
        )
        rows = self._connection.execute(
            _COMPLETED_TURN_SELECT
            + " WHERE t.conversation_id = ? AND t.state = 'completed'"
            + clause
            + " ORDER BY t.accepted_event_sequence DESC, t.turn_id DESC LIMIT ?",
            parameters,
        ).fetchall()
        return tuple(_record(row) for row in rows)

    def _candidate_records(
        self,
        *,
        focus_session_id: str,
        principal_scope: PrincipalScope | None = None,
    ) -> tuple[SpatialSemanticCandidateRecord, ...]:
        ownership_clause = ""
        ownership_parameters = ()
        if principal_scope is not None:
            ownership_clause = (
                "AND EXISTS (SELECT 1 FROM resource_ownerships o "
                "WHERE o.resource_id = s.conversation_id "
                "AND o.principal_id = ? AND o.private_space_id = ?)"
            )
            ownership_parameters = (principal_scope.principal_id, principal_scope.private_space_id)
        rows = self._connection.execute(
            f"""
            WITH eligible_sessions AS (
                SELECT
                    s.conversation_id,
                    s.title_override,
                    MAX(
                        s.updated_at,
                        COALESCE(
                            (
                                SELECT t2.updated_at
                                FROM conversation_agent_turns AS t2
                                WHERE t2.conversation_id = s.conversation_id
                                ORDER BY t2.accepted_event_sequence DESC, t2.turn_id DESC
                                LIMIT 1
                            ),
                            s.updated_at
                        )
                    ) AS session_updated_at
                FROM conversation_agent_sessions AS s
                JOIN branes AS b ON b.id = s.conversation_id
                WHERE b.brane_type = 'core.conversation'
                  AND s.archived = 0
                  AND s.conversation_id != ?
                  {ownership_clause}
                ORDER BY session_updated_at DESC, s.conversation_id DESC
                LIMIT ?
            ),
            ranked_turns AS (
                SELECT
                    t.conversation_id AS session_id,
                    es.title_override AS session_title,
                    es.session_updated_at AS session_updated_at,
                    t.turn_id,
                    t.submitted_message_id,
                    t.submitted_content_object_id,
                    t.output_message_id,
                    t.output_content_object_id,
                    t.created_at AS submitted_at,
                    COALESCE(t.terminal_at, t.updated_at) AS output_at,
                    t.accepted_event_sequence,
                    t.latest_event_sequence AS completed_event_sequence,
                    ROW_NUMBER() OVER (
                        PARTITION BY t.conversation_id
                        ORDER BY t.accepted_event_sequence DESC, t.turn_id DESC
                    ) AS session_turn_rank
                FROM conversation_agent_turns AS t
                JOIN eligible_sessions AS es ON es.conversation_id = t.conversation_id
                WHERE t.state = 'completed'
                  AND t.output_message_id IS NOT NULL
                  AND t.output_content_object_id IS NOT NULL
            )
            SELECT
                session_id,
                session_title,
                session_updated_at,
                turn_id,
                submitted_message_id,
                submitted_content_object_id,
                output_message_id,
                output_content_object_id,
                submitted_at,
                output_at,
                accepted_event_sequence,
                completed_event_sequence
            FROM ranked_turns
            WHERE session_turn_rank <= ?
            ORDER BY
                session_updated_at DESC,
                session_id DESC,
                accepted_event_sequence DESC,
                turn_id DESC
            LIMIT ?
            """,
            (
                focus_session_id,
                *ownership_parameters,
                MAX_SPATIAL_CANDIDATE_SESSIONS,
                MAX_SPATIAL_CANDIDATE_TURNS_PER_SESSION,
                MAX_SPATIAL_CANDIDATE_TURNS,
            ),
        ).fetchall()
        return tuple(_record(row) for row in rows)


class SQLiteSpatialCandidateReader:
    """Scoped session participant; legacy low-level projection reads stay internal."""

    def __init__(self, connection: sqlite3.Connection, *, ownership) -> None:
        self._connection, self._ownership = connection, ownership

    def _private_focus(self, principal_scope, focus_session_id):
        if (
            not self._connection.in_transaction
            or self._ownership._connection is not self._connection
        ):
            raise TransactionScopeError("Spatial focus requires the owning session snapshot.")
        self._ownership.require_private_scope(principal_scope)
        validate_uuid("focus_session_id", focus_session_id)
        return self._ownership.get_owned(focus_session_id, principal_scope) is not None

    def read_private_focus_page(self, *, principal_scope, focus_session_id, **coordinates):
        from branespace.data_layer.sqlite.relevance.spatial_neighborhoods.focus_pages import (
            SpatialSemanticFocusPageStore,
        )

        if not self._private_focus(principal_scope, focus_session_id):
            return None
        return SpatialSemanticFocusPageStore(self._connection).read_page(
            focus_session_id=focus_session_id, **coordinates
        )

    def read_private_focus_records(self, *, principal_scope, focus_session_id, **coordinates):
        from branespace.data_layer.sqlite.relevance.spatial_neighborhoods.focus_pages import (
            SpatialSemanticFocusPageStore,
        )

        if not self._private_focus(principal_scope, focus_session_id):
            return None
        return SpatialSemanticFocusPageStore(self._connection).read_records(
            focus_session_id=focus_session_id, **coordinates
        )

    def read_private_snapshot(self, *, principal_scope, focus_session_id, focus_turn_id):
        if (
            not self._connection.in_transaction
            or self._ownership._connection is not self._connection
        ):
            raise TransactionScopeError("Spatial candidates require the owning session snapshot.")
        self._ownership.require_private_scope(principal_scope)
        focus_session_id = validate_uuid("focus_session_id", focus_session_id)
        if focus_turn_id is not None:
            focus_turn_id = validate_uuid("focus_turn_id", focus_turn_id)
        if self._ownership.get_owned(focus_session_id, principal_scope) is None:
            return None
        session = self._connection.execute(
            "SELECT title_override, archived FROM conversation_agent_sessions "
            "WHERE conversation_id = ?",
            (focus_session_id,),
        ).fetchone()
        if session is None:
            return None
        projection = SpatialSemanticCandidateStore(self._connection)
        candidates = projection._candidate_records(
            focus_session_id=focus_session_id, principal_scope=principal_scope
        )
        for conversation_id in {record.session_id for record in candidates}:
            if self._ownership.get_owned(conversation_id, principal_scope) is None:
                raise ResourceAuthorityError("Spatial candidate ownership is unavailable.")
        return SpatialSemanticCandidateSnapshot(
            focus_archived=bool(session["archived"]),
            focus_title=session["title_override"],
            focus_records=projection._focus_records(
                focus_session_id=focus_session_id, focus_turn_id=focus_turn_id
            ),
            candidate_records=candidates,
        )


_COMPLETED_TURN_SELECT = """
SELECT
    t.conversation_id AS session_id,
    s.title_override AS session_title,
    s.updated_at AS session_updated_at,
    t.turn_id,
    t.submitted_message_id,
    t.submitted_content_object_id,
    t.output_message_id,
    t.output_content_object_id,
    t.created_at AS submitted_at,
    COALESCE(t.terminal_at, t.updated_at) AS output_at,
    t.accepted_event_sequence,
    t.latest_event_sequence AS completed_event_sequence
FROM conversation_agent_turns AS t
JOIN conversation_agent_sessions AS s ON s.conversation_id = t.conversation_id
"""


def _record(row: sqlite3.Row) -> SpatialSemanticCandidateRecord:
    return SpatialSemanticCandidateRecord(
        session_id=row["session_id"],
        session_title=row["session_title"],
        session_updated_at=row["session_updated_at"],
        turn_id=row["turn_id"],
        submitted_message_id=row["submitted_message_id"],
        submitted_content_object_id=row["submitted_content_object_id"],
        output_message_id=row["output_message_id"],
        output_content_object_id=row["output_content_object_id"],
        submitted_at=row["submitted_at"],
        output_at=row["output_at"],
        accepted_event_sequence=row["accepted_event_sequence"],
        completed_event_sequence=row["completed_event_sequence"],
    )

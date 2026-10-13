from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    connect_readonly_database,
    database_path,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnValidationError,
    validate_uuid,
)
from branespace.kernel.ports.relevance.spatial_candidates import (
    MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_MESSAGE_ITEMS,
    MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_TURNS,
    SpatialSemanticFocusPage,
    SpatialSemanticFocusPageCursor,
    SpatialSemanticFocusPageStoreError,
    SpatialSemanticFocusPageValidationError,
    SpatialSemanticFocusRecordSet,
    _validate_corpus_revision,
    _validate_turn_ids,
)

from .store import SpatialSemanticCandidateRecord

_FOCUS_PAGE_LOOKAHEAD_TURNS = MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_TURNS + 1


def read_spatial_semantic_focus_page(
    *,
    app_home: Path,
    focus_session_id: str,
    focus_turn_id: str | None,
    corpus_revision: int,
    cursor: SpatialSemanticFocusPageCursor | None = None,
) -> SpatialSemanticFocusPage | None:
    """Read one bounded focus page from the rebuildable turn projection."""

    try:
        with closing(connect_readonly_database(database_path(app_home))) as connection:
            return SpatialSemanticFocusPageStore(connection).read_page(
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                corpus_revision=corpus_revision,
                cursor=cursor,
            )
    except (OSError, sqlite3.Error, OverflowError) as exc:
        raise SpatialSemanticFocusPageStoreError(
            "spatial semantic focus page could not be read."
        ) from exc


def read_spatial_semantic_focus_records(
    *,
    app_home: Path,
    focus_session_id: str,
    turn_ids: tuple[str, ...],
    corpus_revision: int,
) -> SpatialSemanticFocusRecordSet | None:
    """Re-read one bounded exact turn set for application-layer comparison."""

    try:
        with closing(connect_readonly_database(database_path(app_home))) as connection:
            return SpatialSemanticFocusPageStore(connection).read_records(
                focus_session_id=focus_session_id,
                turn_ids=turn_ids,
                corpus_revision=corpus_revision,
            )
    except (OSError, sqlite3.Error, OverflowError) as exc:
        raise SpatialSemanticFocusPageStoreError(
            "spatial semantic focus records could not be read."
        ) from exc


class SpatialSemanticFocusPageStore:
    """Read deterministic pages without owning corpus-revision authority."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def read_page(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        corpus_revision: int,
        cursor: SpatialSemanticFocusPageCursor | None = None,
    ) -> SpatialSemanticFocusPage | None:
        try:
            focus_session_id = validate_uuid("focus_session_id", focus_session_id)
            if focus_turn_id is not None:
                focus_turn_id = validate_uuid("focus_turn_id", focus_turn_id)
        except AgentSessionTurnValidationError as exc:
            raise SpatialSemanticFocusPageValidationError(
                "focus page identity is invalid."
            ) from exc
        corpus_revision = _validate_corpus_revision(corpus_revision)
        if cursor is not None:
            if type(cursor) is not SpatialSemanticFocusPageCursor:
                raise SpatialSemanticFocusPageValidationError("focus page cursor is invalid.")
            cursor._require_binding(
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                corpus_revision=corpus_revision,
            )
        if focus_turn_id is not None and cursor is not None:
            raise SpatialSemanticFocusPageValidationError(
                "an exact focus turn does not accept a page cursor."
            )

        session = self._connection.execute(
            """
            SELECT s.title_override, s.archived
            FROM conversation_agent_sessions AS s
            JOIN branes AS b ON b.id = s.conversation_id
            WHERE s.conversation_id = ?
              AND b.brane_type = 'core.conversation'
            """,
            (focus_session_id,),
        ).fetchone()
        if session is None:
            return None
        focus_archived = bool(session["archived"])
        if focus_archived:
            return SpatialSemanticFocusPage(
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                corpus_revision=corpus_revision,
                focus_archived=True,
                focus_title=session["title_override"],
                records=(),
                next_cursor=None,
            )

        if focus_turn_id is not None:
            rows = self._read_exact_turn(
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
            )
        else:
            rows = self._read_latest_page(
                focus_session_id=focus_session_id,
                cursor=cursor,
            )
        records = tuple(_record(row) for row in rows[:MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_TURNS])
        next_cursor = None
        if len(rows) > MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_TURNS:
            last_record = records[-1]
            next_cursor = SpatialSemanticFocusPageCursor(
                _focus_session_id=focus_session_id,
                _focus_turn_id=focus_turn_id,
                _corpus_revision=corpus_revision,
                _accepted_event_sequence=last_record.accepted_event_sequence,
                _turn_id=last_record.turn_id,
            )
        return SpatialSemanticFocusPage(
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            corpus_revision=corpus_revision,
            focus_archived=False,
            focus_title=session["title_override"],
            records=records,
            next_cursor=next_cursor,
        )

    def read_records(
        self,
        *,
        focus_session_id: str,
        turn_ids: tuple[str, ...],
        corpus_revision: int,
    ) -> SpatialSemanticFocusRecordSet | None:
        """Read at most one page's exact completed turns in canonical order."""

        try:
            focus_session_id = validate_uuid("focus_session_id", focus_session_id)
            normalized_turn_ids = _validate_turn_ids(turn_ids)
        except AgentSessionTurnValidationError as exc:
            raise SpatialSemanticFocusPageValidationError(
                "focus record identity is invalid."
            ) from exc
        corpus_revision = _validate_corpus_revision(corpus_revision)
        session = self._connection.execute(
            """
            SELECT s.archived
            FROM conversation_agent_sessions AS s
            JOIN branes AS b ON b.id = s.conversation_id
            WHERE s.conversation_id = ?
              AND b.brane_type = 'core.conversation'
            """,
            (focus_session_id,),
        ).fetchone()
        if session is None:
            return None
        focus_archived = bool(session["archived"])
        records: tuple[SpatialSemanticCandidateRecord, ...] = ()
        if not focus_archived:
            placeholders = ", ".join("?" for _turn_id in normalized_turn_ids)
            rows = self._bounded_rows(
                _COMPLETED_FOCUS_TURN_SELECT
                + " WHERE t.conversation_id = ?"
                + _ELIGIBLE_COMPLETED_TURN_CLAUSE
                + f" AND t.turn_id IN ({placeholders})"
                + " ORDER BY t.accepted_event_sequence DESC, t.turn_id DESC"
                + " LIMIT ?",
                (
                    focus_session_id,
                    *normalized_turn_ids,
                    MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_TURNS,
                ),
                maximum_rows=MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_TURNS,
            )
            records = tuple(_record(row) for row in rows)
        return SpatialSemanticFocusRecordSet(
            focus_session_id=focus_session_id,
            corpus_revision=corpus_revision,
            focus_archived=focus_archived,
            records=records,
        )

    def _read_exact_turn(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str,
    ) -> tuple[sqlite3.Row, ...]:
        return self._bounded_rows(
            _COMPLETED_FOCUS_TURN_SELECT
            + " WHERE t.conversation_id = ?"
            + " AND t.turn_id = ?"
            + _ELIGIBLE_COMPLETED_TURN_CLAUSE
            + " ORDER BY t.accepted_event_sequence DESC, t.turn_id DESC"
            + " LIMIT 1",
            (focus_session_id, focus_turn_id),
            maximum_rows=1,
        )

    def _read_latest_page(
        self,
        *,
        focus_session_id: str,
        cursor: SpatialSemanticFocusPageCursor | None,
    ) -> tuple[sqlite3.Row, ...]:
        cursor_clause = ""
        parameters: tuple[object, ...] = (focus_session_id,)
        if cursor is not None:
            accepted_event_sequence, turn_id = cursor._sql_coordinate()
            cursor_clause = (
                " AND (t.accepted_event_sequence < ?"
                " OR (t.accepted_event_sequence = ? AND t.turn_id < ?))"
            )
            parameters = (
                focus_session_id,
                accepted_event_sequence,
                accepted_event_sequence,
                turn_id,
            )
        return self._bounded_rows(
            _COMPLETED_FOCUS_TURN_SELECT
            + " WHERE t.conversation_id = ?"
            + _ELIGIBLE_COMPLETED_TURN_CLAUSE
            + cursor_clause
            + " ORDER BY t.accepted_event_sequence DESC, t.turn_id DESC"
            + " LIMIT ?",
            (*parameters, _FOCUS_PAGE_LOOKAHEAD_TURNS),
            maximum_rows=_FOCUS_PAGE_LOOKAHEAD_TURNS,
        )

    def _bounded_rows(
        self,
        sql: str,
        parameters: tuple[object, ...],
        *,
        maximum_rows: int,
    ) -> tuple[sqlite3.Row, ...]:
        with closing(self._connection.execute(sql, parameters)) as query:
            return tuple(query.fetchmany(maximum_rows))


_COMPLETED_FOCUS_TURN_SELECT = """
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
JOIN branes AS b ON b.id = t.conversation_id
"""

_ELIGIBLE_COMPLETED_TURN_CLAUSE = """
 AND b.brane_type = 'core.conversation'
 AND s.archived = 0
 AND t.state = 'completed'
 AND t.output_message_id IS NOT NULL
 AND t.output_content_object_id IS NOT NULL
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


__all__ = (
    "MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_MESSAGE_ITEMS",
    "MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_TURNS",
    "SpatialSemanticFocusPage",
    "SpatialSemanticFocusPageCursor",
    "SpatialSemanticFocusPageStore",
    "SpatialSemanticFocusPageStoreError",
    "SpatialSemanticFocusPageValidationError",
    "SpatialSemanticFocusRecordSet",
    "read_spatial_semantic_focus_page",
    "read_spatial_semantic_focus_records",
)

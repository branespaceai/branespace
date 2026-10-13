"""Native PostgreSQL metadata for scoped, bounded one-shot spatial candidates."""

from contextlib import closing

from psycopg.pq import TransactionStatus

from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnValidationError,
    validate_uuid,
)
from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceAuthorityError
from branespace.kernel.domain.spatial.semantic_neighborhood_rank import (
    MAX_SPATIAL_CANDIDATE_SESSIONS,
    MAX_SPATIAL_CANDIDATE_TURNS,
    MAX_SPATIAL_CANDIDATE_TURNS_PER_SESSION,
    MAX_SPATIAL_FOCUS_TURNS,
)
from branespace.kernel.ports.relevance.spatial_candidates import (
    MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_TURNS,
    SpatialSemanticCandidateRecord,
    SpatialSemanticCandidateSnapshot,
    SpatialSemanticFocusPage,
    SpatialSemanticFocusPageCursor,
    SpatialSemanticFocusPageValidationError,
    SpatialSemanticFocusRecordSet,
    _validate_corpus_revision,
    _validate_turn_ids,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class PostgreSQLSpatialCandidateReader:
    def __init__(self, connection, *, ownership) -> None:
        self._connection, self._ownership = connection, ownership

    def _private_focus(self, principal_scope, focus_session_id):
        if (
            self._connection.info.transaction_status != TransactionStatus.INTRANS
            or self._ownership._connection is not self._connection
        ):
            raise TransactionScopeError("Spatial focus requires the owning session snapshot.")
        self._ownership.require_private_scope(principal_scope)
        validate_uuid("focus_session_id", focus_session_id)
        return self._ownership.get_owned(focus_session_id, principal_scope) is not None

    def read_private_focus_page(self, *, principal_scope, focus_session_id, **coordinates):
        if not self._private_focus(principal_scope, focus_session_id):
            return None
        return PostgreSQLSpatialFocusPageStore(self._connection).read_page(
            focus_session_id=focus_session_id, **coordinates
        )

    def read_private_focus_records(self, *, principal_scope, focus_session_id, **coordinates):
        if not self._private_focus(principal_scope, focus_session_id):
            return None
        return PostgreSQLSpatialFocusPageStore(self._connection).read_records(
            focus_session_id=focus_session_id, **coordinates
        )

    def read_private_snapshot(self, *, principal_scope, focus_session_id, focus_turn_id):
        if (
            self._connection.info.transaction_status != TransactionStatus.INTRANS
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
            "WHERE conversation_id = %s",
            (focus_session_id,),
        ).fetchone()
        if session is None:
            return None
        candidates = self._candidate_records(
            focus_session_id=focus_session_id, principal_scope=principal_scope
        )
        for conversation_id in {record.session_id for record in candidates}:
            if self._ownership.get_owned(conversation_id, principal_scope) is None:
                raise ResourceAuthorityError("Spatial candidate ownership is unavailable.")
        return SpatialSemanticCandidateSnapshot(
            focus_archived=bool(session["archived"]),
            focus_title=session["title_override"],
            focus_records=self._focus_records(
                focus_session_id=focus_session_id, focus_turn_id=focus_turn_id
            ),
            candidate_records=candidates,
        )

    def _focus_records(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
    ) -> tuple[SpatialSemanticCandidateRecord, ...]:
        clause = " AND t.turn_id = %s" if focus_turn_id is not None else ""
        limit = 1 if focus_turn_id is not None else MAX_SPATIAL_FOCUS_TURNS
        parameters: tuple[object, ...] = (
            (focus_session_id, focus_turn_id, limit)
            if focus_turn_id is not None
            else (focus_session_id, limit)
        )
        rows = self._connection.execute(
            _COMPLETED_TURN_SELECT
            + " WHERE t.conversation_id = %s AND t.state = 'completed'"
            + clause
            + " ORDER BY t.accepted_event_sequence DESC, t.turn_id DESC LIMIT %s",
            parameters,
        ).fetchall()
        return tuple(_record(row) for row in rows)

    def _candidate_records(
        self,
        *,
        focus_session_id: str,
        principal_scope: PrincipalScope,
    ) -> tuple[SpatialSemanticCandidateRecord, ...]:
        ownership_clause = (
            "AND EXISTS (SELECT 1 FROM resource_ownerships o "
            "WHERE o.resource_id = s.conversation_id "
            "AND o.principal_id = %s AND o.private_space_id = %s)"
        )
        ownership_parameters = (principal_scope.principal_id, principal_scope.private_space_id)
        rows = self._connection.execute(
            f"""
            WITH eligible_sessions AS (
                SELECT
                    s.conversation_id,
                    s.title_override,
                    GREATEST(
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
                  AND s.archived = FALSE
                  AND s.conversation_id != %s
                  {ownership_clause}
                ORDER BY session_updated_at DESC, s.conversation_id DESC
                LIMIT %s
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
            WHERE session_turn_rank <= %s
            ORDER BY
                session_updated_at DESC,
                session_id DESC,
                accepted_event_sequence DESC,
                turn_id DESC
            LIMIT %s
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


def _record(row) -> SpatialSemanticCandidateRecord:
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


_FOCUS_PAGE_LOOKAHEAD_TURNS = MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_TURNS + 1


class PostgreSQLSpatialFocusPageStore:
    """Read deterministic pages without owning corpus-revision authority."""

    def __init__(self, connection: object) -> None:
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
            WHERE s.conversation_id = %s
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
            WHERE s.conversation_id = %s
              AND b.brane_type = 'core.conversation'
            """,
            (focus_session_id,),
        ).fetchone()
        if session is None:
            return None
        focus_archived = bool(session["archived"])
        records: tuple[SpatialSemanticCandidateRecord, ...] = ()
        if not focus_archived:
            placeholders = ", ".join("%s" for _turn_id in normalized_turn_ids)
            rows = self._bounded_rows(
                _COMPLETED_FOCUS_TURN_SELECT
                + " WHERE t.conversation_id = %s"
                + _ELIGIBLE_COMPLETED_TURN_CLAUSE
                + f" AND t.turn_id IN ({placeholders})"
                + " ORDER BY t.accepted_event_sequence DESC, t.turn_id DESC"
                + " LIMIT %s",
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
    ) -> tuple[dict, ...]:
        return self._bounded_rows(
            _COMPLETED_FOCUS_TURN_SELECT
            + " WHERE t.conversation_id = %s"
            + " AND t.turn_id = %s"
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
    ) -> tuple[dict, ...]:
        cursor_clause = ""
        parameters: tuple[object, ...] = (focus_session_id,)
        if cursor is not None:
            accepted_event_sequence, turn_id = cursor._sql_coordinate()
            cursor_clause = (
                " AND (t.accepted_event_sequence < %s"
                " OR (t.accepted_event_sequence = %s AND t.turn_id < %s))"
            )
            parameters = (
                focus_session_id,
                accepted_event_sequence,
                accepted_event_sequence,
                turn_id,
            )
        return self._bounded_rows(
            _COMPLETED_FOCUS_TURN_SELECT
            + " WHERE t.conversation_id = %s"
            + _ELIGIBLE_COMPLETED_TURN_CLAUSE
            + cursor_clause
            + " ORDER BY t.accepted_event_sequence DESC, t.turn_id DESC"
            + " LIMIT %s",
            (*parameters, _FOCUS_PAGE_LOOKAHEAD_TURNS),
            maximum_rows=_FOCUS_PAGE_LOOKAHEAD_TURNS,
        )

    def _bounded_rows(
        self,
        sql: str,
        parameters: tuple[object, ...],
        *,
        maximum_rows: int,
    ) -> tuple[dict, ...]:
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
 AND s.archived = FALSE
 AND t.state = 'completed'
 AND t.output_message_id IS NOT NULL
 AND t.output_content_object_id IS NOT NULL
"""
